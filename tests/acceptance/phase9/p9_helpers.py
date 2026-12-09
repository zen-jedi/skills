"""Fixtures shared by the draft files. Locate the controller before and after the freeze move."""

import hashlib
import json
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
BASE = "refs/worktree/lcb-project/base"


def git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *map(str, args)], capture_output=True,
                          text=True, check=check)


def new_repo(repo):
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    return repo


def commit(repo, msg="fixture"):
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", msg)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def invoke(lcb, repo, *args, rc=0, stdin=None):
    proc = subprocess.run([sys.executable, str(lcb), "--repo", str(repo), *map(str, args)],
                          input=stdin, capture_output=True, text=True, timeout=60)
    assert proc.returncode == rc, (proc.args, proc.returncode, proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def step(argv, value=None, exit=0):
    return {"argv": argv, "exit": exit, "expect": "empty" if value is None else "json", "value": value}


def fixture_spec(domain="math"):
    if domain == "math":
        claims = [
            ("sum", "Add signed integers.", [step(["sum", "-3", "4"], 1)],
             [step(["sum", "0", "0"], 0)]),
            ("product", "Multiply all integers.", [step(["product", "-3", "4"], -12)],
             [step(["unknown", "1", "2"], exit=2)]),
        ]
    else:
        claims = [
            ("store", "Persist tags across processes.", [step(["put", "z"]), step(["list"], ["z"])],
             [step(["list"], [])]),
            ("order", "List tags in sorted order.", [step(["put", "z"]), step(["put", "a"]), step(["list"], ["a", "z"])],
             [step(["unknown"], exit=2)]),
        ]
    return {
        "version": "2.0", "profile": "cli-json-v1", "entrypoint": "app.py", "approval_tag": "owner/cli",
        "source": " ".join(c[1] for c in claims), "decisions": [{"question": "Runtime?", "answer": "Python"}],
        "assumptions": [], "waves": [
            {"id": "second", "paths": ["app.py"], "depends_on": ["first"]},
            {"id": "first", "paths": ["app.py"], "depends_on": []}],
        "claims": [{"id": c[0], "quote": c[1], "wave": wave, "positive": c[2], "counterexample": c[3]}
                   for c, wave in zip(claims, ("first", "second"), strict=True)],
    }


MATH = '''import sys
op, a, b = sys.argv[1:]
if op == "sum":
    print(int(a) + int(b))
elif op == "product":
    print(int(a) * int(b))
else:
    sys.exit(2)
'''
CATALOG = '''import json
import sys
from pathlib import Path
store = Path("tags.json")
tags = json.loads(store.read_text()) if store.exists() else []
if sys.argv[1] == "put":
    store.write_text(json.dumps(tags + [sys.argv[2]]))
elif sys.argv[1] == "list":
    print(json.dumps(sorted(tags)))
else:
    sys.exit(2)
'''


@pytest.fixture(name="p9_packed", scope="session")
def packed_installation(tmp_path_factory):
    dest = tmp_path_factory.mktemp("bundle") / "lcb"
    invoke(ROOT / "scripts/lcb.py", ROOT, "pack", "--target", "bare", "--format", "dir", "--output", dest)
    return dest


class Owner:
    def __init__(self, where, bundle):
        self.install = where / "lcb"
        shutil.copytree(bundle, self.install)
        self.bin = self.install / "scripts/lcb.py"
        self.authority = new_repo(self.install / "project-approvals")
        self.key = where / "owner-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)], check=True)
        policy = {"schema_version": "1.0", "verify_commands": [], "ci_commands": [], "locked_tests": [],
                  "protected_paths": [], "approvers": ["owner " + self.key.with_suffix(".pub").read_text().strip()]}
        (self.authority / ".lcb-policy.json").write_text(json.dumps(policy))
        self.pin()
        commit(self.authority, "Owner provisioning")
        self.path = where / "spec.json"

    def pin(self):
        files = [self.install / "scripts/lib" / (name + ".py") for name in
                 ("release", "project", "project_cli", "project_spec", "project_seed", "schema_check",
                  "findings", "git_ops", "approval", "policy", "sandbox", "alignment")]
        files += [self.install / "profiles/cli-json-v1/observer.py", self.install / "schemas/project_spec.schema.json",
                  self.install / "schemas/alignment_review.schema.json"]
        pins = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}
        (self.authority / "observer-pins.json").write_text(json.dumps(pins))

    def withdraw(self, kind):
        if kind == "deleted":
            git(self.authority, "tag", "-d", "owner/cli")
        elif kind == "withdrawn":
            path = self.authority / ".lcb-policy.json"
            path.write_text(json.dumps(dict(json.loads(path.read_text()), approvers=[])))
            commit(self.authority, "Withdraw approval key")

    def write(self, spec):
        self.path.write_bytes((json.dumps(spec, ensure_ascii=False, indent=2) + "\n").encode())
        return self.path

    def sign(self, spec, key=None):
        self.write(spec)
        digest = hashlib.sha256(b"lcb-project-spec-v2\0" + self.path.read_bytes()).hexdigest()
        git(self.authority, "-c", "gpg.format=ssh", "-c", "user.signingkey=" + str(key or self.key),
            "tag", "-s", "-f", "-m", "lcb-approve " + digest, spec["approval_tag"])
        return digest

    def cli(self, repo, operation, *args, rc=0, stdin=None):
        return invoke(self.bin, repo, "project", operation, "--spec", self.path, *args, rc=rc, stdin=stdin)


@pytest.fixture(name="p9_owner")
def owner_context(tmp_path, p9_packed, monkeypatch):
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    return Owner(tmp_path, p9_packed)

def at_last_observation(owner, repo, operation, spec, action):
    """Run a competing publisher while the last real sample is in flight, after its subject has exited."""
    final_argv = spec["claims"][-1]["counterexample"][-1]["argv"]
    assert final_argv and sum(step["argv"] == final_argv for claim in spec["claims"]
                              for case in ("positive", "counterexample") for step in claim[case]) == 1
    marker = owner.path.with_name("final-sample")
    resume = owner.path.with_name("resume")
    observer = owner.install / "profiles/cli-json-v1/observer.py"
    with observer.open("a") as stream:
        stream.write(f"""
from pathlib import Path
import time
sample = observe

def observe(namespace, state, argv):
    result = sample(namespace, state, argv)
    if argv[-{len(final_argv)}:] == {final_argv!r}:
        Path({str(marker)!r}).touch()
        deadline = time.monotonic() + 30
        while not Path({str(resume)!r}).exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("fixture publisher did not release the sample")
            time.sleep(.02)
    return result
""")
    owner.pin()
    commit(owner.authority, "Provision synchronization fixture")
    command = [sys.executable, owner.bin, "--repo", repo, "project", operation, "--spec", owner.path]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            deadline = time.monotonic() + 30
            while not marker.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            assert marker.exists(), "command did not reach the final sample"
            action()
        finally:
            resume.touch()
            stdout, stderr = proc.communicate(timeout=30)
    assert stdout, stderr
    return proc.returncode, json.loads(stdout)

@contextmanager
def read_only(tree, *, keep=None):
    kept = Path(keep).resolve() if keep is not None else None
    modes = {p: p.stat().st_mode & 0o777 for p in [tree, *tree.rglob("*")]
             if not p.is_symlink() and not (kept and p.resolve().is_relative_to(kept))}
    try:
        for path, mode in modes.items():
            path.chmod(mode & ~0o222)
        yield
    finally:
        for path, mode in modes.items():
            path.chmod(mode)

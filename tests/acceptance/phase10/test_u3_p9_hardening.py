"""P10.U3: Phase 9 CLI, approval, seed and release hardening."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import jsonschema
import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
BASE = "refs/worktree/lcb-project/base"
BRIEF = ROOT / "profiles/records-cli-v1/brief.md"
# Byte-exact SHA-256 digests of `project_seed.files(_math_spec(), ...)` computed at unmodified `aa3f783`.
AA3F783_WAVE_FIRST_SHA256 = "ff52b93d66c4d16fb6ee5f0cbbd74aadb6dddd57ee20d748238d5a3c35927627"
AA3F783_WAVE_SECOND_SHA256 = "42d21652a8be496a43adcf60bcb0a33e01cdf6b041e08ea59b32e9ab8bb75f0a"
AA3F783_SEED_FILES_SHA256 = "260341b2f4d6212df9e15f449a4acd0644b3d178e2b2601d0e3afa63d522662f"

MATH = '''import sys
op, a, b = sys.argv[1:]
if op == "sum":
    print(int(a) + int(b))
elif op == "product":
    print(int(a) * int(b))
else:
    sys.exit(2)
'''


def _git(repo: Path, *args: object, check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *map(str, args)],
        capture_output=True,
        text=True,
        check=check,
        env=env,
    )


def _new_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Fixture")
    _git(repo, "config", "user.email", "fixture@example.invalid")
    return repo


def _commit(repo: Path, msg: str = "fixture") -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _invoke(
    lcb: Path,
    repo: Path,
    *args: object,
    rc: int = 0,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> dict:
    proc = subprocess.run(
        [sys.executable, str(lcb), "--repo", str(repo), *map(str, args)],
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == rc, (proc.args, proc.returncode, proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def _step(argv: list[str], value: object = None, exit_code: int = 0) -> dict:
    return {"argv": argv, "exit": exit_code, "expect": "empty" if value is None else "json", "value": value}


def _math_spec() -> dict:
    claims = [
        ("sum", "Add signed integers.", [_step(["sum", "-3", "4"], 1)], [_step(["sum", "0", "0"], 0)]),
        ("product", "Multiply all integers.", [_step(["product", "-3", "4"], -12)], [_step(["unknown", "1", "2"], exit_code=2)]),
    ]
    return {
        "version": "2.0",
        "profile": "cli-json-v1",
        "entrypoint": "app.py",
        "approval_tag": "owner/cli",
        "source": " ".join(c[1] for c in claims),
        "decisions": [{"question": "Runtime?", "answer": "Python"}],
        "assumptions": [],
        "waves": [
            {"id": "second", "paths": ["app.py"], "depends_on": ["first"]},
            {"id": "first", "paths": ["app.py"], "depends_on": []},
        ],
        "claims": [
            {"id": c[0], "quote": c[1], "wave": wave, "positive": c[2], "counterexample": c[3]}
            for c, wave in zip(claims, ("first", "second"), strict=True)
        ],
    }


@pytest.fixture(name="u3_packed", scope="session")
def _packed_bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("u3_bundle") / "lcb"
    _invoke(ROOT / "scripts/lcb.py", ROOT, "pack", "--target", "bare", "--format", "dir", "--output", dest)
    return dest


class _Owner:
    def __init__(self, where: Path, bundle: Path) -> None:
        self.install = where / "lcb"
        shutil.copytree(bundle, self.install)
        self.bin = self.install / "scripts/lcb.py"
        self.authority = _new_repo(self.install / "project-approvals")
        self.key = where / "owner-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)], check=True)
        policy = {
            "schema_version": "1.0",
            "verify_commands": [],
            "ci_commands": [],
            "locked_tests": [],
            "protected_paths": [],
            "approvers": ["owner " + self.key.with_suffix(".pub").read_text(encoding="utf-8").strip()],
        }
        (self.authority / ".lcb-policy.json").write_text(json.dumps(policy), encoding="utf-8")
        self.pin()
        _commit(self.authority, "Owner provisioning")
        self.path = where / "spec.json"

    def pin(self) -> dict[str, str]:
        files = [
            self.install / "scripts/lib" / (name + ".py")
            for name in (
                "release", "project", "project_cli", "project_spec", "project_seed", "schema_check",
                "findings", "git_ops", "approval", "policy", "sandbox", "alignment",
            )
        ]
        files += [
            self.install / "profiles/cli-json-v1/observer.py",
            self.install / "schemas/project_spec.schema.json",
            self.install / "schemas/alignment_review.schema.json",
        ]
        pins = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}
        (self.authority / "observer-pins.json").write_text(json.dumps(pins), encoding="utf-8")
        return pins

    def write(self, spec: dict) -> Path:
        self.path.write_bytes((json.dumps(spec, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return self.path

    def sign(self, spec: dict, *, key: Path | None = None, message: str | None = None) -> str:
        self.write(spec)
        digest = hashlib.sha256(b"lcb-project-spec-v2\0" + self.path.read_bytes()).hexdigest()
        extra = ["--cleanup=verbatim"] if message is not None else []
        msg = f"lcb-approve {digest}" if message is None else message
        _git(
            self.authority,
            "-c", "gpg.format=ssh",
            "-c", f"user.signingkey={key or self.key}",
            "tag", "-s", "-f", *extra, "-m", msg, spec["approval_tag"],
        )
        return digest

    def cli(self, repo: Path, operation: str, *args: object, rc: int = 0, cwd: Path | None = None) -> dict:
        return _invoke(self.bin, repo, "project", operation, "--spec", self.path, *args, rc=rc, cwd=cwd)


@pytest.fixture(name="u3_owner")
def _owner(tmp_path: Path, u3_packed: Path, monkeypatch: pytest.MonkeyPatch) -> _Owner:
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    return _Owner(tmp_path, u3_packed)


def _init_and_implement(owner: _Owner, repo: Path, spec: dict | None = None) -> tuple[dict, str]:
    spec = _math_spec() if spec is None else spec
    owner.sign(spec)
    owner.cli(repo, "init", rc=3)
    _git(repo, "config", "user.name", "Fixture")
    _git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH, encoding="utf-8")
    sha = _commit(repo, "Implement math CLI")
    return spec, sha


def _at_last_observation(owner: _Owner, repo: Path, operation: str, spec: dict, action) -> tuple[int, dict]:
    import time

    final_argv = spec["claims"][-1]["counterexample"][-1]["argv"]
    marker = owner.path.with_name("final-sample")
    resume = owner.path.with_name("resume")
    observer = owner.install / "profiles/cli-json-v1/observer.py"
    with observer.open("a", encoding="utf-8") as stream:
        stream.write(
            f"\nfrom pathlib import Path as _P\nimport time as _T\n_orig_observe = observe\n"
            f"def observe(namespace, state, argv):\n"
            f"    res = _orig_observe(namespace, state, argv)\n"
            f"    if argv[-{len(final_argv)}:] == {final_argv!r}:\n"
            f"        _P({str(marker)!r}).touch()\n"
            f"        dl = _T.monotonic() + 30\n"
            f"        while not _P({str(resume)!r}).exists():\n"
            f"            if _T.monotonic() >= dl:\n"
            f"                raise TimeoutError('sync timeout')\n"
            f"            _T.sleep(0.02)\n"
            f"    return res\n"
        )
    owner.pin()
    _commit(owner.authority, "Provision synchronization fixture")
    cmd = [sys.executable, str(owner.bin), "--repo", str(repo), "project", operation, "--spec", str(owner.path)]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            deadline = time.monotonic() + 30
            while not marker.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert marker.exists(), "command did not reach final sample"
            action()
        finally:
            resume.touch()
            stdout, stderr = proc.communicate(timeout=30)
    assert stdout, stderr
    return proc.returncode, json.loads(stdout)


# --- L193: project_seed decoupled from schema_check inspect.getsource -----------------------------------


def test_schema_check_comment_edit_preserves_older_baseline_acceptance(
    u3_owner: _Owner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Byte-exact parity with `aa3f783`: any drift in `STRICT_JSON_DECODER` or `project_seed.files()` fails immediately.
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from lib import project_seed

    seeded = project_seed.files(_math_spec(), {"tag": "owner/cli", "id": "0" * 64, "signer_fingerprint": "SHA256:fixture"})
    assert hashlib.sha256(seeded["tests/test_wave_first.py"].encode("utf-8")).hexdigest() == AA3F783_WAVE_FIRST_SHA256
    assert hashlib.sha256(seeded["tests/test_wave_second.py"].encode("utf-8")).hexdigest() == AA3F783_WAVE_SECOND_SHA256
    all_bytes = json.dumps(seeded, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert hashlib.sha256(all_bytes).hexdigest() == AA3F783_SEED_FILES_SHA256

    repo = tmp_path / "app"
    _init_and_implement(u3_owner, repo)
    assert hashlib.sha256((repo / "tests/test_wave_first.py").read_bytes()).hexdigest() == AA3F783_WAVE_FIRST_SHA256
    assert hashlib.sha256((repo / "tests/test_wave_second.py").read_bytes()).hexdigest() == AA3F783_WAVE_SECOND_SHA256
    first = u3_owner.cli(repo, "accept")
    assert first["status"] == "accepted"
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(first), encoding="utf-8")

    # Add a benign comment inside schema_check.load_json and re-pin (simulating a reviewed checker upgrade).
    sc_path = u3_owner.install / "scripts/lib/schema_check.py"
    text = sc_path.read_text(encoding="utf-8")
    # Insert a genuine Python comment just before the first statement of `load_json` (inside the function,
    # after its docstring) without depending on exact signature or documentation text, so any innocuous edit
    # to either still yields a real comment, not a docstring or string change.
    module = ast.parse(text)
    function = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "load_json")
    lines = text.splitlines(keepends=True)
    insert_at = function.body[0].lineno - 1  # 0-based index of the first statement, docstring included
    updated = "".join(lines[:insert_at] + ["    # Reviewed Phase 10 comment inside load_json.\n"] + lines[insert_at:])
    assert updated != text and ast.dump(module) == ast.dump(ast.parse(updated))
    sc_path.write_text(updated, encoding="utf-8")
    u3_owner.pin()
    _commit(u3_owner.authority, "Provision reviewed schema_check comment edit")

    # Baseline initialized before the schema_check edit MUST still accept without protected_input_changed!
    accepted = u3_owner.cli(repo, "accept")
    assert accepted["status"] == "accepted" and accepted["problems"] == []

    # Replaying against the pre-upgrade receipt surfaces checker upgrade in receipt_comparison, never protected_input_changed.
    compared = u3_owner.cli(repo, "accept", "--receipt", receipt, rc=3)
    assert compared["status"] == "partial"
    assert not any(p.startswith("protected_input_changed:") for p in compared["problems"])
    assert {"checker_files", "checker_sha256"} <= set(compared["receipt_comparison"]["changed_inputs"])


# --- F1: missing or corrupt schemas/project_spec.schema.json exits 5 ------------------------------------


@pytest.mark.parametrize(
    ("mode", "expected_reason"),
    [
        ("missing", "missing_checker:project_spec.schema.json"),
        ("corrupt_json", "observer_pin_mismatch"),
        ("invalid_schema", "observer_pin_mismatch"),
        ("tampered_valid_schema", "observer_pin_mismatch"),
    ],
)
@pytest.mark.parametrize("command", ["check", "init", "accept"])
def test_missing_or_corrupt_spec_schema_is_infrastructure_error(
    u3_owner: _Owner, tmp_path: Path, mode: str, expected_reason: str, command: str
) -> None:
    repo = tmp_path / "app"
    _init_and_implement(u3_owner, repo)
    assert u3_owner.cli(repo, "accept")["status"] == "accepted"

    schema_path = u3_owner.install / "schemas/project_spec.schema.json"
    receipt_schema = json.loads((u3_owner.install / "schemas/release_receipt.schema.json").read_text(encoding="utf-8"))
    if mode == "missing":
        schema_path.unlink()
    elif mode == "corrupt_json":
        schema_path.write_text("{broken\n", encoding="utf-8")
    elif mode == "invalid_schema":
        schema_path.write_text(
            json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "bogus_type"}),
            encoding="utf-8",
        )
    else:
        schema_path.write_text(
            json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "array"}),
            encoding="utf-8",
        )

    target = tmp_path / "fresh" if command == "init" else repo
    out = u3_owner.cli(target, command, rc=5)
    if command == "check":
        assert (out["status"], out["reason"], out["checks"]) == ("infrastructure_error", expected_reason, [])
    elif command == "init":
        assert out["code"] == "infrastructure_error"
        assert (out["details"]["status"], out["details"]["reason"], out["details"]["checks"]) == (
            "infrastructure_error", expected_reason, [],
        )
        assert not target.exists()
    else:
        assert out["status"] == "partial" and out["results"] == {}
        assert out["observation"] == {"status": "infrastructure_error", "reason": expected_reason, "checks": []}
        assert set(out["problems"]) == {expected_reason, "incomplete_oracle"}
        jsonschema.validate(out, receipt_schema)


@pytest.mark.parametrize(
    ("mode", "expected_reason"),
    [("missing", "missing_checker:project_spec.schema.json"), ("corrupt_json", "observer_pin_mismatch")],
)
def test_spec_check_missing_or_corrupt_schema_exits_5(
    u3_owner: _Owner, mode: str, expected_reason: str
) -> None:
    u3_owner.write(_math_spec())
    schema_path = u3_owner.install / "schemas/project_spec.schema.json"
    if mode == "missing":
        schema_path.unlink()
    else:
        schema_path.write_text("{broken\n", encoding="utf-8")
    out = u3_owner.cli(u3_owner.authority, "spec-check", rc=5)
    assert out["code"] == "infrastructure_error" and out["details"]["reason"] == expected_reason


# --- F2: committed in-snapshot relative *.py symlink skipped during compile -----------------------------


def test_snapshot_relative_py_symlink_does_not_fail_build(u3_owner: _Owner, tmp_path: Path) -> None:
    repo = _new_repo(tmp_path / "repo")
    u3_owner.sign(_math_spec())
    (repo / "app.py").write_text(MATH, encoding="utf-8")
    (repo / "data.txt").write_text("not valid python :::\n", encoding="utf-8")
    (repo / "alias.py").symlink_to("data.txt")
    _commit(repo, "Add relative .py symlink to text file")
    out = u3_owner.cli(repo, "check")
    assert out["status"] == "green"

    # Regular sibling .py with invalid syntax must still fail build.
    (repo / "broken.py").write_text("if :\n", encoding="utf-8")
    _commit(repo, "Add broken sibling module")
    bad = u3_owner.cli(repo, "check", rc=3)
    assert (bad["status"], bad["reason"], bad["checks"]) == ("invalid_artifact", "build_failed", [])


# --- F3: empty AUTHORITY/.git in unrecorded linked worktree returns approval_invalid --------------------


def test_empty_authority_git_in_unrecorded_worktree_returns_approval_invalid(u3_packed: Path, tmp_path: Path) -> None:
    source = _new_repo(tmp_path / "source")
    (source / "readme.txt").write_text("ok\n", encoding="utf-8")
    _commit(source)
    linked = tmp_path / "linked"
    _git(source, "worktree", "add", "--detach", linked, "HEAD")

    bundle = linked / "lcb"
    shutil.copytree(u3_packed, bundle)
    (bundle / "project-approvals" / ".git").mkdir(parents=True)
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(_math_spec()), encoding="utf-8")

    out = _invoke(bundle / "scripts/lcb.py", source, "project", "spec-check", "--spec", spec_path, "--require-approval", rc=3)
    assert out["code"] == "approval_invalid"
    assert str(linked) not in out.get("error", "")

    # Real authority repo with broken git config still preserves native unsafe_git_config.
    auth = _new_repo(bundle / "project-approvals")
    (auth / ".git/config").write_text("[broken\n", encoding="utf-8")
    bad_cfg = _invoke(bundle / "scripts/lcb.py", source, "project", "spec-check", "--spec", spec_path, "--require-approval", rc=3)
    assert bad_cfg["code"] == "unsafe_git_config"


# --- L189: empty ssh-keygen -lf output and relative user.signingkey -------------------------------------


def test_dedicated_keys_handles_empty_keygen_and_relative_signingkey(u3_owner: _Owner, tmp_path: Path) -> None:
    u3_owner.sign(_math_spec())
    target = _new_repo(tmp_path / "target")
    workdir = tmp_path / "workdir"
    workdir.mkdir()

    # Relative user.signingkey resolved against cwd: matching approver key refused, distinct key allowed.
    other = tmp_path / "other-key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(other)], check=True)
    shutil.copyfile(other.with_suffix(".pub"), workdir / "other.pub")
    _git(target, "config", "user.signingkey", "other.pub")
    assert u3_owner.cli(target, "spec-check", "--require-approval", cwd=workdir)["approval"]

    shutil.copyfile(u3_owner.key.with_suffix(".pub"), workdir / "rel.pub")
    _git(target, "config", "user.signingkey", "rel.pub")
    refused = u3_owner.cli(target, "spec-check", "--require-approval", rc=3, cwd=workdir)
    assert refused["code"] == "approval_invalid"

    # Empty exit-0 output from `ssh-keygen -lf` exits 3 approval_invalid (never exit 1 IndexError).
    real_keygen = shutil.which("ssh-keygen")
    assert real_keygen is not None
    bins = tmp_path / "bins"
    bins.mkdir()
    for name in ("git", "ssh-add"):
        found = shutil.which(name)
        if found:
            (bins / name).symlink_to(found)
    shim = bins / "ssh-keygen"
    shim.write_text(
        f'#!/bin/sh\ncase "$*" in *-lf*) exit 0 ;; *) exec {real_keygen} "$@" ;; esac\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    harness = (
        "import sys; sys.path.insert(0, sys.argv.pop(1)); import lcb; from lib import git_ops; "
        "git_ops.SYSTEM_BIN_PATH = sys.argv.pop(1); sys.exit(lcb.main(sys.argv[1:]))"
    )
    proc = subprocess.run(
        [
            sys.executable, "-c", harness, str(u3_owner.bin.parent), str(bins),
            "--repo", str(target), "project", "spec-check", "--spec", str(u3_owner.path), "--require-approval",
        ],
        cwd=str(workdir),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 3, (proc.returncode, proc.stdout, proc.stderr)
    assert json.loads(proc.stdout)["code"] == "approval_invalid"


# --- L190: project check --spec refuses --seed ----------------------------------------------------------


def test_project_check_spec_refuses_seed(u3_owner: _Owner, tmp_path: Path) -> None:
    repo = _new_repo(tmp_path / "repo")
    u3_owner.sign(_math_spec())
    (repo / "app.py").write_text(MATH, encoding="utf-8")
    _commit(repo)
    assert u3_owner.cli(repo, "check")["status"] == "green"
    out = u3_owner.cli(repo, "check", "--seed", "baseline", rc=2)
    assert out["code"] == "invalid_project_seed"


# --- L191: strict observer-pins.json validation and git cat-file blob -----------------------------------


@pytest.mark.parametrize("bad_pin", ["stray_key", "non_hex", "uppercase_hex", "short_hex", "tree_entry"])
def test_observer_pins_strict_validation_and_blob_only(u3_owner: _Owner, tmp_path: Path, bad_pin: str) -> None:
    repo = _new_repo(tmp_path / "repo")
    u3_owner.sign(_math_spec())
    (repo / "app.py").write_text(MATH, encoding="utf-8")
    _commit(repo)
    assert u3_owner.cli(repo, "check")["status"] == "green"

    pinfile = u3_owner.authority / "observer-pins.json"
    if bad_pin == "tree_entry":
        pinfile.unlink()
        pinfile.mkdir()
        (pinfile / "nested").write_text("x\n", encoding="utf-8")
    else:
        pins = json.loads(pinfile.read_text(encoding="utf-8"))
        if bad_pin == "stray_key":
            pins["stray.py"] = "0" * 64
        elif bad_pin == "non_hex":
            pins["project_seed.py"] = "g" * 64
        elif bad_pin == "uppercase_hex":
            pins["project_seed.py"] = pins["project_seed.py"].upper()
        else:
            pins["project_seed.py"] = pins["project_seed.py"][:-1]
        pinfile.write_text(json.dumps(pins), encoding="utf-8")
    _commit(u3_owner.authority, f"Bad pin {bad_pin}")
    out = u3_owner.cli(repo, "check", rc=5)
    assert (out["status"], out["reason"], out["checks"]) == ("infrastructure_error", "observer_pin_mismatch", [])


# --- L192: observer child-pid without exit-code -> abnormal_exit & stdout EOF at 5 s deadline -----------


@pytest.mark.parametrize(
    ("status_line", "expected_reason"),
    [('{"child-pid": 4242}\n', "abnormal_exit"), ("", "isolation_unavailable")],
)
def test_observer_status_without_exit_code_classification(
    u3_owner: _Owner, tmp_path: Path, status_line: str, expected_reason: str
) -> None:
    repo = _new_repo(tmp_path / "repo")
    u3_owner.sign(_math_spec())
    (repo / "app.py").write_text(MATH, encoding="utf-8")
    _commit(repo)

    bins = tmp_path / "bins"
    bins.mkdir()
    for name in ("git", "ssh-keygen"):
        found = shutil.which(name)
        assert found is not None
        (bins / name).symlink_to(found)
    fake_bwrap = bins / "bwrap"
    fake_bwrap.write_text(
        f"""#!{sys.executable}
import os, sys
if "--json-status-fd" in sys.argv:
    fd = int(sys.argv[sys.argv.index("--json-status-fd") + 1])
    payload = {status_line!r}.encode("utf-8")
    if payload:
        os.write(fd, payload)
    sys.exit(0)
# Namespace probe passes.
sys.exit(0)
""",
        encoding="utf-8",
    )
    fake_bwrap.chmod(0o755)
    harness = (
        "import sys; sys.path.insert(0, sys.argv.pop(1)); import lcb; from lib import git_ops; "
        "git_ops.SYSTEM_BIN_PATH = sys.argv.pop(1); sys.exit(lcb.main(sys.argv[1:]))"
    )
    proc = subprocess.run(
        [
            sys.executable, "-c", harness, str(u3_owner.bin.parent), str(bins),
            "--repo", str(repo), "project", "check", "--spec", str(u3_owner.path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 5, (proc.returncode, proc.stdout, proc.stderr)
    out = json.loads(proc.stdout)
    assert (out["status"], out["reason"], out["checks"]) == ("infrastructure_error", expected_reason, [])


def test_observer_capture_allows_stdout_eof_at_deadline() -> None:
    observer_path = ROOT / "profiles/cli-json-v1/observer.py"
    ns: dict = {}
    exec(compile(observer_path.read_bytes(), str(observer_path), "exec"), ns)
    real_os = ns["os"]
    real_time = ns["time"]

    def _capture_reaching_deadline_on_first_read(
        proc: subprocess.Popen[bytes], *, on_first_read=None
    ) -> dict:
        now = 100.0
        assert proc.stdout is not None
        target_fd = proc.stdout.fileno()
        seen_data = False

        def _read_proxy(fd: int, size: int) -> bytes:
            nonlocal now, seen_data
            data = real_os.read(fd, size)
            if fd == target_fd and data and not seen_data:
                seen_data = True
                if on_first_read is not None:
                    on_first_read()
                now = 105.0
            return data

        os_proxy = types.SimpleNamespace(**{k: getattr(real_os, k) for k in dir(real_os)})
        os_proxy.read = _read_proxy
        time_proxy = types.SimpleNamespace(**{k: getattr(real_time, k) for k in dir(real_time)})
        time_proxy.monotonic = lambda: now
        ns["os"] = os_proxy
        ns["time"] = time_proxy
        try:
            return ns["capture"](proc)
        finally:
            ns["os"] = real_os
            ns["time"] = real_time

    # 1) Child writes b"1\n" and reaches EOF before the 5 s deadline arrives on the first read -> succeeds.
    proc = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdout.write('1\\n')"], stdout=subprocess.PIPE)
    try:
        proc.wait(timeout=5)
        result = _capture_reaching_deadline_on_first_read(proc)
    finally:
        if proc.stdout:
            proc.stdout.close()
        proc.wait(timeout=5)
    assert result == {"raw": b"1\n"}

    # 2) Child writes b"1\n" then keeps running with no EOF when the 5 s deadline arrives -> timeout.
    proc2 = subprocess.Popen(
        [sys.executable, "-c", "import sys, time; sys.stdout.write('1\\n'); sys.stdout.flush(); time.sleep(10)"],
        stdout=subprocess.PIPE,
    )
    try:
        result2 = _capture_reaching_deadline_on_first_read(proc2)
    finally:
        proc2.kill()
        if proc2.stdout:
            proc2.stdout.close()
        proc2.wait(timeout=5)
    assert result2 == {"error": "timeout"}

    # 3) Unread bytes are still waiting in stdout when the 5 s deadline arrives -> timeout (never extends deadline).
    proc3 = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; sys.stdout.write('1\\n'); sys.stdout.flush(); sys.stdin.read(1); sys.stdout.write('2\\n')",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        def _release_second_chunk() -> None:
            assert proc3.stdin is not None
            proc3.stdin.close()
            proc3.wait(timeout=5)

        result3 = _capture_reaching_deadline_on_first_read(proc3, on_first_read=_release_second_chunk)
    finally:
        if proc3.stdin and not proc3.stdin.closed:
            proc3.stdin.close()
        if proc3.poll() is None:
            proc3.kill()
        if proc3.stdout:
            proc3.stdout.close()
        proc3.wait(timeout=5)
    assert result3 == {"error": "timeout"}


# --- F4 & L195: non-root base_ok=False, single hash pass, post-check base-ref corruption/repacking ------


def test_non_root_base_skips_project_seed_generation(u3_owner: _Owner, tmp_path: Path) -> None:
    repo = tmp_path / "app"
    _, sha = _init_and_implement(u3_owner, repo)
    _git(repo, "update-ref", BASE, sha)

    marker = tmp_path / "seed-files-called"
    seed_mod = u3_owner.install / "scripts/lib/project_seed.py"
    seed_mod.write_text(
        seed_mod.read_text(encoding="utf-8")
        + f"\n_orig_files = files\ndef files(spec, approval):\n    Path({str(marker)!r}).touch()\n    return _orig_files(spec, approval)\n",
        encoding="utf-8",
    )
    u3_owner.pin()
    _commit(u3_owner.authority, "Instrument project_seed.files")

    report = u3_owner.cli(repo, "accept", rc=3)
    assert report["status"] == "partial"
    assert report["problems"] == ["unrelated_project_base"]
    assert not marker.exists()


@pytest.mark.parametrize("corruption", ["repacked", "corrupted", "legacy"])
def test_post_check_base_ref_corruption_yields_partial_receipt(
    u3_owner: _Owner, tmp_path: Path, corruption: str
) -> None:
    repo = tmp_path / "app"
    spec, _ = _init_and_implement(u3_owner, repo)
    base = _git(repo, "rev-parse", BASE).stdout.strip()
    loose = repo / ".git" / BASE

    def tamper() -> None:
        if corruption == "repacked":
            (repo / ".git/packed-refs").write_text(f"# pack-refs with: peeled fully-peeled sorted \n{base} {BASE}\n", encoding="utf-8")
        elif corruption == "corrupted":
            loose.write_text("not-a-valid-sha\n", encoding="utf-8")
        else:
            loose.unlink()
            _git(repo, "update-ref", "refs/lcb/project-base", base)

    rc, report = _at_last_observation(u3_owner, repo, "accept", spec, tamper)
    assert rc == 3 and report["status"] == "partial" and report["problems"] == ["project_base_moved"]
    schema = json.loads((u3_owner.install / "schemas/release_receipt.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(report, schema)


def test_accept_spec_hashes_checker_files_once(u3_owner: _Owner, tmp_path: Path) -> None:
    repo = tmp_path / "app"
    _init_and_implement(u3_owner, repo)
    harness = """
import sys
sys.path.insert(0, sys.argv.pop(1))
import lcb
from lib import release
def fail_reread(path):
    raise AssertionError(f"unexpected second hash pass on {path}")
release._file_digest = fail_reread
sys.exit(lcb.main(sys.argv[1:]))
"""
    proc = subprocess.run(
        [
            sys.executable, "-c", harness, str(u3_owner.bin.parent),
            "--repo", str(repo), "project", "accept", "--spec", str(u3_owner.path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    assert json.loads(proc.stdout)["status"] == "accepted"


# --- L188 & frozen-test gaps M5a / M8 -------------------------------------------------------------------


def test_raw_cr_tag_first_line_refused_in_project_and_legacy_approval(u3_owner: _Owner, tmp_path: Path) -> None:
    # Project approval (M5a): raw \r in first line refused even though git verify-tag accepts the signature.
    spec = _math_spec()
    u3_owner.write(spec)
    digest = hashlib.sha256(b"lcb-project-spec-v2\0" + u3_owner.path.read_bytes()).hexdigest()
    u3_owner.sign(spec, message=f"lcb-approve {digest}\r\n")
    signers = tmp_path / "signers"
    signers.write_text("owner " + u3_owner.key.with_suffix(".pub").read_text(encoding="utf-8"), encoding="utf-8")
    _git(u3_owner.authority, "-c", f"gpg.ssh.allowedSignersFile={signers}", "verify-tag", spec["approval_tag"])
    out = u3_owner.cli(u3_owner.authority, "spec-check", "--require-approval", rc=3)
    assert out["code"] == "approval_invalid"

    # Legacy approval (L188): raw \r and surrounding whitespace refused; exact line accepted.
    repo = _new_repo(tmp_path / "legacy")
    policy = {
        "schema_version": "1.0",
        "verify_commands": [["pytest"]],
        "ci_commands": [["pytest"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": [],
        "approvers": ["owner " + u3_owner.key.with_suffix(".pub").read_text(encoding="utf-8").strip()],
    }
    (repo / ".lcb-policy.json").write_text(json.dumps(policy), encoding="utf-8")
    (repo / "migrations").mkdir()
    (repo / "migrations/001.sql").write_text("select 1;\n", encoding="utf-8")
    _commit(repo, "Initial")
    stopped = _invoke(
        u3_owner.bin, repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", "pytest", rc=4
    )
    msg = stopped["approval_request"]["message"]
    signing = ["-c", "gpg.format=ssh", "-c", f"user.signingkey={u3_owner.key}"]
    for bad_tag, bad_msg in [("lcb-approve/cr", msg + "\r\n"), ("lcb-approve/pad", " " + msg + "\n")]:
        _git(repo, *signing, "tag", "-s", "--cleanup=verbatim", "-m", bad_msg, bad_tag)
        rejected = _invoke(
            u3_owner.bin, repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", "pytest",
            "--approval", bad_tag, rc=3,
        )
        assert rejected["code"] == "approval_invalid"
    _git(repo, *signing, "tag", "-s", "-m", msg, "lcb-approve/exact")
    ok = _invoke(
        u3_owner.bin, repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", "pytest",
        "--approval", "lcb-approve/exact", rc=0,
    )
    assert ok["scope"]["approval"]["tag"] == "lcb-approve/exact"

    # Active scope loses protected-path approval if its tag has a leading space (`approved_targets` re-verifies),
    # and regains approval once re-signed with exact first line via default `cleanup=strip`.
    hook_payload = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(repo / "migrations/001.sql")}, "cwd": str(repo)})
    _git(repo, *signing, "tag", "-s", "-f", "--cleanup=verbatim", "-m", " " + msg + "\n", "lcb-approve/exact")
    denied_hook = subprocess.run(
        [sys.executable, str(u3_owner.bin), "--repo", str(repo), "guard", "--mode", "hook-claude-pretool"],
        input=hook_payload, capture_output=True, text=True, timeout=30, check=True,
        env={k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"},
    )
    assert json.loads(denied_hook.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    _git(repo, *signing, "tag", "-s", "-f", "-m", msg, "lcb-approve/exact")
    allowed_hook = subprocess.run(
        [sys.executable, str(u3_owner.bin), "--repo", str(repo), "guard", "--mode", "hook-claude-pretool"],
        input=hook_payload, capture_output=True, text=True, timeout=30, check=True,
        env={k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"},
    )
    assert json.loads(allowed_hook.stdout) == {}


def test_run_sample_rejects_simultaneous_error_and_exit_and_strips_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    # M8 regression: simultaneous "error" + "exit" + "raw" must not pass as a valid observation.
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from lib import project_cli

    bogus = project_cli.run_sample(lambda *_: {"error": "bogus", "exit": 0, "raw": b""}, [], "", [])
    assert bogus == {"error": "invalid_observation"}
    known = project_cli.run_sample(lambda *_: {"error": "timeout", "exit": 0, "raw": b""}, [], "", [])
    assert known == {"error": "timeout"}
    valid = project_cli.run_sample(lambda *_: {"exit": 0, "raw": b"1\n", "extra": "drop"}, [], "", [])
    assert valid == {"exit": 0, "raw": b"1\n"}


# --- L184 & L185: P9.U1 structured error polish ---------------------------------------------------------


def test_non_dir_ancestor_and_bootstrap_nested_refusal_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # L184: regular file ancestor outside any repo gives structured exit 3 project_not_empty, never exit 1 internal_error.
    blocker = tmp_path / "blocker"
    blocker.write_text("file\n", encoding="utf-8")
    out = _invoke(ROOT / "scripts/lcb.py", blocker / "child", "project", "init", "--brief", BRIEF, rc=3)
    assert out["code"] == "project_not_empty"

    # L185: _bootstrap inside an enclosing repo returns nested_project rather than project_not_empty.
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from lib import project
    from lib.git_ops import LcbError

    parent = _new_repo(tmp_path / "parent")
    nested = parent / "sub"
    nested.mkdir()
    with pytest.raises(LcbError) as exc:
        project._bootstrap(nested, {}, prepared={"app.py": "pass\n"})
    assert (exc.value.exit_code, exc.value.code) == (3, "nested_project")

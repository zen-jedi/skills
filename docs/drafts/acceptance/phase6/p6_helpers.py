"""Helpers for phase-6 acceptance tests. Frozen: do not edit (see docs/specs/phase-6.md)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase2"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase3"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase4"))

from p2_helpers import deny_rules, namespaces_work, profile  # noqa: E402
from p3_helpers import LCB, LCB_ROOT, PY, clean_env, commit_all, git, lcb, make_repo, policy, write  # noqa: E402
from p4_helpers import PLAN, git_dir, lcb_timeout, start_run  # noqa: E402

__all__ = [
    "BASE",
    "BRIEF",
    "Clock", "ClockSpun",
    "JOURNAL",
    "LCB",
    "LCB_ROOT",
    "LEGACY_BASE",
    "PLAN",
    "PY",
    "FakeOpenCode",
    "clean_env",
    "commit_all",
    "denied_paths",
    "drive",
    "deny_rules",
    "git",
    "git_dir",
    "in_sandbox",
    "lcb",
    "lcb_in_sandbox",
    "lcb_timeout",
    "loose_ref",
    "make_project",
    "make_repo",
    "make_reftable_repo",
    "move_to_packed",
    "namespaces_work",
    "needs_namespaces",
    "needs_reftable",
    "parse",
    "plant_packed",
    "policy",
    "prefix",
    "profile",
    "project_cli",
    "rev",
    "rewrite_journal",
    "review_plan",
    "review_policy",
    "run_plan_file",
    "start_run",
    "write",
]

JOURNAL = "refs/worktree/lcb-runs/default"
BASE = "refs/worktree/lcb-project/base"
LEGACY_BASE = "refs/lcb/project-base"
# The records CLI brief `pack` ships; `project init` reads it as its default brief.
BRIEF = LCB_ROOT / "profiles" / "records-cli-v1" / "brief.md"
PACKED_HEADER = "# pack-refs with: peeled fully-peeled sorted \n"


def prefix(root: Path) -> str:
    """`lcb_prefix()` for `root`: what every `excludedCommands` entry, hint and `next.command` starts with."""
    return f"python3 {LCB.resolve()} --repo {root.resolve()}"


def parse(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    try:
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        data = {"_raw_stdout": proc.stdout}
    data.setdefault("_stderr", proc.stderr[-2000:])
    return data


def rev(repo: Path, ref: str) -> str | None:
    proc = git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def loose_ref(directory: Path, ref: str) -> Path:
    """Where the files backend keeps `ref` as a loose file under `directory` (a git dir or the common dir)."""
    return directory.joinpath(*ref.split("/"))


def plant_packed(common: Path, ref: str, sha: str) -> None:
    """Add `<sha> <ref>` to `<common>/packed-refs`, as a sandboxed agent can (the file is not denied)."""
    packed = common / "packed-refs"
    lines = packed.read_text(encoding="utf-8").splitlines(keepends=True) if packed.exists() else [PACKED_HEADER]
    entries = sorted([*(line for line in lines[1:] if not line.endswith(f" {ref}\n")), f"{sha} {ref}\n"],
                     key=lambda line: line.split(" ", 1)[1])
    packed.write_text(lines[0] + "".join(entries), encoding="utf-8")


def move_to_packed(repo: Path, ref: str) -> str:
    """Keep `ref`'s value but only in `packed-refs`: the loose file lcb wrote is gone. Returns the value."""
    sha = rev(repo, ref)
    assert sha, f"{ref} does not exist"
    loose = loose_ref(git_dir(repo), ref)
    assert loose.is_file(), f"{ref} is not a loose ref"
    plant_packed(Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()), ref, sha)
    loose.unlink()
    assert rev(repo, ref) == sha and not loose.exists()
    return sha


def rewrite_journal(repo: Path, ref: str, change: Any) -> str:
    """Publish a new journal commit whose `state.json` is `change(state)`, written loose from the host: a journal
    rewritten before phase 6, or by anything else that could write the ref. Returns the new commit."""
    old = rev(repo, ref)
    assert old, ref
    state = json.loads(git(repo, "show", f"{old}:state.json").stdout)
    change(state)
    env = clean_env(repo.parent / "home")
    blob = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input=json.dumps(state),
                          env=env, capture_output=True, text=True, check=True).stdout.strip()
    tree = subprocess.run(["git", "-C", str(repo), "mktree"], input=f"100644 blob {blob}\tstate.json\n", env=env,
                          capture_output=True, text=True, check=True).stdout.strip()
    parents = git(repo, "show", "-s", "--format=%P", old).stdout.split()
    args = [arg for sha in parents for arg in ("-p", sha)]
    commit = subprocess.run(["git", "-C", str(repo), "commit-tree", tree, *args, "-m", "LCB run checkpoint"],
                            env={**env, "GIT_AUTHOR_NAME": "LCB", "GIT_AUTHOR_EMAIL": "lcb@localhost",
                                 "GIT_COMMITTER_NAME": "LCB", "GIT_COMMITTER_EMAIL": "lcb@localhost"},
                            capture_output=True, text=True, check=True).stdout.strip()
    git(repo, "update-ref", ref, commit, old)
    assert loose_ref(git_dir(repo), ref).is_file()
    return commit


def needs_namespaces(tmp_path: Path) -> None:
    if not namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces (`unshare -rm`) to imitate the sandbox's denies")


def needs_reftable() -> None:
    """Skip only where git is older than 2.45, which cannot create a reftable repository."""
    out = subprocess.run(["git", "--version"], capture_output=True, text=True, check=True).stdout
    match = re.search(r"(\d+)\.(\d+)", out)
    assert match, out
    if (int(match.group(1)), int(match.group(2))) < (2, 45):
        pytest.skip(f"needs git >= 2.45 to create a reftable repository ({out.strip()})")


def denied_paths(repo: Path, out: dict[str, Any]) -> list[Path]:
    """The existing paths the profile's `Edit` deny rules name (`./rel`, `./rel/**`, `//abs`, `//abs/**`): what
    the Linux sandbox binds read-only. A rule for a missing path is left out (the sandbox would plant a
    placeholder there, which these tests do not need)."""
    paths = []
    for rule in deny_rules(out):
        if not (rule.startswith("Edit(") and rule.endswith(")")):
            continue
        spec = rule[len("Edit("):-1].removesuffix("/**")
        if any(ch in spec for ch in "*?["):
            continue
        if spec.startswith("//"):
            path = Path(spec[1:])
        elif spec.startswith("./"):
            path = repo / spec[2:]
        else:
            continue
        if os.path.lexists(path):
            paths.append(path)
    return list(dict.fromkeys(paths))


def in_sandbox(read_only: list[Path], *cmd: str, cwd: Path, env: dict[str, str],
               stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run cmd in a private user+mount namespace with each path bound read-only over itself, as the Linux sandbox
    denies an `Edit` path: everything else (the rest of the git dir included) stays writable."""
    mounts = " && ".join(f'mount --bind "{p}" "{p}" && mount -o remount,bind,ro "{p}"' for p in read_only)
    script = f"{mounts} && exec \"$@\"" if mounts else 'exec "$@"'
    return subprocess.run(["unshare", "-rm", "sh", "-c", script, "sh", *cmd], cwd=cwd, env=env, input=stdin,
                          capture_output=True, text=True, check=False, timeout=300)


def lcb_in_sandbox(repo: Path, out: dict[str, Any], *args: str,
                   env: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    """`lcb --repo repo ...` under the profile `out`'s denies (see `in_sandbox`)."""
    proc = in_sandbox(denied_paths(repo, out), PY, str(LCB), "--repo", str(repo), *args, cwd=repo,
                      env=env or clean_env(repo.parent / "home"))
    return proc.returncode, parse(proc)


def run_plan_file(path: Path, **overrides: Any) -> Path:
    path.write_text(json.dumps({**PLAN, **overrides}), encoding="utf-8")
    return path


def review_policy() -> dict[str, Any]:
    """The fixture policy, also allowing the `python -c` verifiers of these tests' plans."""
    base = policy()
    return policy(verify_commands=[*base["verify_commands"], [PY, "-c"]])


def review_plan(path: Path, server: str, *, verify: list[str] | None = None, max_attempts: int = 1) -> Path:
    """A one-task OpenCode review plan whose verifier accepts the reply `73`."""
    plan = {
        "goal": "Review",
        "mode": "review",
        "opencode": {"server": server, "max_attempts": max_attempts},
        "tasks": [{"id": "only", "prompt": "Reply 73.",
                   "verify": verify or [PY, "-c", "import sys; assert sys.stdin.read() == '73'"]}],
    }
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path


def make_reftable_repo(tmp_path: Path, *, name: str = "repo", commit: bool = True) -> Path:
    """A repository whose refs live in reftable, with the fixture policy committed (unless `commit` is false)."""
    (tmp_path / "home").mkdir(exist_ok=True)
    repo = tmp_path / name
    git(tmp_path, "init", "-q", "-b", "main", "--ref-format=reftable", str(repo))
    assert git(repo, "config", "--local", "extensions.refStorage").stdout.strip() == "reftable"
    if commit:
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.com"),
                           ("commit.gpgsign", "false")):
            git(repo, "config", key, value)
        write(repo, "README.md", "x\n")
        write(repo, ".lcb-policy.json", json.dumps(policy(), indent=2) + "\n")
        commit_all(repo, "fixture")
    return repo.resolve()


class ClockSpun(BaseException):
    """Not an `Exception`, so `lcb.main` cannot turn it into an `internal_error` result: the test sees it."""


class Clock:
    """A monotonic clock for `coordinator` and `opencode` only. It moves only when they sleep (or a test moves it),
    so no `--wait-seconds` budget depends on the machine's load. A loop that never sleeps would spin forever on it
    where a wall clock would end it at the budget, so `SPIN` reads without a sleep in between fail the test."""

    SPIN = 200

    def __init__(self) -> None:
        self.now = 1000.0
        self.reads = 0

    def monotonic(self) -> float:
        self.reads += 1
        if self.reads > self.SPIN:
            raise ClockSpun(f"read the clock {self.SPIN} times without sleeping: a loop waits on wall-clock time")
        return self.now

    def sleep(self, seconds: float) -> None:
        self.reads = 0
        self.now += max(0.0, seconds)


def drive(repo: Path, *args: str, clock: Clock | None = None,
          env: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    """`run drive` in this process under a `Clock`: with the fake server's `pending` option it saves a pending
    attempt after exactly the budget's worth of polling, however slowly claim and prepare run."""
    import lcb
    from lib import coordinator, opencode

    clock = clock or Clock()
    out = io.StringIO()
    with mock.patch.object(coordinator, "time", clock), mock.patch.object(opencode, "time", clock), \
            mock.patch.dict(os.environ, env or {}), contextlib.redirect_stdout(out):
        code = lcb.main(["--repo", str(repo), "run", "drive", *args])
    return code, json.loads(out.getvalue())


# `project init` with git but no bubblewrap on lcb's binary search path: it records the baseline (and its base ref)
# and exits 5 `isolation_unavailable` instead of running its first check (as in phase 5's test_u1_project).
_NO_RUNNER = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import lcb; from lib import git_ops; "
              "git_ops.SYSTEM_BIN_PATH = sys.argv.pop(1); sys.exit(lcb.main(sys.argv[1:]))")


def project_cli(target: Path, *args: str, no_runner: bool = True,
                extra_env: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    """`lcb --repo target project ...`; with `no_runner`, bubblewrap is hidden from lcb."""
    home = target.parent / "home"
    home.mkdir(exist_ok=True)
    env = {**clean_env(home), **(extra_env or {})}
    if no_runner:
        bins = target.parent / "git-only-bin"
        bins.mkdir(exist_ok=True)
        if not (bins / "git").exists():
            (bins / "git").symlink_to(shutil.which("git") or "/usr/bin/git")
        cmd = [PY, "-B", "-c", _NO_RUNNER, str(LCB.parent), str(bins)]
    else:
        cmd = [PY, "-B", str(LCB)]
    proc = subprocess.run([*cmd, "--repo", str(target), "project", *args], cwd=target.parent, env=env,
                          capture_output=True, text=True, timeout=300, check=False)
    return proc.returncode, parse(proc)


def make_project(tmp_path: Path, name: str = "project") -> tuple[Path, str]:
    """A records project made by `project init` (no first check run). Returns its root and baseline commit."""
    target = tmp_path / name
    rc, out = project_cli(target, "init", "--brief", str(BRIEF))
    assert rc == 5 and out.get("reason") == "isolation_unavailable", out
    target = target.resolve()
    for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.com"), ("commit.gpgsign", "false")):
        git(target, "config", key, value)
    return target, out["sha"]


class FakeOpenCode:
    """Phase 5's fake OpenCode 2.4 server (`tests/acceptance/phase5/test_u4_opencode.py::host`), copied with two
    additions: it records every request (method, path and `Authorization` header), and `stall` holds every GET
    until `release()`, a listener that never answers in time, so a client's socket timeout fires whatever the
    machine's load. `options["pending"]` keeps a prompted session running, as phase 5's `pending` option does."""

    def __init__(self, bind: str = "127.0.0.1") -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.options: dict[str, Any] = {"answer": "73", "failure": False, "pending": False, "prompt_posts": 0}
        self.requests: list[tuple[str, str, str | None]] = []
        self.stall = threading.Event()
        self.stalled = threading.Event()  # a GET entered the stall
        self.released = threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def reply(self, payload: Any) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def do_POST(self) -> None:  # noqa: N802
                fake.requests.append(("POST", self.path, self.headers.get("Authorization")))
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/session":
                    s = fake.sessions.setdefault(body["id"], {"info": body})
                    self.reply({"data": s["info"]})
                    return
                _, _, _, sid, endpoint = self.path.split("/")
                s = fake.sessions[sid]
                assert endpoint == "prompt"
                fake.options["prompt_posts"] += 1
                s.setdefault("user", {**body, "type": "user"})
                s["outcome"] = "failed" if fake.options["failure"] else "succeeded"
                s["answer"] = fake.options["answer"]
                self.reply({"data": {"id": body["id"], "sessionID": sid}})

            def do_GET(self) -> None:  # noqa: N802
                fake.requests.append(("GET", self.path, self.headers.get("Authorization")))
                if fake.stall.is_set():
                    fake.stalled.set()
                    fake.released.wait(60)
                sid = self.path.split("/")[3]
                s = fake.sessions[sid]
                messages: list[dict[str, Any]] = []
                if user := s.get("user"):
                    messages.append(user)
                    if "type=user" not in self.path and not fake.options["pending"]:
                        if s["outcome"] == "succeeded":
                            messages.append({"type": "assistant", "id": "msg_answer_" + sid,
                                             "model": s["info"]["model"], "finish": "stop",
                                             "content": [{"type": "text", "text": s["answer"]}]})
                        messages.append({"type": "idle", "outcome": s["outcome"]})
                if "order=desc" in self.path:
                    messages.reverse()
                self.reply({"data": messages})

        self.server = ThreadingHTTPServer((bind, 0), Handler)
        self.port = self.server.server_port
        self.url = f"http://{bind}:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def release(self) -> None:
        self.stall.clear()
        self.released.set()

    @contextmanager
    def running(self) -> Iterator[FakeOpenCode]:
        self.thread.start()
        try:
            yield self
        finally:
            self.release()
            self.server.shutdown()
            self.thread.join()
            self.server.server_close()

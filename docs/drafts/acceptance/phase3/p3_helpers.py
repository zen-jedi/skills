"""Helpers for phase-3 acceptance tests. Frozen: do not edit (see docs/specs/phase-3.md)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase2"))

from p2_helpers import (  # noqa: E402
    LCB,
    LCB_ROOT,
    PY,
    PYTEST,
    PYTEST_CMD,
    clean_env,
    commit_all,
    deny_rules,
    git,
    lcb,
    make_repo,
    policy,
    profile,
    read_receipt,
    violation_codes,
    write,
)

__all__ = [
    "CRASH_HOOK_VARS",
    "FIXED_DATES",
    "LCB",
    "LCB_ROOT",
    "PY",
    "PYTEST",
    "PYTEST_CMD",
    "QUEUE",
    "SCENARIOS",
    "SCHEMAS",
    "bwrap_works",
    "checkout_state",
    "clean_env",
    "commit_all",
    "deny_rules",
    "git",
    "lcb",
    "lcb_raw",
    "make_repo",
    "policy",
    "profile",
    "queue_repo",
    "read_receipt",
    "schema",
    "violation_codes",
    "write",
]

# The Stage A benchmark (P3.U1) lives next to the acceptance tests, in tests/scenarios/.
SCENARIOS = (Path(__file__).resolve().parents[2] / "scenarios").resolve()
QUEUE = SCENARIOS / "phase_a" / "queue"
SCHEMAS = LCB_ROOT / "schemas"
FIXED_DATES = {"GIT_AUTHOR_DATE": "2001-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2001-01-01T00:00:00Z"}
# The crash hook (LCB_CRASH_AT, honoured only with LCB_TEST_HOOKS=1) must never leak in from the developer's shell:
# every lcb process these tests start inherits os.environ through clean_env. Tests that crash lcb set both explicitly.
CRASH_HOOK_VARS = ("LCB_CRASH_AT", "LCB_TEST_HOOKS")
for _var in CRASH_HOOK_VARS:
    os.environ.pop(_var, None)


def schema(name: str) -> dict[str, Any]:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def lcb_raw(
    repo: Path,
    *args: str,
    lcb_py: Path = LCB,
    bytecode: bool = False,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `lcb_py --repo repo ...` and return the process, stdout unparsed (for byte-for-byte comparisons)."""
    env = clean_env(repo.parent / "home", bytecode=bytecode)
    env.update(extra_env or {})
    return subprocess.run([PY, str(lcb_py), "--repo", str(repo), *args], check=False, cwd=repo, env=env,
                          capture_output=True, text=True, timeout=120)


def queue_repo(tmp_path: Path, name: str = "project") -> tuple[Path, str]:
    """A repository whose only commit holds the Stage A queue service (api.py, delivery.py, worker.py)."""
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.com"), ("commit.gpgsign", "false")):
        git(repo, "config", key, value)
    for source in sorted(QUEUE.glob("*.py")):
        shutil.copyfile(source, repo / source.name)
    git(repo, "add", "-A")
    env = {**clean_env(tmp_path / "home"), **FIXED_DATES}
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "Queue service"], env=env, check=True,
                   capture_output=True)
    return repo.resolve(), git(repo, "rev-parse", "HEAD").stdout.strip()


def checkout_state(repo: Path) -> dict[str, str]:
    """Digest of every file in the work tree (tracked, untracked and ignored) and of the index."""
    state: dict[str, str] = {}
    for path in sorted(repo.rglob("*")):
        rel = path.relative_to(repo)
        if rel.parts[0] == ".git" and rel != Path(".git/index"):
            continue
        if path.is_symlink():
            state[rel.as_posix()] = "link:" + os.readlink(path)
        elif path.is_file():
            state[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        elif path.is_dir():
            state[rel.as_posix()] = "dir"
    return state


def bwrap_works() -> bool:
    """Whether this host can create the bubblewrap namespace `review check` runs reviewers and probes in."""
    for candidate in ("/usr/bin/bwrap", "/bin/bwrap", "/usr/local/bin/bwrap"):
        if os.access(candidate, os.X_OK):
            probe = subprocess.run([candidate, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"],
                                   capture_output=True, check=False)
            return probe.returncode == 0
    return False

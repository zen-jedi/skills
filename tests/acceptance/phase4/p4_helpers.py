"""Helpers for phase-4 acceptance tests. Frozen: do not edit (see docs/specs/phase-4.md)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase2"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase3"))

from p1_helpers import lcb_at  # noqa: E402
from p2_helpers import in_namespace, namespaces_work  # noqa: E402
from p3_helpers import (  # noqa: E402
    LCB,
    PY,
    PYTEST,
    PYTEST_CMD,
    clean_env,
    commit_all,
    git,
    lcb,
    make_repo,
    policy,
    violation_codes,
    write,
)

__all__ = [
    "JOURNAL_CLI",
    "LCB",
    "PY",
    "PYTEST",
    "PYTEST_CMD",
    "clean_env",
    "commit_all",
    "git",
    "git_dir",
    "journal",
    "lcb",
    "lcb_timeout",
    "lcb_with",
    "make_repo",
    "namespaces_work",
    "policy",
    "start_run",
    "violation_codes",
    "write",
]

JOURNAL_CLI = Path(__file__).resolve().with_name("journal_cli.py")
PLAN = {  # the shape `build.plan` gives a `project build`
    "goal": "Add two modules",
    "mode": "build",
    "budget": 2,
    "opencode": {"server": "http://127.0.0.1:9", "max_attempts": 1},
    "tasks": [
        {"id": "first", "prompt": "Add one.", "verify": [*PYTEST, "tests/test_app.py"], "depends_on": []},
        {"id": "second", "prompt": "Add two.", "verify": [*PYTEST, "tests/test_app.py"], "depends_on": ["first"]},
    ],
}


def git_dir(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--absolute-git-dir").stdout.strip())


def journal(repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    """One journal operation of `project build` (`start`, `status` or `claim`; see journal_cli.py)."""
    return lcb_at(JOURNAL_CLI, repo, *args)


def start_run(repo: Path, tmp_path: Path) -> dict[str, Any]:
    """Start the journal of the two-task build above on `repo` (no scope); the plan lives outside the checkout."""
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(PLAN), encoding="utf-8")
    rc, out = journal(repo, "start", "--plan", str(plan))
    assert rc == 0 and out.get("event") == "started", out
    return out


def lcb_with(
    repo: Path,
    placeholders: list[Path],
    *args: str,
    source: str = os.devnull,
    lcb_py: Path = LCB,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Run lcb with `source` bound over each path in `placeholders`, as the Linux sandbox binds /dev/null over a
    denied path that does not exist. Each path must not exist: an empty file is made as the mount point and
    removed afterwards, so the host keeps no trace of it."""
    made = []
    for path in placeholders:
        assert not os.path.lexists(path), f"{path} exists; a placeholder only stands for a missing path"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        made.append(path)
    env = clean_env(repo.parent / "home")
    env.update(extra_env or {})
    try:
        proc = in_namespace({p: source for p in placeholders}, PY, str(lcb_py), "--repo", str(repo), *args,
                            cwd=repo, env=env)
    finally:
        for path in made:
            path.unlink()
    try:
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        data = {"_raw_stdout": proc.stdout}
    data.setdefault("_stderr", proc.stderr[-2000:])
    return proc.returncode, data


def lcb_timeout(repo: Path, *args: str, timeout: float = 30,
                lcb_py: Path = LCB) -> subprocess.CompletedProcess[str] | None:
    """Run lcb with a timeout; None when it did not finish (it blocked)."""
    try:
        return subprocess.run([PY, str(lcb_py), "--repo", str(repo), *args], cwd=repo,
                              env=clean_env(repo.parent / "home"), capture_output=True, text=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return None

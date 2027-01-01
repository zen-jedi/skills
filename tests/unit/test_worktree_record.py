"""Linked worktrees are refused, and the records older lcb versions kept of them stop no command."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from conftest import git_run, init_git_repo

Runner = Callable[..., subprocess.CompletedProcess[str]]
POLICY = {"schema_version": "1.0", "verify_commands": [["pytest"]], "ci_commands": [["pytest"]],
          "protected_paths": ["migrations/**"], "locked_tests": [], "approvers": []}


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo", files={"src/app.py": "x = 1\n", ".lcb-policy.json": json.dumps(POLICY)})


def _lcb(run_lcb: Runner, repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), *args)
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


def _triage(run_lcb: Runner, repo: Path) -> tuple[int, dict[str, Any]]:
    return _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                "--allowed-paths", "src/**")


def _recorded_worktree(repo: Path, home: Path, wt: Path) -> Path:
    """A linked worktree with the record and index entry an older `lcb worktree create` wrote; its record."""
    git_run(repo, "worktree", "add", "-q", str(wt))
    own, key = repo / ".git" / "worktrees" / wt.name, hashlib.sha256(str(wt).encode("utf-8")).hexdigest()[:32]
    st = own.lstat()
    record = repo / ".git" / "lcb" / "worktrees" / f"{key}.json"
    index = home / ".local" / "state" / "lcb" / "worktrees" / f"{key}.json"
    for path, data in (
        (record, {"path": str(wt), "git_dir": str(own), "git_dir_id": f"{st.st_dev}:{st.st_ino}"}),
        (index, {"path": str(wt), "git_common_dir": str(repo / ".git")}),
    ):
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
    return record


def test_worktree_records_are_not_a_scope_record_and_survive_a_release(
    tmp_path: Path, run_lcb: Runner, clean_home: Path
) -> None:
    repo = _repo(tmp_path)
    record = _recorded_worktree(repo, clean_home, tmp_path / "old")
    rc, out = _triage(run_lcb, repo)  # `.git/lcb` already holds the worktree record: not a tampered scope
    assert rc == 0, out
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert rc == 0 and out.get("released") is True, out
    assert record.is_file() and not (repo / ".git" / "lcb" / "scope.json").exists()
    rc, out = _triage(run_lcb, repo)
    assert rc == 0, out


def test_a_worktree_an_older_version_recorded_is_refused(
    tmp_path: Path, run_lcb: Runner, clean_home: Path
) -> None:
    wt = tmp_path / "old"
    _recorded_worktree(_repo(tmp_path), clean_home, wt)
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and out.get("code") == "foreign_git_dir" and "separate clone" in out["error"], out

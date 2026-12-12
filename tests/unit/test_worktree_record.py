"""P1.U3: a linked worktree is recognised only from the record `lcb worktree create` writes."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from lcb_worktree import lcb_worktree

from conftest import git_run, init_git_repo
from lib.git_ops import git_dirs, read_regular_file, worktree_index_dir, worktree_key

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


@pytest.fixture
def made(tmp_path: Path, clean_home: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    """(main repo, worktree at a --path, the worktree's record under the main git dir)."""
    repo = _repo(tmp_path)
    wt = lcb_worktree(monkeypatch, clean_home, repo, "beta", path=tmp_path / "elsewhere" / "beta")
    return repo, wt, repo / ".git" / "lcb" / "worktrees" / f"{worktree_key(wt)}.json"


def test_create_records_path_and_git_dir(made: tuple[Path, Path, Path]) -> None:
    repo, wt, record = made
    own = (repo / ".git" / "worktrees" / "beta").resolve()
    st = own.lstat()
    data = json.loads(record.read_text(encoding="utf-8"))
    assert set(data) == {"path", "git_dir", "git_dir_id", "generation"}
    assert data["path"] == str(wt) and data["git_dir"] == str(own)
    assert data["git_dir_id"] == f"{st.st_dev}:{st.st_ino}"
    # an additive opaque per-creation generation token: hex, cryptographically random per creation ...
    assert isinstance(data["generation"], str) and re.fullmatch(r"[0-9a-f]{32}", data["generation"])
    # ... mirrored by a privately written regular marker in the worktree's git admin dir
    marker = own / "lcb-generation"
    assert marker.is_file() and not marker.is_symlink()
    assert read_regular_file(marker).decode("utf-8").strip() == data["generation"]
    index = worktree_index_dir()
    assert index is not None
    entry = json.loads((index / f"{worktree_key(wt)}.json").read_text(encoding="utf-8"))
    assert entry == {"path": str(wt), "git_common_dir": str((repo / ".git").resolve())}
    assert git_dirs(wt) == (wt, own, (repo / ".git").resolve())


def test_a_record_without_the_generation_field_still_works(made: tuple[Path, Path, Path], run_lcb: Runner) -> None:
    _repo_dir, wt, record = made  # a legitimate record written before the field existed
    own = (repo_git_dir := git_dirs(wt))[1]
    assert (own / "lcb-generation").is_file()
    (own / "lcb-generation").unlink()  # the marker only backs the field when the field is present
    data = json.loads(record.read_text(encoding="utf-8"))
    del data["generation"]
    record.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
    assert _triage(run_lcb, wt)[0] == 0  # benign routine roundtrip on a legacy record
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 0 and out.get("ok") is True, out
    assert git_dirs(wt) == repo_git_dir


def test_a_record_with_a_null_generation_field_is_refused(
    made: tuple[Path, Path, Path], run_lcb: Runner
) -> None:
    _repo_dir, wt, record = made  # only an absent key is legacy; an explicit null is malformed
    data = json.loads(record.read_text(encoding="utf-8"))
    data["generation"] = None
    record.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and out.get("code") == "foreign_git_dir", out
    assert "invalid generation token" in out["error"], out


def test_worktree_records_are_not_a_scope_record_and_survive_a_release(
    made: tuple[Path, Path, Path], run_lcb: Runner
) -> None:
    repo, _wt, record = made
    rc, out = _triage(run_lcb, repo)  # `.git/lcb` already holds the worktree record: not a tampered scope
    assert rc == 0, out
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert rc == 0 and out.get("released") is True, out
    assert record.is_file() and not (repo / ".git" / "lcb" / "scope.json").exists()
    rc, out = _triage(run_lcb, repo)
    assert rc == 0, out


def test_a_missing_index_entry_or_record_refuses(made: tuple[Path, Path, Path], run_lcb: Runner) -> None:
    _repo_dir, wt, record = made
    assert _triage(run_lcb, wt)[0] == 0
    index = worktree_index_dir()
    assert index is not None
    entry = index / f"{worktree_key(wt)}.json"
    saved = entry.read_bytes()
    entry.unlink()
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and out.get("code") == "foreign_git_dir" and "no record" in out["error"], out
    entry.write_bytes(saved)
    assert _lcb(run_lcb, wt, "scope", "show")[0] == 0
    record.unlink()
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and out.get("code") == "foreign_git_dir", out


def test_an_index_entry_naming_a_fake_main_repo_is_refused(
    made: tuple[Path, Path, Path], run_lcb: Runner, tmp_path: Path
) -> None:
    _repo_dir, wt, _record = made
    fake = init_git_repo(tmp_path / "fake", files={"x.txt": "x\n"})
    index = worktree_index_dir()
    assert index is not None
    entry = index / f"{worktree_key(wt)}.json"
    entry.write_text(json.dumps({"path": str(wt), "git_common_dir": str(fake / ".git")}), encoding="utf-8")
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and out.get("code") == "foreign_git_dir", out  # the fake main holds no record of it


def test_remove_forgets_the_worktree(made: tuple[Path, Path, Path], run_lcb: Runner) -> None:
    _repo_dir, wt, record = made
    rc, out = _lcb(run_lcb, _repo_dir, "worktree", "remove", "--path", str(wt))
    assert rc == 0 and out.get("removed") is True, out
    index = worktree_index_dir()
    assert index is not None
    assert not record.exists() and not (index / f"{worktree_key(wt)}.json").exists()


def test_a_plain_git_worktree_is_refused(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    wt = tmp_path / "plain"
    git_run(repo, "worktree", "add", "-q", str(wt))
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and out.get("code") == "foreign_git_dir" and "lcb.py worktree create" in out["error"], out


def test_a_worktree_profile_denies_the_record_that_chooses_its_git_dir(made: tuple[Path, Path, Path]) -> None:
    from lib import sandbox

    repo, wt, _record = made
    deny = sandbox.build_profile(wt)["permissions"]["deny"]
    index = worktree_index_dir()
    assert index is not None
    assert f"Edit(/{(repo / '.git' / 'lcb').resolve()}/**)" in deny, deny
    assert f"Edit(/{index}/**)" in deny, deny


def test_a_plain_worktree_reusing_a_removed_one_s_path_is_refused(
    made: tuple[Path, Path, Path], run_lcb: Runner
) -> None:
    repo, wt, record = made
    git_run(repo, "worktree", "remove", str(wt))  # plain git: lcb's record stays behind
    git_run(repo, "worktree", "add", "-q", str(wt))  # same path, same admin dir name
    assert record.is_file()
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and out.get("code") == "foreign_git_dir", out


def test_a_worktree_that_cannot_be_recorded_is_rolled_back(tmp_path: Path, run_lcb: Runner, clean_home: Path) -> None:
    repo = _repo(tmp_path)
    blocker = clean_home / ".local" / "state" / "lcb" / "worktrees"
    blocker.parent.mkdir(parents=True)
    blocker.write_text("not a directory\n", encoding="utf-8")  # the index cannot be written
    rc, out = _lcb(run_lcb, repo, "worktree", "create", "gamma")
    assert rc == 3 and out.get("code") == "worktree_record_failed", out
    assert out["details"]["rolled_back"] is True and "Next:" in out["error"], out
    assert not Path(out["details"]["path"]).exists()
    assert git_run(repo, "branch", "--list", "lcb/gamma").stdout.strip() == ""
    assert not (repo / ".git" / "worktrees" / f"{repo.name}-gamma").exists()


def test_create_without_a_usable_home_makes_nothing(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    res = run_lcb("--repo", str(repo), "worktree", "create", "delta", env={"HOME": "relative/home"})
    out = json.loads(res.stdout)
    assert res.returncode == 2 and out.get("code") == "no_worktree_index", out
    assert git_run(repo, "branch", "--list", "lcb/delta").stdout.strip() == ""
    assert not (repo.parent / ".lcb-worktrees").exists()

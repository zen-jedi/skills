"""P1.U3: inside the Linux sandbox a denied path that does not exist is a character device (`/dev/null` bound over
an empty file). git lists it as untracked but cannot add it, so every untracked list lcb builds, and the tree hash,
leave it out. The acceptance test binds /dev/null for real and skips without user namespaces; this one fakes
`lstat` so it runs everywhere."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from conftest import init_git_repo
from lib import git_ops, guard, triage

_CHAR_DEVICE = os.stat_result((stat.S_IFCHR | 0o666, 0, 0, 1, 0, 0, 0, 0, 0, 0))


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo", files={"src/app.py": "x = 1\n"})


@pytest.fixture
def placeholder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """(repo, `.bash_profile`): an empty file that lstat reports as a character device, as the sandbox shows it."""
    repo = _repo(tmp_path)
    path = repo / ".bash_profile"
    path.touch()
    real = os.lstat

    def fake_lstat(p: os.PathLike[str] | str, *args: object, **kwargs: object) -> os.stat_result:
        return _CHAR_DEVICE if Path(p) == path else real(p, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "lstat", fake_lstat)
    return repo, path


def test_git_can_store_only_files_links_and_dirs(placeholder: tuple[Path, Path]) -> None:
    repo, _path = placeholder
    assert not git_ops.git_can_store(repo, ".bash_profile")
    (repo / "link").symlink_to("src/app.py")
    assert git_ops.git_can_store(repo, "src/app.py") and git_ops.git_can_store(repo, "link")
    assert git_ops.git_can_store(repo, "src") and git_ops.git_can_store(repo, "gone")


def test_tree_hash_leaves_a_placeholder_out(placeholder: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    repo, path = placeholder
    (repo / "new.txt").write_text("kept\n", encoding="utf-8")  # an ordinary untracked file still counts
    with_placeholder = git_ops.compute_tree_hash(repo)
    monkeypatch.setattr(os, "lstat", os.stat)  # back to the real file system view
    path.unlink()
    assert with_placeholder == git_ops.compute_tree_hash(repo)
    (repo / "new.txt").unlink()
    assert with_placeholder != git_ops.compute_tree_hash(repo)


def test_untracked_lists_leave_a_placeholder_out(placeholder: tuple[Path, Path]) -> None:
    repo, _path = placeholder
    (repo / "new.txt").write_text("kept\n", encoding="utf-8")
    assert triage._dirty_status_paths(repo) == ["new.txt"]
    assert guard._collect_working_changes(repo) == {"new.txt"}
    files, untracked = triage._list_repo_and_untracked_files(repo, None)
    assert ".bash_profile" not in files and untracked == ["new.txt"], (files, untracked)


def test_a_real_untracked_file_is_still_listed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / ".bash_profile").touch()
    assert triage._dirty_status_paths(repo) == [".bash_profile"]
    assert guard._collect_working_changes(repo) == {".bash_profile"}


def test_a_placeholder_alone_in_an_untracked_directory_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    (repo / ".vscode").mkdir()
    path = repo / ".vscode" / "settings.json"
    path.touch()
    real = os.lstat
    monkeypatch.setattr(os, "lstat", lambda p, *a, **k: _CHAR_DEVICE if Path(p) == path else real(p, *a, **k))
    assert triage._dirty_status_paths(repo) == []  # not a `.vscode/` entry
    assert guard._collect_working_changes(repo) == set()


def test_a_non_utf8_name_cannot_be_hidden_behind_a_fifo(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    with open(os.path.join(os.fsencode(repo), b"src", b"\xff.py"), "wb") as fh:  # git lists it, lossily decoded
        fh.write(b"x = 2\n")
    os.mkfifo(repo / "src" / "\ufffd.py")  # what the decoded name points at; git never lists a FIFO
    assert git_ops.git_can_store(repo, "src/\ufffd.py")
    assert "src/\ufffd.py" in guard._collect_working_changes(repo)
    assert "src/\ufffd.py" in triage._dirty_status_paths(repo)

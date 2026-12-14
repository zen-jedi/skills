"""P1.U3 / P2.U3: inside the Linux sandbox a denied path that does not exist is a character device (`/dev/null`
bound over an empty file). git lists it as untracked but cannot add it, so every untracked list lcb builds, and the
tree hash, leave it out. Any other special file stays a change, and the tree hash (and `verify`) refuse it with
`unstorable_path`. The acceptance tests bind for real and skip without user namespaces; these fake `lstat` so they
run everywhere."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib import git_ops, guard, triage
from lib.git_ops import LcbError

# P2.U3: a placeholder carries /dev/null's `st_rdev`; any other character device is not one.
_CHAR_DEVICE = os.stat_result((stat.S_IFCHR | 0o666, 0, 0, 1, 0, 0, 0, 0, 0, 0), {"st_rdev": os.stat(os.devnull).st_rdev})
_OTHER_CHAR_DEVICE = os.stat_result(
    (stat.S_IFCHR | 0o666, 0, 0, 1, 0, 0, 0, 0, 0, 0), {"st_rdev": os.stat(os.devnull).st_rdev + 1}
)
_FIFO = os.stat_result((stat.S_IFIFO | 0o644, 0, 0, 1, 0, 0, 0, 0, 0, 0))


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
    (repo / ".bash_profile").write_text("export X=1\n", encoding="utf-8")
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


@pytest.mark.parametrize("fake", [_OTHER_CHAR_DEVICE, _FIFO], ids=["other-char-device", "fifo"])
def test_any_other_special_file_stays_a_change_and_refuses_the_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake: os.stat_result
) -> None:
    repo = _repo(tmp_path)
    path = repo / "data.txt"
    path.touch()  # git lists it (a regular file on disk), as it lists a special file bound over one
    real = os.lstat
    monkeypatch.setattr(os, "lstat", lambda p, *a, **k: fake if Path(p) == path else real(p, *a, **k))
    assert not git_ops.is_sandbox_placeholder(repo, "data.txt") and git_ops.is_unstorable(repo, "data.txt")
    assert triage._dirty_status_paths(repo) == ["data.txt"]
    assert guard._collect_working_changes(repo) == {"data.txt"}
    _files, untracked = triage._list_repo_and_untracked_files(repo, None)
    assert untracked == ["data.txt"]
    with pytest.raises(LcbError) as exc:
        git_ops.compute_tree_hash(repo)
    assert exc.value.code == "unstorable_path" and exc.value.exit_code == 3
    assert exc.value.details["paths"] == ["data.txt"]
    assert [v["code"] for v in exc.value.details["violations"]] == ["unstorable_path"]
    assert "Next: remove" in exc.value.message


def test_a_fffd_name_is_never_a_placeholder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(os, "lstat", lambda p, *a, **k: _CHAR_DEVICE)
    assert not git_ops.is_sandbox_placeholder(repo, "src/\ufffd.py")
    assert not git_ops.is_unstorable(repo, "src/\ufffd.py")  # handed to git, as in phase 1


def test_the_tree_walk_finds_what_git_never_lists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No caller's global or system git config: an excludes file listing `env/` would change the result.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text("build/\n*.log\n!keep.log\n.venv/\n", encoding="utf-8")
    git_run(repo, "add", ".gitignore")  # tracked, so `.venv/` is skipped as a virtualenv, not just dropped
    git_run(repo, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "ignore rules")
    os.mkfifo(repo / "src" / "pipe")  # git never lists a FIFO created in place
    (repo / "build").mkdir()
    os.mkfifo(repo / "build" / "pipe")  # ignored
    os.mkfifo(repo / "x.log")  # ignored
    os.mkfifo(repo / "keep.log")  # re-included by `!keep.log`
    for skipped in (".lcb", ".venv"):
        (repo / skipped).mkdir()
        os.mkfifo(repo / skipped / "pipe")
    (repo / ".venv" / "pyvenv.cfg").write_text("home = /usr\n", encoding="utf-8")
    (repo / "-dash").mkdir()
    os.mkfifo(repo / "-dash" / "p")  # a leading dash is a path, not an option
    assert git_ops.unstorable_in_tree(repo) == ["-dash/p", "keep.log", "src/pipe"]
    # A virtualenv no tracked ignore rule covers is walked, `pyvenv.cfg` or not (P13.U10).
    (repo / "env").mkdir()
    os.mkfifo(repo / "env" / "pipe")
    (repo / "env" / "pyvenv.cfg").write_text("home = /usr\n", encoding="utf-8")
    assert git_ops.unstorable_in_tree(repo) == ["-dash/p", "env/pipe", "keep.log", "src/pipe"]


def test_the_tree_walk_leaves_a_placeholder_out(placeholder: tuple[Path, Path]) -> None:
    repo, _path = placeholder
    assert git_ops.unstorable_in_tree(repo) == []


def test_pathspec_magic_in_a_walked_name_cannot_make_it_ignored(tmp_path: Path) -> None:
    # Sent bare, git reads `:x` and `:/x` as pathspec magic for `x`, which `/x` (and info/exclude) ignores.
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text("/x\n*.log\n", encoding="utf-8")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "exclude").write_text("/y\n", encoding="utf-8")
    os.mkfifo(repo / ":x")
    (repo / ":").mkdir()
    os.mkfifo(repo / ":" / "x")
    os.mkfifo(repo / ":y")
    os.mkfifo(repo / "x")  # an ordinary ignored FIFO is still dropped
    os.mkfifo(repo / "pipe.log")
    assert git_ops.unstorable_in_tree(repo) == [":/x", ":x", ":y"]


def test_a_non_utf8_name_is_never_ignored(tmp_path: Path) -> None:
    # It would reach git as `?x`, which `[?]x` ignores.
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text("[?]x\n", encoding="utf-8")
    os.mkfifo(os.path.join(os.fsencode(repo), b"\xffx"))
    os.mkfifo(repo / "?x")  # a real `?x` is still ignored
    assert git_ops.unstorable_in_tree(repo) == ["\udcffx"]


def test_verify_refuses_a_non_utf8_fifo_with_json(tmp_path: Path, run_lcb) -> None:  # type: ignore[no-untyped-def]
    repo = _repo(tmp_path)
    os.mkfifo(os.path.join(os.fsencode(repo), b"\xfey"))
    res = run_lcb("--repo", str(repo), "verify", "--", "true")
    assert res.returncode == 3, res.stderr
    payload = json.loads(res.stdout)
    assert payload["code"] == "unstorable_path"
    assert payload["details"]["paths"] == ["\\xfey"]
    assert not (repo / ".lcb" / "verify_receipt.json").exists()

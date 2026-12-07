"""Project writers check their actual repository under the lock."""

import fcntl
import os

import pytest
from p9_helpers import ROOT, git, invoke, new_repo

BRIEF = ROOT / "profiles/records-cli-v1/brief.md"


@pytest.mark.parametrize("operation", ["init", "build"])
def test_absent_nested_target_has_no_side_effect(tmp_path, operation):
    parent = new_repo(tmp_path / "parent")
    target = parent / "one" / "two"
    extra = ["--server", "http://127.0.0.1:1"] if operation == "build" else []
    out = invoke(ROOT / "scripts/lcb.py", target, "project", operation, "--brief", BRIEF, *extra, rc=3)
    assert (out["code"], (parent / "one").exists()) == ("nested_project", False)


@pytest.mark.parametrize("operation", ["init", "build"])
@pytest.mark.parametrize("guard", ["require_safe_git_config", "require_own_git_dir", "require_files_ref_storage"])
def test_repository_arriving_at_flock_is_rechecked(tmp_path, monkeypatch, capsys, operation, guard):
    # Deterministic rendezvous. A second process initializes a benign repository immediately before flock.
    # Stop at the guard and inspect the held lock and untouched Git state.
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import lcb
    from lib import project, sandbox
    from lib.git_ops import LcbError

    target = tmp_path / "fresh"
    actual = fcntl.flock
    checked = []
    def rendezvous(fd, flags):
        if not (target / ".git").exists():
            git(target, "init", "-q", "-b", "main")
        return actual(fd, flags)

    def checked_inside_lock(root):
        another = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with pytest.raises(BlockingIOError):
                actual(another, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(another)
        checked.append(root)
        raise LcbError("fixture stops after checking the lock", 3, code="checked_under_lock")

    monkeypatch.setattr(fcntl, "flock", rendezvous)
    module = project if guard == "require_files_ref_storage" else sandbox
    monkeypatch.setattr(module, guard, checked_inside_lock)
    # The baseline can reach drive. This fixture ends there without contacting a provider.
    from lib import coordinator
    monkeypatch.setattr(coordinator, "drive", lambda args: 0)
    extra = ["--server", "http://127.0.0.1:1"] if operation == "build" else []
    assert lcb.main(["--repo", str(target), "project", operation, "--brief", str(BRIEF), *extra]) == 3
    assert checked == [target] and "checked_under_lock" in capsys.readouterr().out
    assert list(target.iterdir()) == [target / ".git"]
    assert git(target, "show-ref", check=False).stdout == ""

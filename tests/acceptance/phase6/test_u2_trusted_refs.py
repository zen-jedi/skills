"""P6.U2: lcb trusts only refs it wrote. See docs/specs/phase-6.md.

A value git finds only in `packed-refs` (which the sandbox can write, F6/F9) is never adopted, not even one equal to
what lcb would have written. The reftable cases skip, with a reason, only where git is older than 2.45.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import p6_helpers as h
import pytest


def _common(repo: Path) -> Path:
    return Path(h.git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())


def _assert_not_adopted(rc: int, out: dict, what: str) -> None:
    assert rc == 3 and out.get("code") == "run_changed", (what, out)
    assert "packed" in out["error"] and "ask a human" in out["error"], (what, out["error"])


# The journal.

PACKED = ["packed-only", "beside-equal", "beside-other"]


def _plant(repo: Path, ref: str, how: str, other: str) -> str:
    """A `packed-refs` entry for `ref`: instead of the loose file lcb wrote (with its value), or next to it with the
    same or another value. Returns the value git now resolves."""
    if how == "packed-only":
        return h.move_to_packed(repo, ref)
    value = h.rev(repo, ref)
    h.plant_packed(_common(repo), ref, value if how == "beside-equal" else other)
    assert h.loose_ref(h.git_dir(repo), ref).is_file()
    assert h.rev(repo, ref) == value, "git still prefers the loose file"
    return value


@pytest.mark.parametrize("how", PACKED)
@pytest.mark.parametrize("args", [["run", "status"], ["run", "resume", "--worker", "w1"],
                                  ["run", "resume", "--token", "0" * 32], ["run", "start", "--plan", "PLAN"]])
def test_any_packed_entry_for_the_journal_stops_every_reader(tmp_path: Path, args: list[str], how: str) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    h.start_run(repo, tmp_path)
    rc, status = h.lcb(repo, "run", "status")
    assert rc == 0, "with only the loose journal lcb wrote, nothing changes"
    value = _plant(repo, h.JOURNAL, how, h.rev(repo, "HEAD"))
    args = [str(h.run_plan_file(tmp_path / "again.json")) if a == "PLAN" else a for a in args]

    rc, out = h.lcb(repo, *args)
    _assert_not_adopted(rc, out, (how, args))
    assert h.rev(repo, h.JOURNAL) == value, "the journal is not moved"
    assert h.loose_ref(h.git_dir(repo), h.JOURNAL).exists() == (how != "packed-only"), "nor made loose"


def _mangle(repo: Path, ref: str, how: str) -> None:
    """Change what the loose file of `ref` says, or the directory it is read through, from the host."""
    loose = h.loose_ref(h.git_dir(repo), ref)
    if how == "symbolic":
        loose.write_text("ref: refs/heads/main\n", encoding="utf-8")
    elif how == "garbage":
        loose.write_text("not an object id\n", encoding="utf-8")
    elif how == "symlinked-file":  # the loose file itself, made after the profile
        target = repo.parent / "elsewhere-ref"
        target.write_text(loose.read_text(encoding="utf-8"), encoding="utf-8")
        loose.unlink()
        loose.symlink_to(target)
        assert h.rev(repo, ref) == target.read_text(encoding="utf-8").strip(), "git follows the link"
    else:  # a symlinked directory holding a valid file, made after the profile
        value = loose.read_text(encoding="utf-8")
        moved = repo.parent / "elsewhere"
        moved.mkdir()
        (moved / loose.name).write_text(value, encoding="utf-8")
        for child in loose.parent.iterdir():
            child.unlink()
        loose.parent.rmdir()
        loose.parent.symlink_to(moved, target_is_directory=True)
        assert h.rev(repo, ref) == value.strip(), "git follows the link"


MANGLED = ["symbolic", "garbage", "symlinked-file", "symlinked-directory"]


@pytest.mark.parametrize("how", MANGLED)
@pytest.mark.parametrize("args", [["run", "status"], ["run", "resume", "--worker", "w1"]])
def test_a_journal_that_is_not_a_direct_object_id_in_a_real_directory_is_refused(tmp_path: Path, args: list[str],
                                                                                 how: str) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    h.start_run(repo, tmp_path)
    _mangle(repo, h.JOURNAL, how)
    rc, out = h.lcb(repo, *args)
    assert rc == 3 and out.get("code") == "run_changed", (how, args, out)


@pytest.mark.parametrize("how", MANGLED)
@pytest.mark.parametrize("command", ["init", "build"])
def test_a_project_base_that_is_not_a_direct_object_id_in_a_real_directory_is_refused(tmp_path: Path, command: str,
                                                                                      how: str) -> None:
    target, sha = h.make_project(tmp_path)
    rc, out = h.profile(target)
    assert rc == 0, out
    _mangle(target, h.BASE, how)
    args = ["init", "--brief", str(h.BRIEF)] if command == "init" else ["build", "--server", "http://127.0.0.1:9",
                                                                     "--wait-seconds", "1"]
    rc, out = h.project_cli(target, *args)
    assert rc == 3 and out.get("code") == "run_changed", (command, how, out)
    assert h.git(target, "for-each-ref", "refs/worktree/lcb-runs").stdout == ""


def test_a_planted_packed_journal_for_a_new_id_is_not_adopted(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    h.start_run(repo, tmp_path)
    real = h.rev(repo, h.JOURNAL)
    h.plant_packed(_common(repo), "refs/worktree/lcb-runs/forged", real)
    assert h.rev(repo, "refs/worktree/lcb-runs/forged") == real

    for args in (["run", "status", "--id", "forged"], ["run", "resume", "--id", "forged", "--worker", "w1"]):
        rc, out = h.lcb(repo, *args)
        _assert_not_adopted(rc, out, args)
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 0 and out["run"]["run_id"] == "default", "the run lcb wrote is still read"


def test_run_drive_does_not_adopt_a_packed_journal(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    with h.FakeOpenCode().running() as host:
        rc, out = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", host.url)))
        assert rc == 0, out
        h.move_to_packed(repo, h.JOURNAL)
        rc, out = h.lcb(repo, "run", "drive", "--wait-seconds", "5")
        _assert_not_adopted(rc, out, "run drive")
        assert host.requests == []
    assert not h.loose_ref(h.git_dir(repo), h.JOURNAL).exists()


# The project base.


def _unborn_project(tmp_path: Path, name: str) -> Path:
    (tmp_path / "home").mkdir(exist_ok=True)
    target = tmp_path / name
    h.git(tmp_path, "init", "-q", "-b", "main", str(target))
    return target.resolve()


def _assert_init_stopped(target: Path, planted: str) -> None:
    rc, out = h.project_cli(target, "init", "--brief", str(h.BRIEF))
    _assert_not_adopted(rc, out, "project init")
    assert h.rev(target, "HEAD") is None, "the branch is not created"
    assert sorted(p.name for p in target.iterdir()) == [".git"], "no project file is written"
    assert not os.path.lexists(h.loose_ref(target / ".git", h.BASE)), "the planted value is not made loose"
    assert h.rev(target, h.BASE) == planted


def test_a_planted_packed_project_base_equal_to_the_baseline_stops_project_init(tmp_path: Path) -> None:
    """The baseline commit is deterministic, so the agent can plant the very value lcb would write; adopting it would
    leave the base ref in packed-refs, where the sandbox can rewrite it later."""
    reference, baseline = h.make_project(tmp_path, "reference")
    target = _unborn_project(tmp_path, "project")
    h.git(target, "fetch", "-q", str(reference), "refs/heads/main")  # the objects only: FETCH_HEAD, no ref
    h.plant_packed(target / ".git", h.BASE, baseline)
    _assert_init_stopped(target, baseline)


def test_a_planted_packed_project_base_with_another_value_stops_project_init(tmp_path: Path) -> None:
    target = _unborn_project(tmp_path, "project")
    tree = h.git(target, "write-tree").stdout.strip()  # the empty tree, from the empty index
    env = {**h.clean_env(tmp_path / "home"), "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b",
           "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@b"}
    planted = subprocess.run(["git", "-C", str(target), "commit-tree", tree, "-m", "planted"], env=env,
                             capture_output=True, text=True, check=True).stdout.strip()
    h.plant_packed(target / ".git", h.BASE, planted)
    _assert_init_stopped(target, planted)


@pytest.mark.parametrize("how", PACKED)
@pytest.mark.parametrize("command", ["init", "build"])
def test_any_packed_entry_for_the_project_base_stops_project_init_and_build(tmp_path: Path, command: str,
                                                                           how: str) -> None:
    target, sha = h.make_project(tmp_path)
    rc, out = h.project_cli(target, "init", "--brief", str(h.BRIEF))
    assert rc == 5 and out["sha"] == sha, "with only the loose base lcb wrote, nothing changes"
    other = h.git(target, "commit-tree", f"{sha}^{{tree}}", "-m", "other").stdout.strip()
    _plant(target, h.BASE, how, other)
    args = ["init", "--brief", str(h.BRIEF)] if command == "init" else ["build", "--server", "http://127.0.0.1:9",
                                                                     "--wait-seconds", "1"]
    rc, out = h.project_cli(target, *args)
    _assert_not_adopted(rc, out, (command, how))
    assert h.git(target, "for-each-ref", "refs/worktree/lcb-runs").stdout == "", "no run is started"
    assert h.rev(target, "HEAD") == sha


def test_project_build_does_not_adopt_a_packed_journal(tmp_path: Path) -> None:
    """`project build`'s existence check is a trusted lookup too."""
    target, sha = h.make_project(tmp_path)
    h.plant_packed(target / ".git", h.JOURNAL, sha)
    rc, out = h.project_cli(target, "build", "--server", "http://127.0.0.1:9", "--wait-seconds", "1")
    _assert_not_adopted(rc, out, "project build")
    assert not h.loose_ref(target / ".git", h.JOURNAL).exists()


# A project initialised before phase 6.


def _legacy(tmp_path: Path, packed: bool) -> tuple[Path, str]:
    """A project as phase 5 left it: its baseline only in `refs/lcb/project-base` (packed after a host `git gc`)."""
    target, sha = h.make_project(tmp_path)
    h.git(target, "update-ref", h.LEGACY_BASE, sha, "")
    h.git(target, "update-ref", "-d", h.BASE)
    if packed:
        h.git(target, "pack-refs", "--all")
        assert not h.loose_ref(target / ".git", h.LEGACY_BASE).exists()
    assert h.rev(target, h.LEGACY_BASE) == sha and h.rev(target, h.BASE) is None
    return target, sha


@pytest.mark.parametrize("packed", [False, True], ids=["loose", "packed"])
@pytest.mark.parametrize("command", ["init", "build"])
def test_a_legacy_project_base_is_refused_with_the_host_commands(tmp_path: Path, packed: bool, command: str) -> None:
    target, sha = _legacy(tmp_path, packed)
    args = ["init", "--brief", str(h.BRIEF)] if command == "init" else ["build", "--server", "http://127.0.0.1:9",
                                                                     "--wait-seconds", "1"]
    rc, out = h.project_cli(target, *args)
    assert rc == 3 and out.get("code") == "legacy_project_base", out
    message = out["error"]
    assert ("git update-ref refs/worktree/lcb-project/base <sha> \"\"" in message
            or f"git update-ref refs/worktree/lcb-project/base {sha} \"\"" in message), message
    assert "git update-ref -d refs/lcb/project-base" in message, message
    assert h.rev(target, h.BASE) is None, "the base ref is not created"
    assert h.rev(target, h.LEGACY_BASE) == sha, "lcb does not move it itself"
    assert h.git(target, "for-each-ref", "refs/worktree/lcb-runs").stdout == ""


def test_a_legacy_project_works_again_after_the_named_host_commands(tmp_path: Path) -> None:
    target, sha = _legacy(tmp_path, packed=False)
    h.git(target, "update-ref", h.BASE, sha, "")
    h.git(target, "update-ref", "-d", h.LEGACY_BASE)
    rc, out = h.project_cli(target, "init", "--brief", str(h.BRIEF))
    assert rc == 5 and out["sha"] == sha, out


# Reftable keeps every ref in the same table files: no deny rule can protect lcb's refs there.


def _refused(rc: int, out: dict, what: object) -> None:
    assert rc == 3 and out.get("code") == "unsupported_ref_storage", (what, out)
    assert out["details"]["ref_storage"] == "reftable", (what, out)


def test_sandbox_profile_refuses_a_reftable_repository_before_creating_anything(tmp_path: Path) -> None:
    h.needs_reftable()
    repo = h.make_reftable_repo(tmp_path)
    rc, out = h.profile(repo)
    _refused(rc, out, "sandbox-profile")
    assert "settings" not in out
    assert not os.path.lexists(repo / ".lcb")
    assert not os.path.lexists(repo / ".git" / "refs" / "worktree")


@pytest.mark.parametrize("args", [["run", "start", "--plan", "PLAN"], ["run", "status"],
                                  ["run", "resume", "--worker", "w1"], ["run", "drive", "--wait-seconds", "1"],
                                  ["project", "check"], ["project", "accept"]])
def test_run_and_project_refuse_a_reftable_repository(tmp_path: Path, args: list[str]) -> None:
    h.needs_reftable()
    repo = h.make_reftable_repo(tmp_path)
    args = [str(h.run_plan_file(tmp_path / "plan.json")) if a == "PLAN" else a for a in args]
    rc, out = h.lcb(repo, *args)
    _refused(rc, out, args)
    assert h.git(repo, "for-each-ref", "refs/worktree", "refs/lcb").stdout == ""


@pytest.mark.parametrize("command", ["init", "build"])
def test_project_init_and_build_refuse_an_existing_reftable_repository(tmp_path: Path, command: str) -> None:
    h.needs_reftable()
    target = h.make_reftable_repo(tmp_path, name="project", commit=False)
    args = ["init", "--brief", str(h.BRIEF)] if command == "init" else ["build", "--server", "http://127.0.0.1:9",
                                                                     "--wait-seconds", "1"]
    rc, out = h.project_cli(target, *args)
    _refused(rc, out, command)
    assert sorted(p.name for p in target.iterdir()) == [".git"], "no project file is written"
    assert h.git(target, "for-each-ref").stdout == ""


def test_project_init_creates_a_files_repository_whatever_the_global_default(tmp_path: Path) -> None:
    h.needs_reftable()
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[init]\n\tdefaultRefFormat = reftable\n", encoding="utf-8")
    probe = tmp_path / "probe"
    subprocess.run(["git", "init", "-q", str(probe)], env=h.clean_env(home), check=True, capture_output=True)
    assert h.git(probe, "config", "--local", "extensions.refStorage").stdout.strip() == "reftable", "precondition"

    target, sha = h.make_project(tmp_path, "project")
    assert h.git(target, "config", "--local", "--get", "extensions.refStorage", check=False).returncode == 1
    assert h.loose_ref(target / ".git", h.BASE).read_text(encoding="utf-8").strip() == sha
    assert json.loads(h.git(target, "show", f"{sha}:project/contract.json").stdout)["profile"] == "records-cli-v1"

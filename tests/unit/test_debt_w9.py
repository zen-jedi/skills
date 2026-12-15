"""debt-w9 (FOLLOWUPS 318): honest messages for out-of-tree directory symlinks and unreadable directories.

`sourceless_bytecode` also reports a directory symlink that resolves outside the repository, and
`unstorable_path` also reports a directory the walk cannot read (mode 000); both used to carry the `.pyc`
deletion advice / the "not a regular file, a symlink or a directory" text, which is false for those paths.
Reason codes, exit codes, which paths are refused and the walks themselves stay as they are (pinned by
tests/unit/test_debt_w3.py); only what each report says is pinned here. CI's violation list never holds a
plain FIFO (git never lists one, and CI's only unstorable findings are unreadable directories), so the FIFO
text is pinned through `verify` and through the shared `unstorable_error` CI renders for its own refusals."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib import git_ops

Runner = Callable[..., subprocess.CompletedProcess[str]]

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["true"]],
    "ci_commands": [["true"]],
    "protected_paths": [],
    "locked_tests": [],
    "approvers": [],
}

LINK_TEXT = "is a directory symlink that resolves outside the repository"
PYC_PREFIX = "'pkg/__init__.pyc' is bytecode outside __pycache__"
FIFO_TEXT = "'src/pipe' is not a regular file, a symlink or a directory"
DIR_TEXT = "'hidden' is a directory lcb cannot read"
TARGET_LINK_TEXT = "is a symlink whose target directory lcb cannot read"
UNINSPECTABLE_TEXT = "is a path lcb cannot inspect (permission denied on its parent)"
READABLE_HINT = "make it readable or remove it, then run the lcb command again"


def _repo(tmp_path: Path, files: dict[str, str] | None = None) -> Path:
    return init_git_repo(
        tmp_path / "repo",
        files={
            "src/app.py": "x = 1\n",
            "tests/test_app.py": "def test_f():\n    assert True\n",
            ".lcb-policy.json": json.dumps(POLICY) + "\n",
            **(files or {}),
        },
    )


def _plant_pyc(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0")


def _outside_link(repo: Path, tmp_path: Path) -> str:
    """A directory symlink that resolves outside the repository: the walk reports the link itself."""
    outside = tmp_path / "outside"
    _plant_pyc(outside / "pkg" / "__init__.pyc")
    (repo / "link").symlink_to(outside, target_is_directory=True)
    return "link"


def _verify(run_lcb: Runner, repo: Path) -> dict:
    res = run_lcb("--repo", str(repo), "verify", "--", "true")
    assert res.returncode == 3, res.stderr
    return json.loads(res.stdout)


def _ci(run_lcb: Runner, repo: Path) -> list[dict]:
    """CI over the working tree as it is (no commit: both walks read the work tree, not the diff)."""
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    res = run_lcb("--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base, "--run-verify")
    assert res.returncode == 3, res.stderr
    return json.loads(res.stdout)["violations"]


def _lcb_verify_cmd(repo: Path) -> str:
    """What `name_lcb_commands` turns the backticked `verify` into: `python3 <lcb.py> --repo <root> verify`."""
    return f"python3 {Path(__file__).resolve().parents[2] / 'scripts' / 'lcb.py'} --repo {repo} verify"


# --- (a) an out-of-tree directory symlink gets the link message and no `.pyc` advice -------------------


def test_verify_reports_an_out_of_tree_link_as_a_link(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    rel = _outside_link(repo, tmp_path)
    out = _verify(run_lcb, repo)
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == [rel], out
    assert f"'{rel}' {LINK_TEXT}" in out["error"], out
    assert "does not walk foreign trees" in out["error"], out
    assert "remove the link or point it inside the repository" in out["error"], out
    assert ".pyc" not in out["error"], out  # the refusal must not tell the user to delete the link as a .pyc


def test_ci_reports_an_out_of_tree_link_as_a_link(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    rel = _outside_link(repo, tmp_path)
    found = [v for v in _ci(run_lcb, repo) if v["code"] == "sourceless_bytecode"]
    assert [v["path"] for v in found] == [rel], found
    assert LINK_TEXT in found[0]["message"] and "does not walk foreign trees" in found[0]["message"], found
    assert "remove the link or point it inside the repository" in found[0]["message"], found
    assert ".pyc" not in found[0]["message"], found


# --- (b) a real `pkg/__init__.pyc` keeps today's text --------------------------------------------------


def test_a_real_pyc_keeps_today_text_in_verify_and_ci(tmp_path: Path, run_lcb: Runner) -> None:
    """A `.pyc`-only refusal is byte-identical to origin/main's (a compatibility pin: the same test passes
    there; `name_lcb_commands` rewrites the backticked `verify` into the full lcb command)."""
    repo = _repo(tmp_path)
    _plant_pyc(repo / "pkg" / "__init__.pyc")
    out = _verify(run_lcb, repo)
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == ["pkg/__init__.pyc"], out
    expected = (
        "Bytecode without its source would run instead of the code in the tree: pkg/__init__.pyc. "
        "Next: delete these .pyc files (`git rm` if tracked), then run "
        f"`{_lcb_verify_cmd(repo)}` again."
    )
    assert out["error"] == expected, out
    found = [v for v in _ci(run_lcb, repo) if v["code"] == "sourceless_bytecode"]
    assert [v["path"] for v in found] == ["pkg/__init__.pyc"], found
    assert found[0]["message"] == (f"{PYC_PREFIX}; Python runs it instead of any source. "
                                   "Next: delete it with `git rm`."), found


# --- (c) both together are reported each with its own text --------------------------------------------


def test_verify_names_the_two_groups_separately(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    rel = _outside_link(repo, tmp_path)
    _plant_pyc(repo / "pkg" / "__init__.pyc")
    out = _verify(run_lcb, repo)
    assert out["code"] == "sourceless_bytecode", out
    assert out["details"]["paths"] == [rel, "pkg/__init__.pyc"], out
    error = out["error"]
    assert f"'{rel}' {LINK_TEXT}" in error and PYC_PREFIX in error, out
    assert "delete these .pyc files (`git rm` if tracked)" in error, out
    assert "remove the link or point it inside the repository" in error, out


def test_ci_reports_both_kinds_each_with_its_own_text(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    rel = _outside_link(repo, tmp_path)
    _plant_pyc(repo / "pkg" / "__init__.pyc")
    found = {v["path"]: v["message"] for v in _ci(run_lcb, repo) if v["code"] == "sourceless_bytecode"}
    assert set(found) == {rel, "pkg/__init__.pyc"}, found
    assert LINK_TEXT in found[rel] and ".pyc" not in found[rel], found
    assert found["pkg/__init__.pyc"].startswith(PYC_PREFIX), found
    assert "delete it with `git rm`" in found["pkg/__init__.pyc"], found


# --- (d) an unreadable directory gets the directory message (skipped as root) --------------------------


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 directory")
def test_verify_reports_an_unreadable_directory_as_a_directory(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    os.chmod(hidden, 0)
    try:
        out = _verify(run_lcb, repo)
        assert out["code"] == "unstorable_path" and out["details"]["paths"] == ["hidden"], out
        violation = next(v for v in out["details"]["violations"] if v["path"] == "hidden")
        assert DIR_TEXT in violation["message"], violation
        assert "git cannot list what is inside it" in violation["message"], violation
        assert "make it readable or remove it" in violation["next"], violation
        assert "not a regular file" not in violation["message"], violation
        assert "remove these files" not in violation["next"], violation
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 directory")
def test_ci_reports_an_unreadable_directory_as_a_directory(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    os.chmod(hidden, 0)
    try:
        found = [v for v in _ci(run_lcb, repo) if v["code"] == "unstorable_path" and v.get("path") == "hidden"]
        assert found, "the unreadable directory must still be refused"
        assert DIR_TEXT in found[0]["message"], found
        assert "make it readable or remove it" in found[0]["next"], found
        assert "not a regular file" not in found[0]["message"], found
    finally:
        os.chmod(hidden, 0o755)


# --- (e) a FIFO keeps today's text ---------------------------------------------------------------------


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 directory")
def test_a_fifo_keeps_today_text_next_to_an_unreadable_directory(tmp_path: Path, run_lcb: Runner) -> None:
    """The FIFO keeps the special-file text while the directory beside it gets its own; CI never lists a
    plain FIFO (git never lists one), so its only unstorable entry is the directory, with the same text."""
    repo = _repo(tmp_path)
    os.mkfifo(repo / "src" / "pipe")
    hidden = repo / "hidden"
    hidden.mkdir()
    os.chmod(hidden, 0)
    try:
        out = _verify(run_lcb, repo)
        # The unreadable directory fails first (the sourceless walk raises before the unstorable walk
        # lists the FIFO), so this refusal names the directory; the FIFO's own text is pinned by the
        # unstorable_error call below, which is what a readable tree raises for it.
        assert out["code"] == "unstorable_path" and out["details"]["paths"] == ["hidden"], out
        assert DIR_TEXT in out["details"]["violations"][0]["message"], out
        found = [v for v in _ci(run_lcb, repo) if v["code"] == "unstorable_path"]
        assert [v.get("path") for v in found] == ["hidden"], found  # a plain FIFO never enters CI's list
        assert DIR_TEXT in found[0]["message"], found
        err = git_ops.unstorable_error(["src/pipe"], repo)  # what `verify` raises for a FIFO alone
        assert err.details["paths"] == ["src/pipe"], err.details
        fifo = err.details["violations"][0]
        assert fifo["message"] == f"{FIFO_TEXT}; git cannot store it", fifo
        assert "remove these files" in fifo["next"], fifo
    finally:
        os.chmod(hidden, 0o755)


def test_unstorable_error_keeps_the_fifo_text_for_paths_git_lists(tmp_path: Path) -> None:
    """`compute_tree_hash` (and CI through the same raise) refuses git-listed unstorable paths without a
    root; a FIFO there keeps today's per-path text exactly, while the same call with a root tells an
    unreadable directory apart from it."""
    err = git_ops.unstorable_error(["src/pipe"])  # what the tree-hash refusal raises
    assert err.code == "unstorable_path" and err.details["paths"] == ["src/pipe"], err
    violation = err.details["violations"][0]
    assert violation["message"] == f"{FIFO_TEXT}; git cannot store it", violation
    assert "remove these files" in violation["next"], violation
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    os.chmod(hidden, 0)
    try:
        err = git_ops.unstorable_error(["hidden", "src/pipe"], repo)  # what `verify` raises for both
        by_path = {v["path"]: v for v in err.details["violations"]}
        assert by_path["src/pipe"]["message"] == f"{FIFO_TEXT}; git cannot store it", by_path
        assert "remove these files" in by_path["src/pipe"]["next"], by_path
        assert DIR_TEXT in by_path["hidden"]["message"], by_path
        assert "make it readable or remove it" in by_path["hidden"]["next"], by_path
    finally:
        os.chmod(hidden, 0o755)


# --- review round 1: raw names are classified, then rendered -------------------------------------------


def test_an_out_of_tree_link_with_a_non_utf8_name_gets_the_link_text(tmp_path: Path) -> None:
    """Classification runs on the raw relative path: a display name (`\xff`) would fail `lstat` and fall
    back to the `.pyc` text."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    _plant_pyc(outside / "pkg" / "__init__.pyc")
    raw = "ba\udcff"  # the bytes b"ba\xff": not UTF-8, surrogate-escaped as git and os.walk hand it over
    try:
        os.symlink(os.fsencode(outside), os.fsencode(repo) + b"/" + os.fsencode(raw),
                   target_is_directory=True)
    except OSError:
        pytest.skip("cannot create a symlink whose name is not UTF-8 here")
    err = git_ops.sourceless_error(repo, [raw])
    assert err.code == "sourceless_bytecode" and err.details["paths"] == ["ba\\xff"], err.details
    assert LINK_TEXT in str(err), str(err)
    assert "bytecode outside __pycache__" not in str(err), str(err)
    assert "remove the link or point it inside the repository" in str(err), str(err)
    violations = git_ops.sourceless_violations(repo, [raw])
    assert [v["path"] for v in violations] == ["ba\\xff"], violations
    assert LINK_TEXT in violations[0]["message"] and "remove the link" in violations[0]["message"], violations


def test_many_real_pycs_keep_today_text_in_verify_and_ci(tmp_path: Path, run_lcb: Runner) -> None:
    """Seven `.pyc` files: verify names the first five and adds nothing (origin/main's text exactly; a
    compatibility pin that passes there), and CI keeps one violation per file in display order."""
    repo = _repo(tmp_path)
    names = [f"pkg{i}/__init__.pyc" for i in range(7)]
    for name in names:
        _plant_pyc(repo / name)
    out = _verify(run_lcb, repo)
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == names, out
    assert out["error"] == (
        f"Bytecode without its source would run instead of the code in the tree: {', '.join(names[:5])}. "
        f"Next: delete these .pyc files (`git rm` if tracked), then run `{_lcb_verify_cmd(repo)}` again."
    ), out
    found = [v for v in _ci(run_lcb, repo) if v["code"] == "sourceless_bytecode"]
    assert [v["path"] for v in found] == names, found


def test_a_non_utf8_out_of_tree_link_gets_the_link_text_in_verify_and_ci(tmp_path: Path, run_lcb: Runner) -> None:
    """The real walks hand raw names to the reports: a non-UTF-8 link name must not fall back to the `.pyc`
    text (and its deletion advice) in verify or in CI."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    _plant_pyc(outside / "pkg" / "__init__.pyc")
    try:
        os.symlink(os.fsencode(outside), os.fsencode(repo) + b"/ba\xff", target_is_directory=True)
    except OSError:
        pytest.skip("cannot create a symlink whose name is not UTF-8 here")
    out = _verify(run_lcb, repo)
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == ["ba\\xff"], out
    assert f"'ba\\xff' {LINK_TEXT}" in out["error"] and ".pyc" not in out["error"], out
    found = [v for v in _ci(run_lcb, repo) if v["code"] == "sourceless_bytecode"]
    assert [v["path"] for v in found] == ["ba\\xff"], found
    assert LINK_TEXT in found[0]["message"] and ".pyc" not in found[0]["message"], found


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 directory")
def test_an_unreadable_directory_with_a_non_utf8_name_gets_the_directory_text(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    raw = "hi\udcff"  # the bytes b"hi\xff"
    hidden = repo / raw
    try:
        hidden.mkdir()
    except OSError:
        pytest.skip("cannot create a directory whose name is not UTF-8 here")
    os.chmod(hidden, 0)
    try:
        err = git_ops.unstorable_error([raw], repo)
        violation = err.details["violations"][0]
        assert violation["path"] == "hi\\xff", violation
        assert "is a directory lcb cannot read" in violation["message"], violation
        assert READABLE_HINT == violation["next"], violation
        assert "not a regular file" not in violation["message"], violation
    finally:
        os.chmod(hidden, 0o755)


# --- review round 1: a link to an unreadable target, and an uninspectable path -------------------------


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 directory")
def test_a_link_to_an_unreadable_directory_gets_the_target_link_text(tmp_path: Path) -> None:
    """The sourceless walk (followlinks) reports the link itself when it cannot descend it, so the refusal
    must say what it is instead of the FIFO text."""
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    os.chmod(hidden, 0)
    (repo / "link").symlink_to(hidden, target_is_directory=True)
    try:
        err = git_ops.unstorable_error(["hidden", "link"], repo)  # what the walk's raise builds
        by_path = {v["path"]: v for v in err.details["violations"]}
        assert "is a directory lcb cannot read" in by_path["hidden"]["message"], by_path
        assert TARGET_LINK_TEXT in by_path["link"]["message"], by_path
        assert READABLE_HINT == by_path["link"]["next"], by_path
        assert "not a regular file" not in by_path["link"]["message"], by_path
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads anything it can list")
def test_a_child_of_a_readable_but_not_searchable_parent_gets_its_own_text(tmp_path: Path) -> None:
    """A path whose parent is readable but not searchable (mode r--) fails `lstat` with EACCES: the walk
    reports it, and the refusal must say lcb cannot inspect it instead of the FIFO text."""
    repo = _repo(tmp_path)
    parent = repo / "parent"
    (parent / "sub").mkdir(parents=True)
    os.chmod(parent, 0o400)
    try:
        err = git_ops.unstorable_error(["parent/sub"], repo)  # what the walk's raise builds
        violation = err.details["violations"][0]
        assert UNINSPECTABLE_TEXT in violation["message"], violation
        assert READABLE_HINT == violation["next"], violation
        assert "not a regular file" not in violation["message"], violation
    finally:
        os.chmod(parent, 0o755)

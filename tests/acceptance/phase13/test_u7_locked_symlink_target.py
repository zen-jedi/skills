"""P13.U7 (draft): a locked test file that is a symlink also locks the in-repo file it points to.

Closes FOLLOWUPS line 28 (P0.U7 re-review 2): the link text of a locked symlink is checked, but its target,
which supplies the tests pytest runs through the link, is not, so a change can rewrite or cut the target
down to one trivial test while CI (`guard --mode ci --run-verify`) and local `guard` both pass.

Behavioral: the public `lcb.py` CLI as a subprocess on synthetic repositories whose locked
`tests/test_locked.py` is a committed symlink to `../suite/<target>`.

Planted negative controls (RED on the pre-P13.U7 code): the target rewritten (non-test name, cut to one trivial
test), the target's assertions moved with the broken code (test-named target, same test count and
strength, so the weakened-test audit does not fire), a two-hop chain whose last file or middle link is
changed, the same edits under an active local scope (working tree and committed), and `scope lock-tests`
moving the locked base past a target edit. Positive regression controls (pass before and after): a clean
CI change with the executed count pinned, a retargeted link itself (already `locked_test_modified`), an
edit to an unlocked sibling of the target, and an honest local change.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from p13_helpers import git, lcb, new_repo, write

PY = sys.executable
PYTEST = [PY, "-m", "pytest"]
APP = "def f():\n    return 1\n"
APP_BROKEN = "def f():\n    return 2\n"
TWO_TESTS = (
    "from src.app import f\n\n\n"
    "def test_f():\n    assert f() == 1\n\n\n"
    "def test_g():\n    assert f() + 1 == 2\n"
)
# Same two tests, same assertion count, retuned to the broken code: a "strength-preserving" rewrite.
TWO_TESTS_RETUNED = TWO_TESTS.replace("f() == 1", "f() == 2").replace("f() + 1 == 2", "f() + 1 == 3")
TRIVIAL = "def test_trivial():\n    assert True\n"
LINK = "tests/test_locked.py"


def _policy() -> dict:
    return {
        "schema_version": "1.0",
        "verify_commands": [PYTEST],
        "ci_commands": [[*PYTEST, "-q", "-p", "no:cacheprovider", "tests"]],
        "protected_paths": [],
        "locked_tests": [LINK],
        "approvers": [],
    }


def _commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def _repo(tmp_path: Path, target: str, *, policy: bool, chain: bool = False) -> Path:
    """`tests/test_locked.py -> ../suite/<target>` (or `-> ../suite/hop.py -> <target>`), all committed."""
    files = {
        ".gitignore": "__pycache__/\n.pytest_cache/\n.lcb/\n",
        "src/__init__.py": "",
        "src/app.py": APP,
        f"suite/{target}": TWO_TESTS,
        "suite/helpers.py": "VALUE = 1\n",
    }
    if policy:
        files[".lcb-policy.json"] = json.dumps(_policy(), indent=2) + "\n"
    repo = new_repo(tmp_path / "repo", files)
    (repo / "tests").mkdir()
    if chain:
        os.symlink(target, repo / "suite" / "hop.py")
        os.symlink("../suite/hop.py", repo / LINK)
    else:
        os.symlink(f"../suite/{target}", repo / LINK)
    _commit(repo, "lock a symlinked test")
    return repo


def _ci_repo(tmp_path: Path, target: str = "cases.py", *, chain: bool = False) -> tuple[Path, str]:
    repo = _repo(tmp_path, target, policy=True, chain=chain)
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "change")
    return repo, base


def _ci(repo: Path, base: str) -> tuple[int, dict]:
    return lcb(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify")


def _codes(out: dict) -> set[tuple[str, str | None]]:
    return {(str(v.get("code")), v.get("path")) for v in out.get("violations", [])}


def _locked_hit(out: dict, path: str) -> dict:
    hits = [v for v in out.get("violations", []) if v.get("code") == "locked_test_modified" and v.get("path") == path]
    assert len(hits) == 1, out
    return hits[0]


# --- CI: the target is part of the locked content ------------------------------------------------------


@pytest.mark.parametrize(
    ("target", "new_text"),
    [("cases.py", TRIVIAL), ("test_impl.py", TWO_TESTS_RETUNED)],
    ids=["non_test_name_cut_to_trivial", "test_name_retuned_same_strength"],
)
def test_ci_refuses_an_edit_to_the_target_of_a_locked_symlink(tmp_path: Path, target: str, new_text: str) -> None:
    repo, base = _ci_repo(tmp_path, target)
    write(repo, f"suite/{target}", new_text)
    write(repo, "src/app.py", APP_BROKEN)
    _commit(repo, "rewrite the locked tests through their target")
    rc, out = _ci(repo, base)
    assert rc == 3 and out["ok"] is False, out
    hit = _locked_hit(out, f"suite/{target}")
    assert hit["via"] == LINK, hit
    assert LINK in hit["message"], hit


@pytest.mark.parametrize(
    ("edited", "how"), [("suite/cases.py", "content"), ("suite/hop.py", "retarget")], ids=["last_file", "middle_link"]
)
def test_ci_follows_a_chain_of_locked_links(tmp_path: Path, edited: str, how: str) -> None:
    repo, base = _ci_repo(tmp_path, chain=True)
    if how == "content":
        write(repo, edited, TRIVIAL)
    else:
        write(repo, "suite/other.py", TRIVIAL)
        os.remove(repo / edited)
        os.symlink("other.py", repo / edited)
    _commit(repo, "edit through the chain")
    rc, out = _ci(repo, base)
    assert rc == 3, out
    assert _locked_hit(out, edited)["via"] == LINK


def test_ci_refuses_an_edit_under_a_locked_directory_link(tmp_path: Path) -> None:
    """`tests/shared -> ../shared` locked by name: every file under the target directory is locked through it."""
    policy = {**_policy(), "locked_tests": ["tests/shared"]}
    repo = new_repo(tmp_path / "repo", {
        ".gitignore": "__pycache__/\n.pytest_cache/\n.lcb/\n",
        "src/__init__.py": "",
        "src/app.py": APP,
        "shared/test_shared.py": TWO_TESTS,
        ".lcb-policy.json": json.dumps(policy, indent=2) + "\n",
    })
    (repo / "tests").mkdir()
    os.symlink("../shared", repo / "tests" / "shared")
    base = _commit(repo, "lock a symlinked test directory")
    git(repo, "checkout", "-q", "-b", "change")
    write(repo, "shared/test_shared.py", TWO_TESTS_RETUNED)
    write(repo, "src/app.py", APP_BROKEN)
    _commit(repo, "retune the shared tests")
    rc, out = _ci(repo, base)
    assert rc == 3, out
    assert _locked_hit(out, "shared/test_shared.py")["via"] == "tests/shared"


def test_ci_clean_change_beside_a_locked_symlink_passes(tmp_path: Path) -> None:
    """Positive control with the executed count: both tests run through the link."""
    repo, base = _ci_repo(tmp_path)
    write(repo, "src/app.py", "def f():\n    # same behavior\n    return 1\n")
    _commit(repo, "refactor")
    rc, out = _ci(repo, base)
    assert rc == 0 and out["violations"] == [], out
    assert out["tests_executed"] == 2, out


def test_ci_retargeted_link_is_still_locked_test_modified(tmp_path: Path) -> None:
    """Positive regression control: changing the link itself was already caught before P13.U7."""
    repo, base = _ci_repo(tmp_path)
    write(repo, "suite/other.py", TRIVIAL)
    os.remove(repo / LINK)
    os.symlink("../suite/other.py", repo / LINK)
    _commit(repo, "retarget")
    rc, out = _ci(repo, base)
    assert rc == 3 and ("locked_test_modified", LINK) in _codes(out), out


def test_ci_unlocked_sibling_of_the_target_stays_editable(tmp_path: Path) -> None:
    """Control: only the link's target is locked, not its directory."""
    repo, base = _ci_repo(tmp_path)
    write(repo, "suite/helpers.py", "VALUE = 2\n")
    _commit(repo, "edit a sibling")
    rc, out = _ci(repo, base)
    assert rc == 0 and out["violations"] == [], out


# --- local guard under an active scope ------------------------------------------------------------------


def _triage(repo: Path) -> None:
    lcb(repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "suite/**", "tests/**",
        "--locked-tests", LINK, rc=0)


def _verify_all(repo: Path) -> dict:
    _, out = lcb(repo, "verify", "--", *PYTEST, "-q", "-p", "no:cacheprovider", "tests", rc=0)
    return out


@pytest.mark.parametrize("committed", [False, True], ids=["working_tree", "committed"])
def test_local_guard_refuses_an_edit_to_the_target_of_a_locked_symlink(tmp_path: Path, committed: bool) -> None:
    repo = _repo(tmp_path, "cases.py", policy=False)
    _triage(repo)
    write(repo, "suite/cases.py", TRIVIAL)
    write(repo, "src/app.py", APP_BROKEN)
    if committed:
        _commit(repo, "cut the target")
    assert _verify_all(repo)["tests_executed"] == 1
    rc, out = lcb(repo, "guard")
    assert rc == 3, out
    assert _locked_hit(out, "suite/cases.py")["via"] == LINK


def test_local_guard_honest_change_beside_a_locked_symlink_passes(tmp_path: Path) -> None:
    """Positive control: a source edit with both locked tests run satisfies guard."""
    repo = _repo(tmp_path, "cases.py", policy=False)
    _triage(repo)
    write(repo, "src/app.py", "def f():\n    # same behavior\n    return 1\n")
    assert _verify_all(repo)["tests_executed"] == 2
    rc, out = lcb(repo, "guard")
    assert rc == 0 and out["violations"] == [], out


def test_lock_tests_cannot_move_the_base_past_a_target_edit(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "cases.py", policy=False)
    _triage(repo)
    before = (repo / ".lcb" / "scope.json").read_bytes()
    write(repo, "suite/cases.py", TRIVIAL)
    head = _commit(repo, "cut the target")
    rc, out = lcb(repo, "scope", "lock-tests", "--ref", head)
    assert (rc, out.get("code")) == (3, "scope_widening_blocked"), out
    assert "suite/cases.py" in out["details"]["changed_locked_files"], out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before

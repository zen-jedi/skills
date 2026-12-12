"""P0.U9: re-triage and lock-tests cannot loosen the other fields of an active scope."""

from __future__ import annotations

from pathlib import Path

import p0_helpers as h
import pytest

SCOPE = Path(".lcb") / "scope.json"
OTHER_CMD = f"{h.PYTEST_CMD}/test_app.py"


def _scoped(tmp_path: Path, *extra: str) -> Path:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(
        repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD,
        "--allowed-paths", "src/**", "tests/**", *extra,
    )
    assert rc == 0, out
    return repo


def _retriage(repo: Path, *extra: str) -> tuple[int, dict]:
    return h.lcb(repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", *extra)


def test_omitted_fields_are_carried_over(tmp_path: Path) -> None:
    repo = _scoped(tmp_path, "--max-nontest-files", "3")
    rc, out = h.lcb(repo, "scope", "lock-tests", "--paths", "tests/test_app.py")
    assert rc == 0, out
    rc, out = _retriage(repo)
    assert rc == 0, out
    scope = h.read_scope(repo)
    assert "tests/test_app.py" in scope["locked_test_paths"], scope
    assert scope["max_nontest_files"] == 3, scope
    assert scope["verification_cmd"] == h.PYTEST_CMD, scope


def test_retriage_cannot_drop_locked_tests(tmp_path: Path) -> None:
    repo = _scoped(tmp_path)
    rc, out = h.lcb(repo, "scope", "lock-tests", "--paths", "tests/test_app.py")
    assert rc == 0, out
    before = (repo / SCOPE).read_bytes()
    rc, out = _retriage(repo, "--locked-tests", "tests/other_test.py")
    assert rc == 3, out
    assert out.get("code") == "scope_widening_blocked", out
    assert (repo / SCOPE).read_bytes() == before


def test_retriage_cannot_raise_file_cap(tmp_path: Path) -> None:
    repo = _scoped(tmp_path, "--max-nontest-files", "3")
    before = (repo / SCOPE).read_bytes()
    rc, out = _retriage(repo, "--max-nontest-files", "10")
    assert rc == 3, out
    assert out.get("code") == "scope_widening_blocked", out
    assert (repo / SCOPE).read_bytes() == before
    rc, out = _retriage(repo, "--max-nontest-files", "2")
    assert rc == 0, out
    assert h.read_scope(repo)["max_nontest_files"] == 2


def test_retriage_cannot_swap_verification_cmd(tmp_path: Path) -> None:
    repo = _scoped(tmp_path)
    before = (repo / SCOPE).read_bytes()
    rc, out = _retriage(repo, "--verification-cmd", OTHER_CMD)
    assert rc == 3, out
    assert out.get("code") == "scope_widening_blocked", out
    assert (repo / SCOPE).read_bytes() == before
    rc, out = _retriage(repo, "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out


def test_lock_tests_cannot_move_base_past_an_edit_of_a_locked_file(tmp_path: Path) -> None:
    repo = _scoped(tmp_path)
    rc, out = h.lcb(repo, "scope", "lock-tests", "--paths", "tests/test_app.py")
    assert rc == 0, out
    base = h.read_scope(repo)["locked_tests_base_ref"]

    h.write(repo, "README.md", "# unrelated\n")
    h.commit_all(repo, "unrelated change")
    rc, out = h.lcb(repo, "scope", "lock-tests", "--paths", "tests/test_app.py", "--ref", "HEAD")
    assert rc == 0, out
    moved = h.read_scope(repo)["locked_tests_base_ref"]
    assert moved != base, "moving past commits that leave locked files untouched is allowed"

    h.write(repo, "tests/test_app.py", "def test_f():\n    assert True\n")
    h.commit_all(repo, "weaken locked test")
    before = (repo / SCOPE).read_bytes()
    rc, out = h.lcb(repo, "scope", "lock-tests", "--paths", "tests/test_app.py", "--ref", "HEAD")
    assert rc == 3, out
    assert out.get("code") == "scope_widening_blocked", out
    assert (repo / SCOPE).read_bytes() == before


# --- F9: verification_cmd is fixed for an active scope's lifetime, null mode included ----------------------


@pytest.mark.parametrize("policy", [True, False], ids=["policy", "no_policy"])
def test_retriage_cannot_set_a_command_where_there_was_none(tmp_path: Path, policy: bool) -> None:
    """F9: the scope is created by a real initial triage with no verification_cmd (null mode); a writing
    re-triage supplying a newly otherwise-valid benign runner is refused with exit 3
    scope_widening_blocked and leaves the scope file and its git-dir record byte-identical. After a clean
    normal release, a new triage with that runner passes. The policy case uses the policy-allowed
    PYTEST_CMD (recorded, since a policy is committed); the policy-free case uses the same command."""
    repo = h.make_repo(tmp_path, with_policy=h.policy() if policy else None)
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**")
    assert rc == 0, out
    assert h.read_scope(repo)["verification_cmd"] is None, out
    before = (repo / SCOPE).read_bytes()
    record = repo / ".git" / "lcb" / "scope.json"
    record_before = record.read_bytes() if policy else None
    rc, out = h.lcb(
        repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--verification-cmd", h.PYTEST_CMD,
    )
    assert (rc, out.get("code")) == (3, "scope_widening_blocked"), (policy, out)
    assert (repo / SCOPE).read_bytes() == before, "a refused re-triage must not rewrite the scope"
    if policy:
        assert record_before == before, "the record must mirror the scope"
        assert record.read_bytes() == record_before, "record rewritten"
    else:
        assert not record.is_file(), "no mirror may exist without a policy"
    rc, out = h.lcb(repo, "scope", "release")
    assert rc == 0, out
    rc, out = h.lcb(
        repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--verification-cmd", h.PYTEST_CMD,
    )
    assert rc == 0, out
    assert h.read_scope(repo)["verification_cmd"] == h.PYTEST_CMD, out

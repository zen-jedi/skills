"""Unit tests for P11.U1 `scope_rules`: scope validation, allowed paths and the audit base."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib.git_ops import EXIT_CLI_ERROR, LcbError
from lib.scope_rules import (
    allowed_by_scope,
    resolve_audit_base,
    validate_scope,
)

FILES = {
    "src/app.py": "x = 1\n",
    "tests/test_app.py": "def test_x():\n    pass\n",
    "tests/test_other.py": "def test_y():\n    pass\n",
}


def _scope(**fields: Any) -> dict[str, Any]:
    scope = {
        "lane": "direct",
        "allowed_paths": ["src/**"],
        "locked_test_paths": [],
        "base_ref": "HEAD",
        "verification_cmd": None,
    }
    scope.update(fields)
    return scope


@pytest.mark.parametrize(
    ("field", "value"),
    [("lane", "stop-for-human"), ("lane", "Direct"), ("lane", None)],
)
def test_validate_scope_enforces_the_schema_enum(field: str, value: Any) -> None:
    with pytest.raises(LcbError) as caught:
        validate_scope(_scope(**{field: value}))
    assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_scope")
    assert caught.value.details == {"field": field, "value": value}


def test_validate_scope_accepts_every_schema_lane_and_ignores_the_old_cap_field() -> None:
    for lane in ("direct", "plan", "wave", "stop_for_human"):
        assert validate_scope(_scope(lane=lane))["lane"] == lane
    for old in (0, 10, -1, "3", None):  # scope files written before the file cap was removed
        assert validate_scope(_scope(max_nontest_files=old))["lane"] == "direct"
    with pytest.raises(LcbError) as caught:
        validate_scope({"lane": "direct"})
    assert caught.value.code == "invalid_scope"
    assert "allowed_paths" in caught.value.details["missing"]


def test_validate_scope_refuses_a_glob_the_matcher_cannot_compile() -> None:
    """P11.U2 line (FOLLOWUPS:249): a reversed bracket range in allowed_paths or locked_test_paths is exit 2
    `invalid_scope` at load, not a runtime `re.error` that denies every guard call; valid bracket globs pass."""
    for field in ("allowed_paths", "locked_test_paths"):
        with pytest.raises(LcbError) as caught:
            validate_scope(_scope(**{field: ["src/[z-a].ts"]}))
        assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_scope")
        assert caught.value.details == {"field": field, "pattern": "src/[z-a].ts"}, caught.value.details
    ok = _scope(allowed_paths=["app/[id]/**", "src/[...slug].ts"], locked_test_paths=["tests/[a-z]*.py"])
    assert validate_scope(ok)["lane"] == "direct"


def test_guard_refuses_a_scope_whose_globs_cannot_compile(tmp_path: Path, run_lcb) -> None:
    """A scope holding a reversed bracket range never reaches matching: guard refuses it at load."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    scope = _scope(allowed_paths=["src/[z-a].ts"])
    (repo / ".lcb").mkdir()
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope), encoding="utf-8")
    res = run_lcb("--repo", str(repo), "guard")
    assert res.returncode == EXIT_CLI_ERROR, res.stdout + res.stderr
    out = json.loads(res.stdout)
    assert out["code"] == "invalid_scope" and "src/[z-a].ts" in out["error"], out


def test_guard_fails_closed_on_an_unresolvable_locked_base(tmp_path: Path, run_lcb) -> None:
    """The guard's own diff against the locked base refuses a scope whose locked_tests_base_ref no longer
    resolves (exit 2 invalid_base_ref), so a lost lock never passes as unmodified."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    gone = "0" * 40
    scope = _scope(base_ref="HEAD", locked_tests_base_ref=gone, locked_test_paths=["tests/**"])
    (repo / ".lcb").mkdir()
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope), encoding="utf-8")
    res = run_lcb("--repo", str(repo), "guard")
    assert res.returncode == EXIT_CLI_ERROR, res.stdout + res.stderr
    out = json.loads(res.stdout)
    assert out["code"] == "invalid_base_ref" and gone in out["error"], out


# --- resolve_audit_base (TD24): the immutable baseline every guard mode shares -------------------------


def _commit(repo: Path, message: str, files: dict[str, str]) -> str:
    from conftest import git_run

    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", message)
    return git_run(repo, "rev-parse", "HEAD").stdout.strip()


def _repo_with_history(tmp_path: Path) -> tuple[Path, str, str]:
    """A repo whose scope-stored `base_ref` is the literal `HEAD` written before the first commit, plus a
    later commit: the legacy scope's baseline must pin to the unique root, not follow HEAD."""
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    gd = repo / ".git" / "lcb"
    gd.mkdir(parents=True)
    (gd / "scope.json").write_text(json.dumps(_scope()), encoding="utf-8")
    root = _commit(repo, "initial", {"src/app.py": "x = 1\n", "tests/test_a.py": "def test_a():\n    assert 1\n"})
    later = _commit(repo, "later", {"src/other.py": "y = 2\n"})
    return repo, root, later


def test_audit_base_pins_a_scope_stored_head_to_the_unique_root(tmp_path: Path) -> None:
    repo, root, later = _repo_with_history(tmp_path)
    diff_spec, audit = resolve_audit_base(repo, "HEAD")
    assert audit == root and audit != later, (audit, root, later)
    assert diff_spec == f"{root}..HEAD"


def test_audit_base_an_explicit_head_override_resolves_the_current_head(tmp_path: Path) -> None:
    repo, _root, later = _repo_with_history(tmp_path)
    diff_spec, audit = resolve_audit_base(repo, "HEAD", explicit=True)
    assert audit == later
    assert diff_spec == f"{later}..HEAD"


def test_audit_base_of_an_unborn_repository_has_no_baseline(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    assert resolve_audit_base(repo, "HEAD") == ("", None)
    assert resolve_audit_base(repo, "HEAD", explicit=True) == ("", None)
    assert resolve_audit_base(repo, None) == ("", None)


def test_audit_base_refuses_a_scope_head_with_several_roots(tmp_path: Path) -> None:
    # Two roots joined by a merge (like a repo that pulled unrelated history): HEAD reaches both.
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    first = _commit(repo, "first", {"a.txt": "a\n"})
    git_run(repo, "checkout", "-q", "--orphan", "other")
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    git_run(repo, "rm", "-q", "--cached", "a.txt")
    (repo / "a.txt").unlink()
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", "second root")
    git_run(repo, "merge", "-q", "--no-edit", "--allow-unrelated-histories", first)
    assert len(git_run(repo, "rev-list", "--max-parents=0", "HEAD").stdout.split()) == 2
    with pytest.raises(LcbError) as caught:
        resolve_audit_base(repo, "HEAD")
    assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_base_ref")
    # An explicit `--base-ref HEAD` still names a commit: it never reads as the unborn legacy form.
    assert resolve_audit_base(repo, "HEAD", explicit=True)[1] is not None
    assert first


def test_audit_base_resolves_a_plain_ref_and_refuses_an_unresolvable_one(tmp_path: Path) -> None:
    repo, root, _later = _repo_with_history(tmp_path)
    diff_spec, audit = resolve_audit_base(repo, root)
    assert (diff_spec, audit) == (f"{root}..HEAD", root)
    with pytest.raises(LcbError) as caught:
        resolve_audit_base(repo, "does-not-exist")
    assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_base_ref")


def test_audit_base_keeps_the_antecedent_of_a_two_dot_range(tmp_path: Path) -> None:
    repo, root, later = _repo_with_history(tmp_path)
    diff_spec, audit = resolve_audit_base(repo, f"{root}..{later}")
    assert diff_spec == f"{root}..{later}" and audit == root


def test_audit_base_of_a_three_dot_range_is_the_unique_merge_base(tmp_path: Path) -> None:
    repo, root, _later = _repo_with_history(tmp_path)
    git_run(repo, "checkout", "-q", "-b", "side", root)
    side = _commit(repo, "side", {"src/side.py": "s = 1\n"})
    git_run(repo, "checkout", "-q", "main")
    diff_spec, audit = resolve_audit_base(repo, f"{side}...main")
    assert audit == root and diff_spec == f"{side}...main"


def test_audit_base_refuses_a_three_dot_range_with_several_merge_bases(tmp_path: Path) -> None:
    # A criss-cross: each merge commit is a common ancestor of the other, so `merge-base --all` names two.
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    base = _commit(repo, "base", {"f.txt": "b\n"})
    git_run(repo, "checkout", "-q", "-b", "l1")
    left = _commit(repo, "l1", {"l1.txt": "1\n"})
    git_run(repo, "checkout", "-q", "main")
    git_run(repo, "checkout", "-q", "-b", "l2")
    right = _commit(repo, "l2", {"l2.txt": "2\n"})
    git_run(repo, "merge", "-q", "--no-edit", left)
    m1 = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(repo, "checkout", "-q", right)
    git_run(repo, "merge", "-q", "--no-edit", base)
    git_run(repo, "merge", "-q", "--no-edit", left)
    m2 = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(repo, "checkout", "-q", m1)
    git_run(repo, "merge", "-q", "--no-edit", right)
    m1 = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    bases = git_run(repo, "merge-base", "--all", m1, m2).stdout.split()
    assert len(bases) == 2, bases  # the fixture really is ambiguous
    with pytest.raises(LcbError) as caught:
        resolve_audit_base(repo, f"{m1}...{m2}")
    assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_base_ref")
    assert caught.value.details["merge_bases"] == bases


def test_audit_base_refuses_unrelated_and_malformed_ranges(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    orphan = init_git_repo(tmp_path / "orphan")
    other = git_run(orphan, "commit", "--allow-empty", "-m", "orphan").stdout.strip() or \
        git_run(orphan, "rev-parse", "HEAD").stdout.strip()
    with pytest.raises(LcbError) as caught:  # no shared history: no merge base, and B does not resolve here
        resolve_audit_base(repo, f"HEAD...{other}")
    assert caught.value.code == "invalid_base_ref"
    for bad in ("..HEAD", "HEAD..", "...", "HEAD..."):
        with pytest.raises(LcbError) as caught:
            resolve_audit_base(repo, bad)
        assert caught.value.code == "invalid_base_ref"


# --- P13.U9: `literal_paths` and the one scope matcher -------------------------------------------


def test_validate_scope_refuses_a_malformed_literal_paths() -> None:
    for bad in ("app/[id].ts", 7, {"a": 1}, [1, 2], ["a", None]):
        with pytest.raises(LcbError) as caught:
            validate_scope(_scope(allowed_paths=["app/[id].ts"], literal_paths=bad))
        assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_scope"), bad
        assert caught.value.details == {"field": "literal_paths"}, bad


def test_validate_scope_accepts_a_list_of_strings_and_an_absent_literal_paths() -> None:
    assert validate_scope(_scope(allowed_paths=["app/[id].ts"], literal_paths=["app/[id].ts"]))["lane"] == "direct"
    assert "literal_paths" not in validate_scope(_scope())


def test_allowed_by_scope_admits_a_literal_entry_only_for_itself_and_what_lies_below() -> None:
    scope = _scope(allowed_paths=["app/users/[id]/page.tsx", "src/**"], literal_paths=["app/users/[id]/page.tsx"])
    assert allowed_by_scope("app/users/[id]/page.tsx", scope) is True  # the target itself
    assert allowed_by_scope("app/users/[id]/page.tsx/nested.ts", scope) is True  # below it
    for sibling in ("app/users/i/page.tsx", "app/users/d/page.tsx", "app/users/[ix]/page.tsx"):
        assert allowed_by_scope(sibling, scope) is False, sibling  # the class the glob used to admit
    assert allowed_by_scope("src/a.py", scope) is True  # an ordinary entry keeps _matches_glob


def test_allowed_by_scope_keeps_p11_u2_reading_without_literal_paths() -> None:
    scope = _scope(allowed_paths=["app/users/[id]/page.tsx"])  # a scope written before P13.U9
    assert allowed_by_scope("app/users/i/page.tsx", scope) is True
    assert allowed_by_scope("app/users/[id]/page.tsx", scope) is True


def test_allowed_by_scope_ignores_a_literal_entry_missing_from_allowed_paths() -> None:
    scope = _scope(allowed_paths=["src/**"], literal_paths=["app/users/[id]/page.tsx"])
    assert allowed_by_scope("app/users/i/page.tsx", scope) is False
    assert allowed_by_scope("app/users/[id]/page.tsx", scope) is False

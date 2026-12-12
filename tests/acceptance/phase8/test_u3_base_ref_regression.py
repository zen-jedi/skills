"""TD24 black-box regression: how guard names the baseline it diffs and audits against.

Covers the revised contract of `scope_rules.resolve_audit_base` through the real CLI on real git
repositories: the unborn -> initial -> later progression of a scope whose stored `base_ref` is the
literal `HEAD`; an explicit `--base-ref HEAD` override in mature history (the commit HEAD names now,
never the legacy unborn form); a divergent branch with staged edits across `cli`, `pre-commit` and
`pre-push`; and `A..B` / `A...B` ranges, including an ambiguous three-dot baseline that must be
refused instead of silently picking one merge base.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))

import p1_helpers as h  # noqa: E402

STRONG = "def test_a():\n    assert 1 == 1\n"
WEAK = "def test_a():\n    pass\n"
GUARD = ("guard", "--mode", "--no-require-verify")


def _rev(repo: Path, ref: str = "HEAD") -> str:
    return h.git(repo, "rev-parse", ref).stdout.strip()


def _write_scope(repo: Path, base_ref: str) -> None:
    """Write an active scope the way triage leaves it (a `.lcb/scope.json` plus the recorded copy)."""
    scope = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**", "tests/**"],
        "locked_test_paths": [],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": base_ref,
        "verification_cmd": None,
        "created_at": "2026-11-28T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
    }
    h.write(repo, ".lcb/scope.json", json.dumps(scope, indent=2) + "\n")
    recorded = repo / ".git" / "lcb"
    recorded.mkdir(parents=True, exist_ok=True)
    (recorded / "scope.json").write_text(json.dumps(scope, indent=2) + "\n", encoding="utf-8")


def _guard(repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    return h.lcb(repo, "guard", "--no-require-verify", *args)


def _make(tmp_path: Path, files: dict[str, str], commit: bool) -> Path:
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    repo = tmp_path / "repo"
    repo.mkdir()
    h.git(repo, "init", "-q", "-b", "main")
    h.git(repo, "config", "user.name", "Fixture")
    h.git(repo, "config", "user.email", "fixture@example.com")
    for rel, text in files.items():
        h.write(repo, rel, text)
    if commit:
        h.commit_all(repo, "fixture")
    return repo.resolve()


# --- a scope-stored literal HEAD: unborn -> initial -> later -------------------------------------------


def test_unborn_scope_passes_initial_work_and_pins_the_root_once_committed(tmp_path: Path) -> None:
    repo = _make(tmp_path, {"src/app.py": "x = 1\n", "tests/test_a.py": STRONG}, commit=False)
    _write_scope(repo, "HEAD")
    rc, out = _guard(repo, "--mode", "cli")
    assert rc == 0 and out["ok"] and "test_audit" not in out, out  # no committed baseline to audit against

    root = h.commit_all(repo, "initial")  # the first commit exists: the baseline is that root
    h.write(repo, "tests/test_a.py", WEAK)
    rc, out = _guard(repo, "--mode", "cli")
    assert rc == 3 and {v["code"] for v in out["violations"]} == {"weakened_test"}, out
    assert out["test_audit"]["base"] == root

    h.git(repo, "checkout", "-q", "tests/test_a.py")
    h.git(repo, "commit", "-q", "--allow-empty", "-m", "later")  # a later commit, same root baseline
    h.write(repo, "tests/test_a.py", WEAK)
    h.commit_all(repo, "weaken")
    rc, out = _guard(repo, "--mode", "cli")
    assert rc == 3 and {v["code"] for v in out["violations"]} == {"weakened_test"}, out
    assert out["test_audit"]["base"] == root and root != _rev(repo)


def test_an_explicit_base_ref_head_in_mature_history_is_the_current_head(tmp_path: Path) -> None:
    repo = _make(tmp_path, {"src/app.py": "x = 1\n", "tests/test_a.py": STRONG}, commit=True)
    base = _rev(repo)
    _write_scope(repo, base)
    # Mature history, one root: the scope-stored HEAD form never applies, and an explicit override
    # resolves HEAD itself however far the history grows.
    h.write(repo, "tests/test_a.py", WEAK)
    h.commit_all(repo, "weaken")
    rc, out = _guard(repo, "--mode", "cli")
    assert rc == 3 and {v["code"] for v in out["violations"]} == {"weakened_test"}, out
    rc, out = _guard(repo, "--mode", "cli", "--base-ref", "HEAD")
    assert rc == 0 and out["ok"], out  # base == HEAD: the weakening is the baseline itself
    assert out["test_audit"]["base"] == _rev(repo) != base, out


# --- a divergent branch with staging, across modes ------------------------------------------------------


def test_divergent_branch_with_staging_audits_each_modes_own_snapshot(tmp_path: Path) -> None:
    repo = _make(tmp_path, {"src/app.py": "x = 1\n", "tests/test_a.py": STRONG}, commit=True)
    base = _rev(repo)
    _write_scope(repo, base)
    h.git(repo, "checkout", "-q", "-b", "feat")
    h.write(repo, "src/app.py", "x = 2\n")
    h.commit_all(repo, "feat")
    h.write(repo, "tests/test_a.py", WEAK)
    h.git(repo, "add", "tests/test_a.py")

    rc, out = _guard(repo, "--mode", "pre-commit")
    assert rc == 3 and {v["code"] for v in out["violations"]} == {"weakened_test"}, out
    assert out["test_audit"]["snapshot"] == "index"

    rc, out = _guard(repo, "--mode", "cli")
    assert rc == 3 and {v["code"] for v in out["violations"]} == {"weakened_test"}, out
    assert out["test_audit"]["snapshot"] == "working_tree"

    rc, out = _guard(repo, "--mode", "pre-push")
    assert rc == 3 and "dirty_working_tree" in {v["code"] for v in out["violations"]}, out
    assert out["test_audit"]["snapshot"] == "head"  # committed HEAD still strong; staging is not pushed


def test_a_committed_weakening_on_a_divergent_branch_blocks_pre_push(tmp_path: Path) -> None:
    repo = _make(tmp_path, {"src/app.py": "x = 1\n", "tests/test_a.py": STRONG}, commit=True)
    base = _rev(repo)
    _write_scope(repo, base)
    h.git(repo, "checkout", "-q", "-b", "feat")
    h.write(repo, "tests/test_a.py", WEAK)
    h.commit_all(repo, "weaken")
    rc, out = _guard(repo, "--mode", "pre-push")
    assert rc == 3 and {v["code"] for v in out["violations"]} == {"weakened_test"}, out
    assert out["test_audit"]["snapshot"] == "head" and out["test_audit"]["base"] == base


# --- ranges: the antecedent is explicit, the right endpoint immutable -----------------------------------


def test_a_two_dot_range_keeps_its_antecedent_and_b_is_immutable_history(tmp_path: Path) -> None:
    repo = _make(tmp_path, {"src/app.py": "x = 1\n", "tests/test_a.py": STRONG}, commit=True)
    base = _rev(repo)
    h.write(repo, "tests/test_a.py", "def test_a():\n    assert 1 == 1\n\n\ndef test_b():\n    assert True\n")
    mid = h.commit_all(repo, "trivial test added")
    h.write(repo, "tests/test_a.py", WEAK)
    h.commit_all(repo, "weaken at head")
    _write_scope(repo, f"{base}..{mid}")

    rc, out = _guard(repo, "--mode", "cli")
    # The range's own change (a trivial new test) is what the paths come from; HEAD's weakening is not
    # part of A..B, but the working-tree copy the mode vouches for is what the audit reads.
    assert out["test_audit"]["base"] == base, out
    assert "tests/test_a.py" in out["changed_files"], out
    assert {v["code"] for v in out["violations"]} == {"weakened_test"}, out
    rc, out = _guard(repo, "--mode", "cli", "--base-ref", f"{base}..{mid}")
    assert out["test_audit"]["base"] == base, out


def test_a_three_dot_range_uses_the_unique_merge_base(tmp_path: Path) -> None:
    repo = _make(tmp_path, {"src/app.py": "x = 1\n", "tests/test_a.py": STRONG}, commit=True)
    base = _rev(repo)
    h.git(repo, "checkout", "-q", "-b", "side")
    h.write(repo, "src/side.py", "s = 1\n")
    h.commit_all(repo, "side")
    side = _rev(repo)
    h.git(repo, "checkout", "-q", "main")
    h.write(repo, "src/main.py", "m = 1\n")
    h.commit_all(repo, "main change")
    _write_scope(repo, base)

    rc, out = _guard(repo, "--mode", "cli", "--base-ref", f"{side}...main")
    assert rc == 0 and out["ok"], out
    assert out["test_audit"]["base"] == base, out  # the merge base of side and main


def test_a_three_dot_range_with_several_merge_bases_is_refused(tmp_path: Path) -> None:
    # A criss-cross: each merge commit is a common ancestor of the other, so the baseline is ambiguous.
    repo = _make(tmp_path, {"f.txt": "b\n"}, commit=True)
    base = _rev(repo)
    h.git(repo, "checkout", "-q", "-b", "l1")
    h.write(repo, "l1.txt", "1\n")
    h.commit_all(repo, "l1")
    left = _rev(repo)
    h.git(repo, "checkout", "-q", "main")
    h.git(repo, "checkout", "-q", "-b", "l2")
    h.write(repo, "l2.txt", "2\n")
    h.commit_all(repo, "l2")
    right = _rev(repo)
    h.git(repo, "merge", "-q", "--no-edit", left)
    m1 = _rev(repo)
    h.git(repo, "checkout", "-q", right)
    h.git(repo, "merge", "-q", "--no-edit", base)
    h.git(repo, "merge", "-q", "--no-edit", left)
    m2 = _rev(repo)
    h.git(repo, "checkout", "-q", m1)
    h.git(repo, "merge", "-q", "--no-edit", right)
    m1 = _rev(repo)
    assert len(h.git(repo, "merge-base", "--all", m1, m2).stdout.split()) == 2
    _write_scope(repo, base)

    rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify", "--base-ref", f"{m1}...{m2}")
    assert rc == 2 and out.get("code") == "invalid_base_ref", out
    assert len(out.get("details", {}).get("merge_bases", [])) == 2, out


def test_an_unresolvable_or_malformed_base_ref_is_refused_not_silently_skipped(tmp_path: Path) -> None:
    repo = _make(tmp_path, {"src/app.py": "x = 1\n", "tests/test_a.py": STRONG}, commit=True)
    _write_scope(repo, _rev(repo))
    for bad in ("no-such-ref", "..HEAD", "HEAD..", "HEAD...", f"{_rev(repo)}...no-such-ref"):
        rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify", "--base-ref", bad)
        assert rc == 2 and out.get("code") == "invalid_base_ref", (bad, out)

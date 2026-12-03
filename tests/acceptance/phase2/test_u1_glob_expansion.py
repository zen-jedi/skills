"""P2.U1: sandbox-profile expands policy globs to exact rules for the files tracked at HEAD, and warns."""

from __future__ import annotations

from pathlib import Path

import p2_helpers as h

GLOB_POLICY = h.policy(
    protected_paths=["migrations/**", "vendor/", "*.sql", "db/*.sql", "legacy/*.sql"],
    locked_tests=["tests/test_app.py", "tests/**/test_*.py"],
)
EXTRA = {
    "root.sql": "select 1;\n",
    "sub/dir/deep.sql": "select 2;\n",
    "db/a.sql": "select 3;\n",
    "db/b.sql": "select 4;\n",
    "db/we[ir]d.sql": "select 5;\n",
    "tests/unit/test_x.py": "def test_x():\n    assert True\n",
}


def _glob_repo(tmp_path: Path) -> Path:
    repo = h.make_repo(tmp_path, with_policy=GLOB_POLICY, extra_files=EXTRA)
    h.write(repo, "db/new.sql", "select 6;\n")  # untracked: not at HEAD
    return repo


def _warnings(out: dict) -> dict[tuple[str, str], dict]:
    return {(w.get("policy_key"), w.get("pattern")): w for w in out.get("warnings") or []}


def test_globs_expand_to_tracked_files_at_head(tmp_path: Path) -> None:
    repo = _glob_repo(tmp_path)
    rc, out = h.profile(repo)
    assert rc == 0, out
    deny = h.deny_rules(out)
    assert len(deny) == len(set(deny)), deny
    for rule in (
        "Edit(./*.sql)", "Edit(./root.sql)",
        "Edit(./db/*.sql)", "Edit(./db/a.sql)", "Edit(./db/b.sql)",
        "Edit(./legacy/*.sql)",
        "Edit(./tests/**/test_*.py)", "Edit(./tests/unit/test_x.py)",
    ):
        assert rule in deny, (rule, sorted(deny))
    for rule in (
        "Edit(./sub/dir/deep.sql)",  # lcb's `*` does not cross `/`
        "Edit(./migrations/001.sql)",  # `*.sql` is anchored at the root
        "Edit(./db/new.sql)",  # untracked
        "Edit(./db/we[ir]d.sql)",  # would read as a pattern
    ):
        assert rule not in deny, (rule, sorted(deny))


def test_directory_and_exact_entries_are_unchanged(tmp_path: Path) -> None:
    repo = _glob_repo(tmp_path)
    rc, out = h.profile(repo)
    assert rc == 0, out
    deny = h.deny_rules(out)
    assert {"Edit(./migrations/**)", "Edit(./vendor/**)", "Edit(./tests/test_app.py)",
            "Edit(./tests/test_app.py/**)"} <= set(deny), sorted(deny)
    assert not [r for r in deny if r.startswith("Edit(./migrations/") and r != "Edit(./migrations/**)"], deny


def test_each_glob_gets_a_warning(tmp_path: Path) -> None:
    repo = _glob_repo(tmp_path)
    rc, out = h.profile(repo)
    assert rc == 0, out
    assert "warnings" not in out["settings"], "warnings must not be merged into .claude/settings.json"
    warnings = _warnings(out)
    assert set(warnings) == {
        ("protected_paths", "*.sql"),
        ("protected_paths", "db/*.sql"),
        ("protected_paths", "legacy/*.sql"),
        ("locked_tests", "tests/**/test_*.py"),
    }, out.get("warnings")
    for (_key, pattern), w in warnings.items():
        assert w.get("code") == "glob_not_enforced_by_sandbox", w
        message = str(w.get("message", ""))
        assert pattern in message and "permission parser" in message and "CI" in message, w
    assert warnings[("protected_paths", "*.sql")]["expanded"] == ["root.sql"]
    assert warnings[("protected_paths", "db/*.sql")]["expanded"] == ["db/a.sql", "db/b.sql"]
    assert warnings[("protected_paths", "db/*.sql")]["unexpanded"] == ["db/we[ir]d.sql"]
    assert warnings[("locked_tests", "tests/**/test_*.py")]["expanded"] == ["tests/test_app.py", "tests/unit/test_x.py"]


def test_a_glob_matching_nothing_still_warns(tmp_path: Path) -> None:
    repo = _glob_repo(tmp_path)
    rc, out = h.profile(repo)
    assert rc == 0, out
    w = _warnings(out).get(("protected_paths", "legacy/*.sql"))
    assert w is not None, out.get("warnings")
    assert w["expanded"] == [] and w["unexpanded"] == [], w
    assert "no tracked file" in str(w.get("message", "")), w
    assert not [r for r in h.deny_rules(out) if r.startswith("Edit(./legacy/") and r != "Edit(./legacy/*.sql)"]


def test_no_globs_no_warnings(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    assert out.get("warnings") == [], out


def test_expansion_reads_head_not_the_working_tree(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy(protected_paths=["db/*.sql"]), extra_files={"db/a.sql": "x\n"})
    h.write(repo, "db/b.sql", "y\n")
    h.git(repo, "add", "db/b.sql")  # staged, not committed
    rc, out = h.profile(repo)
    assert rc == 0, out
    deny = h.deny_rules(out)
    assert "Edit(./db/a.sql)" in deny and "Edit(./db/b.sql)" not in deny, deny


def test_adapter_readme_no_longer_overclaims() -> None:
    text = (h.LCB_ROOT / "adapters" / "claude" / "README.md").read_text(encoding="utf-8")
    assert "no longer matters" not in text, "globs are not enforced by the Linux sandbox; qualify the claim"
    assert "warnings" in text, "the README must tell the human to read the profile's warnings"

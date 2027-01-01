"""The `test_audit_failed` refusal is gone with the weakened-test audit (docs/adr/0004-what-stays.md)."""

from p9_helpers import ROOT, commit, invoke, new_repo


def test_a_deeply_nested_test_copy_no_longer_stops_guard(tmp_path):
    repo = new_repo(tmp_path / "repo")
    (repo / "tests").mkdir()
    source = repo / "tests/test_app.py"
    source.write_text("def test_plain():\n    assert 1 == 1\n")
    base = commit(repo)
    source.write_text("def test_plain():\n    assert " + "not " * 1500 + "1\n")
    commit(repo, "Change test")
    out = invoke(ROOT / "scripts/lcb.py", repo, "guard", "--mode", "ci", "--base-ref", base)
    assert out["ok"] is True and out["violations"] == []

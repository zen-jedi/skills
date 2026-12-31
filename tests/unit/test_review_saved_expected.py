"""Use a saved expected scalar only after observing both sides of the same TestCase call."""

import ast

import pytest
from test_review_unittest_runner import SUITE, ballot, plan, subject

from lib.contract_probe import saved_expected_checks

DIRECT = "self.assertEqual(double(3), 6)"
CHECK = "self.assertEqual(double(value), wanted)"
BODY = "value = 3\n        wanted = 6\n        " + CHECK
SAVED = SUITE.replace(DIRECT, BODY)


@pytest.mark.parametrize("path", ["receipts.py", "test.py", "tests/test_bills.py"])
def test_static_cache_has_no_effect_outside_blind_v6(tmp_path, monkeypatch, path):
    repo = subject(tmp_path, SAVED, name=path)
    cache = tmp_path / "cache"
    for reference in ["HEAD", None, "HEAD", None]:
        calls, _ = plan(repo, monkeypatch, cache=cache, reference=reference)
        assert calls == ([] if reference else [("amounts.py", path)])
    assert not plan(repo, monkeypatch, cache=cache, version=5)[0]
    calls, result = plan(repo, monkeypatch, budget=0)
    assert not calls
    assert any(g["reason"] == "budget_exhausted" and g["path"] == "amounts.py" for g in result["gaps"])


@pytest.mark.parametrize("change", [
    "wanted = 5\n        wanted = 6", "wanted = value", "wanted = 2 * 3", "wanted = other = 6",
    "if value: wanted = 6", "wanted = 6\n        return", "wanted = 6\n        self.skipTest('skip')",
    "wanted = 6\n        wanted += 0", "wanted = 6\n        del wanted", "global wanted\n        wanted = 6",
    "wanted = [6]", "wanted = None", "wanted = " + str(2**70), "wanted = 'x" + "x" * 97 + "'",
    "self = wanted = 6", "wanted = factory()", "wanted = 6\n        double = fake",
])
def test_rejects_unknown_or_non_unique_local(change):
    source = SAVED.replace("wanted = 6", change)
    assert not list(saved_expected_checks(ast.parse(source), source.splitlines()))


@pytest.mark.parametrize("change", [
    "self.assertEqual(double(wanted), wanted)", "self.assertEqual(other(double(value)), wanted)",
    "self.assertEqual(double(value), wanted, 'reason')", "self.assertEqual(double(*value), wanted)",
    "assert double(value) == wanted", "self.assertEqual(double(value), wanted)\n        return",
])
def test_other_shapes_do_not_supply_this_hint(change):
    source = SAVED.replace(CHECK, change)
    assert not list(saved_expected_checks(ast.parse(source), source.splitlines()))


def test_shadow_and_existing_pairs_keep_priority(tmp_path, monkeypatch):
    other = SUITE.replace("from amounts import double", "from rates import double")
    repo = subject(tmp_path, SAVED, **{"rates.py": "def double(x): return x * 2", "test_rates.py": other})
    assert plan(repo, monkeypatch)[0] == [("rates.py", "test_rates.py")]
    repo = subject(tmp_path / "shadow", SAVED, **{"unittest.py": "class TestCase: pass"})
    assert not plan(repo, monkeypatch)[0]


@pytest.mark.parametrize("test_name,comparison", [
    ("test_value", CHECK), ("test_double", "self.assertEqual(wanted, double(value))"),
])
def test_exact_call_and_operands_survive_replay(tmp_path, test_name, comparison):
    p = ballot(subject(tmp_path, SAVED.replace("test_value", test_name).replace(CHECK, comparison)))
    row, = [o for o in p["options"] if o["status"] == "defect"]
    assert row["component"] == "amounts.py::double" and row["test_line"] == 8
    assert "double(3)" in row["behavior"] and "Required 6, returned 5" in row["comparison"]


def test_control_requires_a_real_comparison(tmp_path):
    p = ballot(subject(tmp_path, SAVED.replace("wanted = 6", "wanted = 5")))
    row, = [o for o in p["options"] if o["component"] == "amounts.py::double"]
    assert row["status"] == "guarded" and row["test_line"] == 8


@pytest.mark.parametrize("override", [
    "def assertEqual(self, a, b): pass",
    "def assertEqual(self, a, b): raise AssertionError('other')",
    "def assertEqual(self, a, b): super().assertEqual(a, b)",
    "def setUp(self): self.skipTest('disabled')",
    "def setUp(self): globals()['double'] = lambda x: 4",
    "def setUp(self): self.addCleanup(self.fail)",
    "def setUp(self): unittest.TestCase.assertEqual = lambda *a: None",
])
def test_substitution_or_skip_never_gives_credit(tmp_path, override):
    suite = SAVED.replace("    def test_value", "    " + override + "\n    def test_double")
    if "Cleanup" in override:
        suite = suite.replace("wanted = 6", "wanted = 5")
    p = ballot(subject(tmp_path, suite))
    assert not [o for o in p["options"] + p["relations"] if o.get("test")]


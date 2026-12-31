"""A dictionary is a hint. The actual TestCase comparison determines the witness."""

import ast

import pytest
from test_review_unittest_runner import ballot, plan

from conftest import init_git_repo
from lib.contract_probe import saved_expected_checks

FUNCTION = """def tidy(text):
    return text.strip()
"""
CALL = "api.tidy(key)"
CHECK = f"self.assertEqual({CALL}, cases[key])"
SUITE = f'''import unittest
import trims as api

class Spaces(unittest.TestCase):
    def test_samples(self):
        cases = {{"one": "one", " two ": "two", "last": "last"}}
        for key in cases:
            {CHECK}
'''


def subject(tmp_path, *, suite=SUITE, source=FUNCTION, **extra):
    return init_git_repo(tmp_path / "repo", files={"trims.py": source, "tests/test_spaces.py": suite, **extra})


def alerts(p):
    return [o for o in p["options"] + p["relations"] if o.get("test")]


@pytest.mark.parametrize(("direct", "reverse"), [(False, False), (False, True), (True, False), (True, True)])
def test_only_the_failing_iteration_has_a_witness(tmp_path, direct, reverse):
    suite = SUITE.replace("test_samples", "test_tidy" if direct else "test_samples")
    if reverse:
        suite = suite.replace(CHECK, f"self.assertEqual(cases[key], {CALL})")
    if direct:
        suite = suite.replace("import trims as api", "from trims import tidy").replace("api.tidy", "tidy")
    p = ballot(subject(tmp_path, suite=suite, source=FUNCTION.replace(".strip()", "")))
    row, = alerts(p)
    assert row["component"] == "trims.py::tidy" and row["status"] == "defect"
    assert row["test_line"] == 8 and "tidy(' two ')" in row["behavior"]
    assert "Required 'two', returned ' two '" in row["comparison"]
    assert "last" not in row["behavior"]


def test_pass_ends_on_the_final_observed_key(tmp_path):
    row, = alerts(ballot(subject(tmp_path)))
    assert row["status"] == "guarded" and "tidy('last')" in row["behavior"]


def test_cached_blind_hint_is_only_a_fallback(tmp_path, monkeypatch):
    repo = subject(tmp_path)
    cache = tmp_path / "inventory"
    for ref in (None, "HEAD", None):
        calls, _ = plan(repo, monkeypatch, cache=cache, reference=ref)
        assert calls == ([] if ref else [("trims.py", "tests/test_spaces.py")])
    assert not plan(repo, monkeypatch, version=5)[0]
    calls, data = plan(repo, monkeypatch, budget=0)
    assert not calls and any(g["reason"] == "budget_exhausted" for g in data["gaps"])
    other = "from trims import tidy\n\ndef test_tidy():\n    assert tidy('') == ''\n"
    repo = subject(tmp_path / "other", **{"tests/test_core.py": other})
    assert plan(repo, monkeypatch, budget=1)[0] == [("trims.py", "tests/test_core.py")]


@pytest.mark.parametrize(("old", "new"), [
    ("for key in cases:", "for key in sorted(cases):"),
    ("for key in cases:", "for key in cases:\n            if not key: continue"),
    ("for key in cases:", "cases = cases.copy()\n        for key in cases:"),
    ("for key in cases:", "for key in cases:\n            cases[key] = 'x'"),
    ("for key in cases:", "for key in cases:\n            self.skipTest('inactive')"),
    ("for key in cases:", "for key in cases:\n            break"),
    ("for key in cases:", "for key in cases:\n            return"),
    ("for key in cases:", "for key in cases:\n            key = 'last'"),
    ("def test_samples", "@unittest.skip('inactive')\n    def test_samples"),
    ("cases[key]", "cases['one']"),
    ("cases[key]", "cases.get(key)"),
    ("cases[key]", "other[key]"),
    (CALL, "api.tidy(cases[key])"),
    (CALL, "api.tidy(key.strip())"),
    (CALL, "api.tidy('one')"),
    (CALL, "api.tidy(text=key)"),
    (CALL, "api.tidy(key, key)"),
    (CALL, "cases.tidy(key)"),
    ('"one": "one"', '"one": 0'),
    ('"one": "one"', '0: "one"'),
    ('"one": "one"', '"one": "first", "one": "one"'),
    ('"one": "one"', '**more'),
    ('"one": "one"', '"one": "x" + "y"'),
    ("unittest.TestCase", "object"),
    ("self.assertEqual", "self.assertIs"),
    (CHECK, CHECK + "\n        else:\n            pass"),
])
def test_ambiguous_and_inactive_rows_are_not_hints(old, new):
    assert old in SUITE
    text = SUITE.replace(old, new)
    assert not list(saved_expected_checks(ast.parse(text), text.splitlines()))


@pytest.mark.parametrize("size", [0, 1, 32, 33])
def test_bounded_distinct_keys(size):
    text = SUITE.replace(SUITE.splitlines()[5], "        cases = " + repr({str(i): "x" for i in range(size)}))
    checks = list(saved_expected_checks(ast.parse(text), text.splitlines()))
    assert len(checks) == int(1 <= size <= 32)


@pytest.mark.parametrize("body", [
    "def setUp(self): self.skipTest('inactive')",
    "def assertEqual(self, a, b): pass",
    "def assertEqual(self, a, b): super().assertEqual(a, b)",
    "def setUp(self): api.tidy = lambda text: 'other'",
    "def setUp(self): unittest.TestCase.assertEqual = lambda *a: None",
    "def setUp(self): self.addCleanup(self.fail)",
])
def test_no_credit_for_substitution_or_unrelated_failure(tmp_path, body):
    suite = SUITE.replace("    def test_samples", f"    {body}\n    def test_tidy")
    assert not alerts(ballot(subject(tmp_path, suite=suite)))


@pytest.mark.parametrize("action", [
    "import unittest; raise unittest.SkipTest('skip before final row')",
    "raise AssertionError('inside the implementation')",
    "import sys; sys._getframe(1).f_locals['cases']['last'] = 'changed'",
    "import sys; sys._getframe(1).f_locals['cases'][' two '] = 'wrong'",
    "return object()",
])
def test_no_credit_for_interrupted_or_mutated_table(tmp_path, action):
    source = FUNCTION.replace("    return text", f"    if text != 'one':\n        {action}\n    return text")
    assert not alerts(ballot(subject(tmp_path, source=source)))

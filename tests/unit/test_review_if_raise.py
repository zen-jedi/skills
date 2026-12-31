"""A conditional raise needs a real call, return and matching pytest outcome."""

import ast

import pytest
from test_review_unittest_runner import ballot, plan

from conftest import init_git_repo
from lib.contract_probe import saved_expected_checks

SOURCE = """def cost(a, b):
    return a + b
"""
GUARD = "if api.cost(4, 3) != 12:"
SUITE = f'''import fees as api

def test_price():
    """Check the price."""
    {GUARD}
        raise AssertionError()
'''


def subject(tmp_path, suite=SUITE, source=SOURCE, **extra):
    return init_git_repo(tmp_path / "repo", files={"fees.py": source, "tests/test_price.py": suite, **extra})


def observations(repo):
    packet = ballot(repo)
    return [o for o in packet["options"] + packet["relations"] if o.get("test")]


@pytest.mark.parametrize("direct", [False, True])
@pytest.mark.parametrize("operation,status", [("+", "defect"), ("*", "guarded")])
def test_branch_only_reports_the_observed_call(tmp_path, direct, operation, status):
    suite = SUITE
    if direct:
        suite = suite.replace("import fees as api", "from fees import cost").replace("api.cost", "cost")
    row, = observations(subject(tmp_path, suite, SOURCE.replace("+", operation)))
    assert row["component"] == "fees.py::cost" and row["test_line"] == 5 and row["status"] == status
    assert "cost(4, 3)" in row["behavior"] and not row.get("unittest_failure")
    if status == "defect":
        assert row["comparison"] == "cost(4, 3) -> 7 (expected 12)"


@pytest.mark.parametrize(("old", "new"), [
    ("if ", "while "), ("!= 12", "== 12"), ("!= 12", "is not None"),
    ("!= 12", "!= 12 != 0"), ("!= 12", "!= expected"), ("!= 12", "!= 12 and True"),
    ("!= 12", "!= 'x' * 10"), ("!= 12", "!= 1e500"), ("!= 12", "!= " + str(2**70)),
    ("4, 3", "4, b=3"), ("4, 3", "*inputs"), ("4, 3", ""), ("4, 3", "1,2,3,4,5"),
    ("4, 3", "4, other()"), ("4, 3", "4, False or 3"), ("4, 3", "1,\n        3"),
    ("4, 3", "[1], 3"), ("4, 3", repr("x" * 97)), ("api.cost", "obj.api.cost"),
    ("AssertionError()", "ValueError()"), ("AssertionError()", "AssertionError('else')"),
    ("AssertionError()", "AssertionError() from None"), ("raise AssertionError()", "pass"),
    ("raise AssertionError()", "pass; raise AssertionError()"),
    (":\n        raise", ": raise"), ("def test_price", "@skip\ndef test_price"),
    ("test_price()", "test_price(fixture)"), ("test_price()", "helper()"),
    (GUARD, "return\n    " + GUARD), (GUARD, GUARD + " " * 200),
    ("AssertionError()", "AssertionError()\n    else: pass"),
    ("AssertionError()", "AssertionError()\n    return"),
])
def test_only_direct_unconditional_test_bodies_supply_hints(old, new):
    text = SUITE.replace(old, new)
    assert text != SUITE and not list(saved_expected_checks(ast.parse(text), text.splitlines()))


@pytest.mark.parametrize("source", [
    "def cost(a,b): raise AssertionError()",
    "def cost(a,b): return None",
    "def cost(*args): return 0",
    "def cost(a,b,c=0): return 0",
    "def cost(a,b): return float('nan')",
    "class Price(int): pass\ndef cost(a,b): return Price(0)",
    "def cost(a,b): return 'x' * 129",
    "def cost(a,b): return 0\ndef cost(a,b): return 0\ncost = lambda a,b: 0",
    "def decorate(f): return f\n@decorate\ndef cost(a,b): return 0",
])
def test_exceptions_opaque_returns_and_unknown_arguments_abstain(tmp_path, source):
    assert not observations(subject(tmp_path, source=source + "\n"))


@pytest.mark.parametrize("prefix", [
    "import pytest\npytestmark = pytest.mark.skip",
    "import pytest\npytestmark = pytest.mark.xfail",
    "api.cost = lambda a, b: 0",
    "original = api.cost\napi.cost = lambda a, b: original(a, b)",
    "AssertionError = lambda: __import__('builtins').AssertionError()",
    "class AssertionError(Exception): pass",
])
def test_no_substitution_or_skip_supplies_credit(tmp_path, prefix):
    suite = SUITE.replace("def test_price", prefix + "\n\ndef test_price")
    assert not observations(subject(tmp_path, suite))


def test_saved_hint_is_blind_only_and_cannot_displace_a_normal_pair(tmp_path, monkeypatch):
    repo = subject(tmp_path)
    cache = tmp_path / "cache"
    for ref in ("HEAD", None, "HEAD", None):
        calls, _ = plan(repo, monkeypatch, cache=cache, reference=ref)
        assert calls == ([] if ref else [("fees.py", "tests/test_price.py")])
    assert not plan(repo, monkeypatch, version=5)[0]
    assert not plan(repo, monkeypatch, budget=0)[0]
    repo = subject(tmp_path / "mixed", **{
        "rates.py": SOURCE,
        "test_cost.py": "from rates import cost\ndef test_cost():\n    assert cost(2, 2) == 4\n",
    })
    assert plan(repo, monkeypatch)[0] == [("rates.py", "test_cost.py")]


def test_direct_and_conditional_owners_coexist_in_one_suite(tmp_path):
    suite = SUITE + "\ndef test_rate():\n    assert api.rate(2) == 4\n"
    source = SOURCE + "\ndef rate(n): return 2 * n\n"
    rows = observations(subject(tmp_path, suite, source))
    assert {(row["component"], row["status"]) for row in rows} == {
        ("fees.py::cost", "defect"), ("fees.py::rate", "guarded"),
    }

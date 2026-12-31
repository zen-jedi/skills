"""A bare assert must observe the actual predicate and the test's own truth decision."""

import ast

import pytest
from test_review_defect_witnesses import _repo, _report, _row
from test_review_unittest_runner import ballot

from conftest import init_git_repo
from lib import discovery, review_packet
from lib.contract_probe import item_checks

API = '''from display import explain

@explain
def fits(width, /, *, capacity):
    return width < capacity
'''
WRAPPER = '''from functools import wraps

class Rejection:
    checked = False
    def __bool__(self):
        if self.checked:
            raise AssertionError("second evaluation")
        self.checked = True
        return False

    def __repr__(self):
        raise AssertionError("do not render")

def explain(fn):
    @wraps(fn)
    def report(*args, **kw):
        return True if fn(*args, **kw) else Rejection()
    return report
'''
SUITE = '''import pytest
from loading import fits

@pytest.mark.parametrize(("size", "limit"), [(1, 3), (3, 3)])
def test_small_load(size, limit):
    """Exercise the inclusive upper bound."""
    assert fits(size, capacity=limit)
'''


def observed(tmp_path, api=API, wrapper=WRAPPER, suite=SUITE):
    root = init_git_repo(tmp_path / "repo", files={
        "loading.py": api, "display.py": wrapper, "tests/test_loading.py": suite,
    })
    packet = ballot(root)
    assert packet["selected"] == ["loading.py"]
    return [r for r in packet["options"] + packet["relations"] if r.get("test")]


@pytest.mark.parametrize("route", ["direct", "forward", "conditional"])
def test_predicate_records_only_the_actual_outcome(tmp_path, route):
    api = API.replace("@explain\n", "") if route == "direct" else API
    wrapper = WRAPPER.replace("True if fn(*args, **kw) else Rejection()", "fn(*args, **kw)") if route == "forward" else WRAPPER
    rows = observed(tmp_path, api, wrapper)
    assert len(rows) == 2
    assert all(r["component"] == "loading.py::fits" and r["test_line"] == 7 for r in rows)
    failed, = [r for r in rows if r["status"] == "defect"]
    assert failed["test"].endswith("test_small_load[3-3]")
    assert {r["status"] for r in rows} == {"defect", "guarded"}
    assert all("unittest_failure" not in r for r in rows)


@pytest.mark.parametrize("body", [
    "fn(*args, **kw); return False",
    "return not fn(*args, **kw)",
    "return True if fn(8, **kw) else Rejection()",
    "return False if fn(*args, **kw) else Rejection()",
    "fn(*args, **kw); return fn(*args, **kw)",
    "raise AssertionError()",
])
def test_predicate_never_credits_a_replaced_or_ignored_call(tmp_path, body):
    assert not observed(tmp_path, wrapper=WRAPPER.replace("return True if fn(*args, **kw) else Rejection()", body))


@pytest.mark.parametrize("code", ["return True", "raise AssertionError()", "return 0"])
def test_a_proxy_cannot_change_the_truth_or_fail_instead(tmp_path, code):
    rows = observed(tmp_path, wrapper=WRAPPER.replace("return False", code))
    assert [r["status"] for r in rows] == ["guarded"]


@pytest.mark.parametrize("change", [
    'pytestmark = pytest.mark.xfail(strict=True)', 'pytestmark = pytest.mark.skip',
    'def fits(*args, **kwargs): return False',
])
def test_unavailable_or_substituted_item_leaves_no_claim(tmp_path, change):
    assert not observed(tmp_path, suite=SUITE + "\n" + change + "\n")


@pytest.mark.parametrize("expr", [
    "not fits(size, capacity=limit)", "fits(size, capacity=limit) and False",
    "fits(size, capacity=limit); assert False", "fits(size, capacity=10)",
    "fits(*size, **limit)", "fits(size, capacity=limit), 'message'",
])
def test_predicate_hint_requires_the_whole_direct_assertion(expr):
    suite = SUITE.replace("fits(size, capacity=limit)", expr)
    assert not list(item_checks(ast.parse(suite), suite.splitlines()))


def test_predicate_is_only_a_lead_in_an_existing_pair():
    [(line, check)] = item_checks(ast.parse(SUITE), SUITE.splitlines())
    assert check.predicate and check.name == "fits" and check.keywords == (("capacity", "limit"),)
    area = {"path": "tests/test_loading.py", "item_assertions": [line]}
    assert discovery._saved_lines([area]) == {area["path"]: [7]}
    assert discovery._linked_tests([area], [], standalone=True) == {}


def test_predicates_do_not_displace_prior_items_at_the_cap(tmp_path):
    api = API + """
@explain
def volume(x, y):
    return x + y
"""
    suite = SUITE.replace("[(1, 3), (3, 3)]", "[(1, 3)] * 100") + """
from loading import volume

@pytest.mark.parametrize("x,y", [(2, 3)])
def test_dims(x, y):
    assert volume(x, y) == 6
"""
    # Keep the comparison's decorator in the API module, as required for
    # numeric comparisons. The predicate uses the same transparent wrapper.
    module = WRAPPER.replace("True if fn(*args, **kw) else Rejection()", "fn(*args, **kw)")
    rows = observed(tmp_path, module + api.replace("from display import explain", ""), suite=suite)
    assert any(r["component"] == "loading.py::volume" and r["status"] == "defect" for r in rows)


@pytest.mark.parametrize("status,cap", [("guarded", 28), ("defect", 16)])
@pytest.mark.parametrize("free", [0, 1])
def test_predicates_can_only_fill_free_ballot_slots(tmp_path, status, cap, free):
    rows = [
        _row("meter.py", f"measure_{i}", 1, status, observed="4" if status == "guarded" else "3")
        for i in range(cap - free)
    ]
    late = _row("meter.py", "room", 2, status, "assert room(a)", "True", str(status == "guarded"),
                predicate_check=True, source="test", test="test_meter.py::test_small[2]", test_line=4)

    root, sha = _repo(tmp_path, rows)

    def options(items):
        return review_packet.blind(str(root), _report(items, sha), 6)["options"]

    prior = options(rows)
    assert len(prior) == cap - free
    current = options([late, *rows])
    assert len(current) == cap and current[:len(prior)] == prior
    assert [o["component"] for o in current[len(prior):]] == ["meter.py::room"] * free


def test_repeated_predicate_failures_keep_the_distinct_item_ids(tmp_path):
    rows = observed(tmp_path, suite=SUITE.replace("(1, 3)", "(4, 4)"))
    assert len(rows) == 2 and all(r["status"] == "defect" and r["test"] in r["behavior"] for r in rows)
    assert len({r["test"] for r in rows}) == 2

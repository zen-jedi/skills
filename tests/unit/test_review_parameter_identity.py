"""A direct singleton assertion may fill only a free blind slot."""

import ast

import pytest
from test_review_defect_witnesses import _repo, _report, _row
from test_review_unittest_runner import ballot, plan

from conftest import init_git_repo
from lib import discovery, review_packet
from lib.contract_probe import item_checks

MODULE = "src/shelves/inventory.py"
SUITE = "tests/test_catalogue.py"
API = """def ready(count):
    return count > 2
"""
TABLE = '''import pytest
from shelves import ready

@pytest.mark.parametrize("count", [1, 3])
def test_priority(count):
    assert ready(count) is True
'''


def subject(tmp_path, source=API, suite=TABLE, **files):
    return init_git_repo(tmp_path / "repo", files={
        MODULE: source, "src/shelves/__init__.py": "from .inventory import ready\n", SUITE: suite, **files,
    })


@pytest.mark.parametrize(("expected", "actual"), [("True", "1"), ("False", "0"), ("True", "False")])
def test_parameter_identity_uses_identity_not_equality(tmp_path, expected, actual):
    p = ballot(subject(tmp_path, API.replace("count > 2", actual), TABLE.replace("True", expected)))
    assert len(p["options"]) == 2
    for o in p["options"]:
        assert o["component"] == MODULE + "::ready"
        assert o["boolean_check"] and o["status"] == "defect"
        assert o["test_line"] == 6 and o["test"] in o["behavior"]
        assert f"returned {actual} (expected {expected})" in o["behavior"]


def test_parameter_identity_match_and_failure(tmp_path):
    p = ballot(subject(tmp_path))
    assert [(o["test"].split("::")[-1], o["status"]) for o in p["options"]] == [
        ("test_priority[1]", "defect"), ("test_priority[3]", "guarded")
    ]


@pytest.mark.parametrize("expr", [
    "ready(count) is not False", "ready(count) is None", "ready(count) is 1",
    "ready(count) is True is True", "True is ready(count)", "ready(count) is True or False",
    "ready(count + 1) is True", "bool(ready(count)) is True", "ready(count) is True; assert False",
])
def test_parameter_identity_rejects_indirect_comparisons(expr):
    s = TABLE.replace("ready(count) is True", expr)
    assert not list(item_checks(ast.parse(s), s.splitlines()))


@pytest.mark.parametrize("change", [
    "def ready(count): return False", "pytestmark = pytest.mark.xfail(strict=True)",
    "pytestmark = pytest.mark.skip",
])
def test_parameter_identity_requires_bound_executed_call(tmp_path, change):
    assert not ballot(subject(tmp_path, suite=TABLE + change + "\n"))["options"]


def test_parameter_identity_assertion_inside_callee_is_inconclusive(tmp_path):
    assert not ballot(subject(tmp_path, API.replace("return count > 2", "raise AssertionError()")))["options"]


def test_parameter_identity_scope_and_cache(tmp_path, monkeypatch):
    repo = subject(tmp_path)
    for ref in ["HEAD", None, "HEAD", None]:
        calls, _ = plan(repo, monkeypatch, cache=tmp_path / "cache", reference=ref)
        assert calls == ([(MODULE, SUITE)] if ref is None else [])
    assert not plan(repo, monkeypatch, version=5)[0]
    calls, result = plan(repo, monkeypatch, budget=0)
    assert not calls and {"path": MODULE, "reason": "budget_exhausted"} in result["gaps"]


def test_parameter_identity_defers_to_all_prior_pairs(tmp_path, monkeypatch):
    from test_review_saved_text import API as text_api
    from test_review_saved_text import TABLE as text_table

    extra = {"rates.py": "def net(x): return x\ndef gross(x): return x\n",
             "press.py": text_api, "tests/test_lists.py": text_table}
    for name in ("net", "gross"):
        extra[f"tests/test_{name}.py"] = (
            f"from rates import {name}\ndef test_{name}():\n    assert {name}(2) == 2\n"
        )
    repo = subject(tmp_path, **extra)
    prior, _ = plan(repo, monkeypatch, budget=3)
    assert [p for p, _ in prior] == ["rates.py", "rates.py", "press.py"]
    assert plan(repo, monkeypatch, budget=4)[0] == prior + [(MODULE, SUITE)]


@pytest.mark.parametrize("cap", [1, 15, 16])
def test_parameter_identity_keeps_previous_choices(tmp_path, cap):
    rows = [_row("sell.py", f"price_{i}", 1, "defect", observed="3") for i in range(cap)]
    rows.append(_row("bill.py", "print_bill", 1, "defect", observed="mismatch", rstrip_check=True))
    rows.append(_row("sell.py", "price_ok", 1, "guarded", observed="4"))
    late = _row("stock.py", "available", 1, "defect", expected="True", observed="1", boolean_check=True)
    root, sha = _repo(tmp_path, [*rows, late])
    old = review_packet.blind(str(root), _report(rows, sha), 6)
    new = review_packet.blind(str(root), _report([late, *rows], sha), 6)
    assert new["options"][:len(old["options"])] == old["options"]
    assert len(new["options"]) == len(old["options"]) + (cap < 15)
    example = dict(component="unit.py::scale", line=1, samples=[("scale(1)", "2")])
    assert (review_packet.ballots(dict(old, topics=[example])).items()
            <= review_packet.ballots(dict(new, topics=[example])).items())


def test_parameter_identity_unstable_results_are_unverified(tmp_path, monkeypatch):
    row = dict(name="ready", line=1, expression="assert ready(count) is True", expected="True",
               status="defect", test=SUITE + "::test_priority[1]", test_line=6,
               source="test", edges=[], boolean_check=True)
    outcomes = iter(["False", "1"])
    monkeypatch.setattr(discovery, "_probe", lambda *a, **kw: {
        "examples": [dict(row, observed=next(outcomes))], "gaps": [],
    })
    out, gaps = [], []
    discovery._observe_extra(tmp_path, MODULE, SUITE, {"ready"}, 5, out, gaps, saved_lines=[6], require="boolean_check")
    assert not out and any(g["reason"] == "unstable_observation" for g in gaps)


def test_parameter_identity_does_not_exhaust_earlier_interventions(tmp_path, monkeypatch):
    old = [_row("cash.py", key, 1, "defect", observed="0") for key in ("net", "gross")]
    extra = [_row("shelf.py", "ready", 1, "defect", observed="1", boolean_check=True)] * 64
    requests = []

    def record(*args, request, **kwargs):
        requests.append(request)
        return {"output": []}

    monkeypatch.setattr(discovery, "_isolated", record)
    gaps = []
    assert not discovery._interventions(tmp_path, old + extra, 5, gaps)
    assert requests == [old, old] and not gaps

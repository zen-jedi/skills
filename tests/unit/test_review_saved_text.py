"""Only an observed, replayed comparison earns a spare blind-v6 option."""

import ast

import pytest
from test_review_defect_witnesses import _repo, _report, _row
from test_review_unittest_runner import ballot, plan

from conftest import init_git_repo
from lib import discovery, review_packet
from lib.contract_probe import text_checks

MODULE = "press/__init__.py"
SUITE = "tests/test_samples.py"
API = """def title(text, prefix=""):
    return prefix + text.lower()
"""
TABLE = '''import pytest
import press

def oracle(name):
    with open(name + ".gold") as stream:
        return stream.read()

@pytest.mark.parametrize("name,options", [("red", {}), ("blue", {"prefix": "# "})])
def test_card(name, options):
    with open(name) as source:
        rendered = press.title(source.read(), **options)
    wanted = oracle(name)
    assert rendered.rstrip() == wanted.rstrip()
'''


def subject(tmp_path, api=API, suite=TABLE, **files):
    return init_git_repo(tmp_path / "repo", files={
        MODULE: api, SUITE: suite, "red": "MiXeD", "red.gold": "MiXeD",
        "blue": "Sky", "blue.gold": "# sky   \n", **files,
    })


def test_saved_text_observes_both_receivers_and_preserves_uncertainty(tmp_path):
    p = ballot(subject(tmp_path))
    assert p["selected"] == [MODULE]
    assert [o["status"] for o in p["options"]] == ["defect", "guarded"]
    defect, passing = p["options"]
    assert all(o["test_line"] == 13 and o["line"] == 1 for o in p["options"])
    assert "red" in defect["test"] and "blue" in passing["test"]
    assert "mismatch at index 0" in defect["comparison"] and "Cause unresolved" in defect["comparison"]
    assert "equal after rstrip" in passing["comparison"]
    expanded = review_packet.expand_ballot(p, {"packet": review_packet.packet_id(p), "accept": ["P1", "P2"]})
    assert expanded["findings"][0]["causal_role"] == "unresolved"
    assert not expanded.get("secondary")


def test_saved_text_keeps_prior_file_slots_and_is_blind_only(tmp_path, monkeypatch):
    repo = subject(tmp_path, **{
        "fee.py": "def fee(n): return n\n",
        "tests/test_fee.py": "from fee import fee\ndef test_fee(): assert fee(1) == 1\n",
        "units.py": "def litres(x): return x\n",
        "tests/test_bottles.py": """import pytest
from units import litres
@pytest.mark.parametrize("qty,want", [(1,1)])
def test_bottle(qty,want):
    if want is None:
        pass
    else:
        assert litres(qty) == want
""",
    })
    cache = tmp_path / "inventory"
    before = [("fee.py", "tests/test_fee.py"), ("units.py", "tests/test_bottles.py")]
    assert plan(repo, monkeypatch, budget=2, cache=cache)[0] == before
    assert plan(repo, monkeypatch, budget=3, cache=cache)[0] == before + [(MODULE, SUITE)]
    for params in ({"reference": "HEAD"}, {"version": 5}):
        assert (MODULE, SUITE) not in plan(repo, monkeypatch, budget=8, cache=cache, **params)[0]


@pytest.mark.parametrize("change", [
    "wanted.rstrip() == rendered.rstrip()", "name.rstrip() == wanted.rstrip()",
    "rendered.rstrip() != wanted.rstrip()", "rendered.rstrip('a') == wanted.rstrip()",
    "rendered.rstrip() == wanted.rstrip(); assert False", "rendered.rstrip() == wanted.rstrip() or True",
    "rendered.strip() == wanted.strip()",
])
def test_saved_text_rejects_indirect_comparisons(change):
    suite = TABLE.replace("rendered.rstrip() == wanted.rstrip()", change)
    assert not list(text_checks(ast.parse(suite), suite.splitlines()))


@pytest.mark.parametrize("api,suite", [
    (API, TABLE.replace("return stream.read()", "raise AssertionError('earlier')")),
    (API.replace("return prefix + text.lower()", "raise AssertionError('api')"), TABLE),
    (API, TABLE + "\ndef replace(*args, **kwargs): return 'new'\npress.title = replace\n"),
    (API, TABLE + "\npytestmark = pytest.mark.xfail(strict=True)\n"),
    (API, TABLE + "\npytestmark = pytest.mark.skip\n"),
    (API, TABLE.replace("source.read()", "source.read().strip()")),
    (API, TABLE.replace("wanted = oracle", "rendered = 'changed'\n    wanted = oracle")),
    (API.replace("return prefix + text.lower()", "return Strange(text)") + """
class Strange(str):
    def rstrip(self): return "other"
""", TABLE),
])
def test_saved_text_does_not_credit_a_different_call_or_failure(tmp_path, api, suite):
    p = ballot(subject(tmp_path, api, suite))
    assert not p["options"] and not p["relations"]


def test_saved_text_changed_operand_is_not_confirmed(tmp_path, monkeypatch):
    row = dict(name="render", line=3, expression="call", expected="equality", status="defect",
               observed="mismatch at index 0", test="tests/test_list.py::test_item", test_line=8,
               source="test", edges=[], rstrip_check=True)
    calls = iter(["a", "b"])
    monkeypatch.setattr(discovery, "_probe", lambda *a, **kw: {
        "examples": [dict(row, operand_hashes=[next(calls), "c"])], "gaps": [],
    })
    out, gaps = [], []
    discovery._observe_extra(tmp_path, "render.py", "tests/test_list.py", {"render"}, 5, out, gaps,
                             saved_lines=[6], require="rstrip_check")
    assert not out and any(g["reason"] == "unstable_observation" for g in gaps)


@pytest.mark.parametrize("cap", [1, 16])
def test_saved_text_never_renumbers_earlier_votes(tmp_path, cap):
    rows = [_row("sell.py", f"price_{i}", 1, "defect", observed="3") for i in range(cap)]
    rows.append(_row("sell.py", "price_ok", 1, "guarded", observed="4"))
    late = _row("bill.py", "print_bill", 1, "defect", observed="mismatch", rstrip_check=True)
    root, sha = _repo(tmp_path, [*rows, late])
    old = review_packet.blind(str(root), _report(rows, sha), 6)
    new = review_packet.blind(str(root), _report([late, *rows], sha), 6)
    assert new["options"][:len(old["options"])] == old["options"]
    assert len(new["options"]) == len(old["options"]) + (cap < 16)
    example = dict(component="unit.py::scale", line=1, samples=[("scale(1)", "2")])
    prior = review_packet.ballots(dict(old, topics=[example]))
    added = review_packet.ballots(dict(new, topics=[example]))
    assert prior.items() <= added.items()


def test_saved_text_does_not_consume_the_intervention_budget(tmp_path, monkeypatch):
    rows = [_row("leaf.py", "format_text", 1, "defect", rstrip_check=True)] * 70
    prior = [_row("a.py", "one", 1, "defect"), _row("b.py", "two", 1, "defect")]
    seen = []

    def observe(*args, request, **kwargs):
        seen.append(request)
        return {"output": []}

    monkeypatch.setattr(discovery, "_isolated", observe)
    gaps = []
    assert discovery._interventions(tmp_path, [*prior, *rows], 5, gaps) == []
    assert seen == [prior, prior] and not gaps

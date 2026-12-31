"""A spare blind pair must prove the actual parameter comparison before getting a vote."""

import ast

import pytest
from test_review_defect_witnesses import _repo, _report, _row
from test_review_unittest_runner import ballot, plan

from conftest import init_git_repo
from lib import review_packet
from lib.contract_probe import item_checks

MODULE = "src/stock/amounts.py"
SUITE = "tests/test_examples.py"
API = """def packs(n):
    if n < 0:
        raise ValueError()
    return n // 4
"""
TABLE = '''import pytest
from stock import packs

@pytest.mark.parametrize("units,want,note", [(8, 2, "small"), (11, 2, "odd"), (-1, None, "invalid")])
def test_catalogue(units, want, note):
    """Separate invalid input from successful results."""
    if want is None:
        with pytest.raises(ValueError):
            packs(units)
    else:
        assert packs(units) == want
'''


def subject(tmp_path, source=API, suite=TABLE, **files):
    return init_git_repo(tmp_path / "repo", files={
        MODULE: source, "src/stock/__init__.py": "from .amounts import packs\n", SUITE: suite, **files,
    })


def observed(repo):
    p = ballot(repo)
    return [o for o in p["options"] + p["relations"] if o["component"] == MODULE + "::packs"]


def test_spare_pair_resolves_export_and_skips_exception_branch(tmp_path):
    rows = observed(subject(tmp_path, API.replace("n // 4", "(n + 1) // 4")))
    assert {r["status"] for r in rows} == {"guarded", "defect"}
    assert all(r["test_line"] == 11 and r["line"] == 1 and r["test"] in r["behavior"] for r in rows)
    failed, = [r for r in rows if r["status"] == "defect"]
    assert "odd" in failed["test"] and "returned 3 (expected 2)" in failed["behavior"]


def test_only_blind_v6_uses_the_last_slot(tmp_path, monkeypatch):
    repo = subject(tmp_path)
    for ref in ["HEAD", None, "HEAD", None]:
        calls, _ = plan(repo, monkeypatch, cache=tmp_path / "cache", reference=ref)
        assert calls == ([(MODULE, SUITE)] if ref is None else [])
    assert not plan(repo, monkeypatch, version=5)[0]
    calls, result = plan(repo, monkeypatch, budget=0)
    assert not calls and {"path": MODULE, "reason": "budget_exhausted"} in result["gaps"]


def test_extra_pair_has_first_claim_on_budget(tmp_path, monkeypatch):
    extra = {"rates.py": "def net(x): return x\ndef gross(x): return x\n"}
    for name in ("net", "gross"):
        extra[f"tests/test_{name}.py"] = (
            f"from rates import {name}\ndef test_{name}():\n    assert {name}(2) == 2\n"
        )
    repo = subject(tmp_path, **extra)
    prior, _ = plan(repo, monkeypatch, budget=2)
    assert len(prior) == 2 and all(p == "rates.py" for p, _ in prior)
    assert plan(repo, monkeypatch, budget=3)[0] == prior + [(MODULE, SUITE)]


@pytest.mark.parametrize("binding", [
    "def packs(n): return 99",
    "pytestmark = pytest.mark.xfail(strict=True)",
    "pytestmark = pytest.mark.skip",
])
def test_unverified_item_never_becomes_a_vote(tmp_path, binding):
    assert not observed(subject(tmp_path, suite=TABLE + "\n" + binding + "\n"))


@pytest.mark.parametrize("body", [
    "raise AssertionError('before comparison')",
    "return [n]",
    "return float('nan')",
    "return type('Object', (), {'__eq__': lambda self, value: False})()",
])
def test_untrusted_result_or_failure_inside_api(tmp_path, body):
    assert not observed(subject(tmp_path, API.replace("return n // 4", body)))


@pytest.mark.parametrize("change", [
    "packs(units) == note", "packs(want) == want", "packs(units + 1) == want",
    "packs(units) != want", "abs(packs(units)) == want", "packs(units) == want or True",
    "packs(units) == want; assert False",
])
def test_reject_indirect_and_unrelated_comparison(change):
    suite = TABLE.replace("packs(units) == want", change)
    assert not list(item_checks(ast.parse(suite), suite.splitlines()))


def test_item_bound_to_modified_fixture_value_is_unverified(tmp_path):
    suite = TABLE.replace('("units,want,note",', '("units,want,note", indirect=["units"], argvalues=')
    suite += """
@pytest.fixture
def units(request):
    return 44
"""
    assert not observed(subject(tmp_path, suite=suite))


def test_datetime_comparison_reports_the_actual_wall_time(tmp_path):
    source = """from datetime import datetime
def packs(n):
    return datetime(2001, 2, 3, 4, 0)
"""
    table = TABLE.replace("from stock import packs", "from datetime import datetime\nfrom stock import packs")
    table = table.replace('(8, 2, "small"), (11, 2, "odd")', '(8, datetime(2001, 2, 3, 4, 5), "small")')
    defect, = observed(subject(tmp_path, source, table))
    assert defect["status"] == "defect" and "wall time 2001-02-03T04:05:00" in defect["behavior"]


@pytest.mark.parametrize("status,cap", [("guarded", 28), ("defect", 16)])
def test_new_item_preserves_prior_ballot_including_predicates(tmp_path, status, cap):
    rows = [_row("bill.py", f"cost_{i}", 1, status, observed="4" if status == "guarded" else "3")
            for i in range(cap - 1)]
    observed = "4" if status == "guarded" else "3"
    rows.append(_row("bill.py", "valid", 2, status, observed=observed, predicate_check=True))
    late = _row("bill.py", "packs", 3, status, observed=observed, parameter_check=True)
    root, sha = _repo(tmp_path, rows)
    prior = review_packet.blind(str(root), _report(rows, sha), 6)["options"]
    assert len(prior) == cap
    assert review_packet.blind(str(root), _report([late, *rows], sha), 6)["options"] == prior

def test_verified_pass_never_formats_custom_timezone(tmp_path):
    source = """from datetime import datetime, tzinfo

class Zone(tzinfo):
    def __repr__(self):
        raise RuntimeError("unsafe repr")

zone = Zone()

def packs(n):
    return datetime(2001, 2, 3, 4, 0, tzinfo=zone)
"""
    suite = TABLE.replace("from stock import packs", "from stock.amounts import packs, zone, datetime")
    suite = suite.replace('(8, 2, "small"), (11, 2, "odd")', '(8, datetime(2001, 2, 3, 4, 0, tzinfo=zone), "small")')
    row, = observed(subject(tmp_path, source, suite))
    assert row["status"] == "guarded"


def test_existing_predicates_keep_all_hundred_items(tmp_path):
    source = API + "\ndef ready(n): return True\n"
    suite = TABLE + """
from stock.amounts import ready

@pytest.mark.parametrize("units", [1] * 100)
def test_state(units):
    assert ready(units)
"""
    repo = init_git_repo(tmp_path / "repo", files={
        MODULE: source, "src/stock/__init__.py": "from .amounts import packs\n",
        "tests/test_amounts.py": suite,
    })
    packet = ballot(repo)
    assert [o["component"] for o in packet["options"]] == [MODULE + "::ready"]

"""A second suite for a boolean mode can only spend surplus blind v6 capacity."""

from types import SimpleNamespace

import pytest
from test_review_defect_witnesses import _repo, _report, _row
from test_review_unittest_runner import plan

from conftest import init_git_repo
from lib import discovery, findings, review_packet

API = """def fold(n, *, reverse=False):
    return -n if reverse else n
"""
MODULE = "ledger.py"
FIRST = "tests/test_balance.py"
SECOND = "tests/test_debit.py"
PLAIN = """from unittest import TestCase
from ledger import fold

class Balance(TestCase):
    def test_default(self):
        self.assertEqual(fold(2), 2)
"""
REVERSE = """from unittest import TestCase
from ledger import fold

class Debits(TestCase):
    def test_small(self):
        self.assertEqual(fold(2, reverse=True), -2)
        self.assertEqual(fold(4, reverse=True), -4)
    def test_large(self):
        self.assertEqual(fold(30, reverse=True), -30)
"""


def subject(tmp_path, api=API, first=PLAIN, second=REVERSE, **files):
    return init_git_repo(tmp_path / "repo", files={MODULE: api, FIRST: first, SECOND: second, **files})


def test_switch_pairs_keep_scope_across_cache_hits(tmp_path, monkeypatch):
    repo = subject(tmp_path)
    for ref in ["HEAD", None, "HEAD", None]:
        calls, _ = plan(repo, monkeypatch, budget=8, cache=tmp_path / "cache", reference=ref)
        assert calls == [(MODULE, FIRST)] + ([(MODULE, SECOND)] if ref is None else [])
    assert plan(repo, monkeypatch, version=5, budget=8)[0] == []
    assert plan(repo, monkeypatch, budget=1)[0] == [(MODULE, FIRST)]
    assert plan(repo, monkeypatch, budget=0)[0] == []


@pytest.mark.parametrize(("old", "new"), [
    ("reverse=True", "reverse=1"), ("reverse=True", "reverse=False"),
    ("reverse=True", "**{'reverse': True}"), ("reverse=True", "reverse=bool(1)"),
    ("fold(30", "fold(2"), ("    def test_large(self):\n", ""),
    ("    def test_", "    @staticmethod\n    def test_"),
    ("self.assertEqual(", "pass\n        self.assertEqual("),
    ("self.assertEqual(", "self.assertEqual(\n            "),
])
def test_switch_pairs_require_independent_first_calls(tmp_path, monkeypatch, old, new):
    repo = subject(tmp_path, second=REVERSE.replace(old, new))
    assert plan(repo, monkeypatch, budget=8)[0] == [(MODULE, FIRST)]


@pytest.mark.parametrize("signature", ["n, reverse=0", "n, reverse=False, /", "n, reverse=None", "n, **kwargs"])
def test_switch_pairs_require_a_boolean_keyword_default(tmp_path, monkeypatch, signature):
    repo = subject(tmp_path, api=API.replace("n, *, reverse=False", signature))
    assert plan(repo, monkeypatch, budget=8)[0] == [(MODULE, FIRST)]


def test_switch_pairs_skip_previously_exercised_setting(tmp_path, monkeypatch):
    repo = subject(tmp_path, first=PLAIN.replace("fold(2), 2", "fold(2, reverse=True), -2"))
    assert plan(repo, monkeypatch, budget=8)[0] == [(MODULE, FIRST)]


def test_switch_pairs_yield_to_existing_spare_families(tmp_path, monkeypatch):
    from test_review_saved_text import API as text_api
    from test_review_saved_text import TABLE as text_table

    repo = subject(tmp_path, **{"press.py": text_api, "tests/test_lists.py": text_table})
    prior = plan(repo, monkeypatch, budget=2)[0]
    assert prior == [(MODULE, FIRST), ("press.py", "tests/test_lists.py")]
    assert plan(repo, monkeypatch, budget=3)[0] == prior + [(MODULE, SECOND)]


def test_switch_pairs_choose_one_richer_suite(tmp_path, monkeypatch):
    longer = REVERSE.replace("    def test_large", "        self.assertEqual(fold(9, reverse=True), -9)\n    def test_large")
    repo = subject(tmp_path, **{"tests/test_other.py": longer, "tests/test_z.py": longer})
    assert plan(repo, monkeypatch, budget=8)[0] == [(MODULE, FIRST), (MODULE, "tests/test_other.py")]


@pytest.mark.parametrize(("source", "status"), [
    (API, "guarded"), (API.replace("-n", "n"), "defect"), (API.replace("-n", "int('x')"), None),
])
def test_switch_pairs_keep_only_replayed_entries(tmp_path, source, status):
    root = subject(tmp_path, api=source)
    if not findings._namespace_works(root, 8):
        pytest.skip("requires isolated replay")
    args = SimpleNamespace(repo=root, ref="HEAD", scope="public-api", budget=2, timeout=10,
                           cache_dir=None, paired_tests=True, ballot_version=6)
    report = discovery.discover(args)
    packet = review_packet.blind(root, report, 6)
    added = [o for o in packet["options"] if o.get("switch_check")]
    assert sorted((o["test_line"], o["status"]) for o in added) == ([(6, status), (9, status)] if status else [])
    if status == "defect":
        assert all(o["unittest_failure"] for o in added)
        vote = dict(packet=review_packet.packet_id(packet), accept=list(review_packet.ballots(packet)), gaps=[])
        accepted = review_packet.expand_ballot(packet, vote)
        assert {r["causal_role"] for r in accepted["findings"] if r["status"] == "defect"} == {"unresolved"}


@pytest.mark.parametrize("cap", [1, 14, 16])
def test_switch_pairs_preserve_earlier_votes(tmp_path, cap):
    rows = [_row("sell.py", f"price_{i}", 1, "defect", observed="3") for i in range(cap)]
    rows.append(_row("bill.py", "print_bill", 1, "defect", observed="mismatch", boolean_check=True))
    rows.append(_row("sell.py", "price_ok", 1, "guarded", observed="4"))
    late = _row("stock.py", "available", 1, "defect", expected="2", observed="1", switch_check=True)
    root, sha = _repo(tmp_path, [*rows, late])
    old = review_packet.blind(str(root), _report(rows, sha), 6)
    new = review_packet.blind(str(root), _report([late, *rows], sha), 6)
    assert new["options"][:len(old["options"])] == old["options"]
    assert len(new["options"]) == len(old["options"]) + (cap < 15)
    topic = dict(component="unit.py::scale", line=1, samples=[("scale(1)", "2")])
    assert (review_packet.ballots(dict(old, topics=[topic])).items()
            <= review_packet.ballots(dict(new, topics=[topic])).items())


def test_switch_pairs_do_not_spend_intervention_budget(tmp_path, monkeypatch):
    old = [_row("cash.py", name, 1, "defect", observed="0") for name in ("net", "gross")]
    additional = [_row("new.py", "accepted", 1, "defect", observed="1", switch_check=True)] * 64
    requests = []

    def record(*args, request, **kwargs):
        requests.append(request)
        return {"output": []}

    monkeypatch.setattr(discovery, "_isolated", record)
    gaps = []
    assert not discovery._interventions(tmp_path, old + additional, 5, gaps)
    assert requests == [old, old] and not gaps

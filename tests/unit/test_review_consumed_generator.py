"""Only a fully consumed generator and a standard list comparison can supply evidence."""

import ast
from types import SimpleNamespace

import pytest
from test_review_defect_witnesses import _repo, _report, _row

from conftest import init_git_repo
from lib import discovery, findings, review_packet
from lib.contract_probe import empty_generator_checks

API = """def entries(n):
    yield from range(n)
"""
TEST = """import unittest
from indexer import entries

class Catalogue(unittest.TestCase):
    def test_missing(self):
        self.assertEqual([], list(entries(2)))
"""


def review(tmp_path, *, api=API, suite=TEST, reference=None):
    root = init_git_repo(tmp_path / "repo", files={"indexer.py": api, "tests/test_indexer.py": suite})
    if not findings._namespace_works(root, 8):
        pytest.skip("requires isolated replay")
    args = SimpleNamespace(repo=root, ref="HEAD", scope="public-api", budget=1, timeout=10,
                           cache_dir=None, paired_tests=True, ballot_version=6,
                           preserve_behavior_from=reference, reference_entries={})
    return review_packet.blind(root, discovery.discover(args), 6)


@pytest.mark.parametrize("check", [
    "self.assertEqual([0], list(entries(2)))",
    "self.assertEqual([], list(entries(2)), 'why')",
    "self.assertEqual([], list(entries(n=2)))",
    "self.assertEqual([], list(entries(True)))",
    "self.assertEqual([], list(entries(1 + 1)))",
    "self.assertEqual([], list(entries(2))[:1])",
    "self.assertEqual([], sorted(entries(2)))",
    "self.assertEqual([], list(entries(2))); pass",
    "self.assertEqual([], list(indexer.entries(2)))",
    "self.assertEqual([], list(entries(\n            2)))",
])
def test_consumed_generator_rejects_other_comparisons(check):
    text = TEST.replace("self.assertEqual([], list(entries(2)))", check)
    assert not list(empty_generator_checks(ast.parse(text), text.splitlines()))


@pytest.mark.parametrize(("size", "status"), [(0, "guarded"), (2, "defect")])
def test_consumed_generator_observes_exhaustion_and_comparison(tmp_path, size, status):
    p = review(tmp_path, suite=TEST.replace("entries(2)", f"entries({size})"))
    entry, = p["options"]
    assert entry["component"] == "indexer.py::entries"
    assert entry["generator_check"] and entry["test_line"] == 6 and entry["status"] == status
    if status == "defect":
        assert "collected [0, 1] after exhaustion" in entry["comparison"]
        vote = dict(packet=review_packet.packet_id(p), accept=["P1"], gaps=[])
        defect, = review_packet.expand_ballot(p, vote)["findings"]
        assert defect["causal_role"] == "unresolved"


@pytest.mark.parametrize("body", [
    "yield n; raise AssertionError('in generator')", "return [n]", "yield from range(9)", "yield None",
    "yield object()", "yield 'x' * 200",
])
def test_consumed_generator_no_completion_or_no_bounded_literal(tmp_path, body):
    p = review(tmp_path, api=API.replace("yield from range(n)", body))
    assert not any(o.get("generator_check") for o in p["options"])


@pytest.mark.parametrize("change", [
    "\ndef entries(n): yield 3\n",
    "\nlist = lambda seq: [next(seq)]\n",
    "\n    def assertEqual(self, a, b): raise AssertionError\n",
    "\n    def assertListEqual(self, a, b, msg=None): raise AssertionError\n",
])
def test_consumed_generator_checks_binding_and_comparator(tmp_path, change):
    assert not review(tmp_path, suite=TEST + change)["options"]


def test_consumed_generator_only_if_no_other_item_runs(tmp_path):
    api = API + "\ndef present(x): return x\n"
    suite = TEST + "\nfrom indexer import present\ndef test_present():\n    assert present(1) == 1\n"
    assert [o["component"] for o in review(tmp_path, api=api, suite=suite)["options"]] == ["indexer.py::present"]


def test_consumed_generator_preserves_ballots_and_interventions(tmp_path, monkeypatch):
    old = [_row("bill.py", name, 1, "defect", observed="2") for name in ("net", "gross")]
    late = _row("stock.py", "products", 1, "defect", expected="[]", observed="[1]", generator_check=True)
    root, sha = _repo(tmp_path, [*old, late])
    tip = dict(component="unit.py::scale", line=1, samples=[("scale(1)", "2")])

    def votes(rows):
        return review_packet.ballots(dict(review_packet.blind(str(root), _report(rows, sha), 6), topics=[tip]))

    assert votes(old).items() <= votes([late, *old]).items()
    requests = []

    def record(*args, request, **kwargs):
        requests.append(request)
        return {"output": []}

    monkeypatch.setattr(discovery, "_isolated", record)
    gaps = []
    assert not discovery._interventions(tmp_path, old + [late] * 64, 5, gaps)
    assert requests == [old, old] and not gaps

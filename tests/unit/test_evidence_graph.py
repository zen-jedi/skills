"""Cross-check structural invalidation independently of the controller's dirty-set walk."""

import copy
import itertools
import json
import sys
from dataclasses import replace

import pytest
from test_project_spec_diff import contract

from conftest import REPO_ROOT
from lib import project_spec

sys.path.insert(0, str(REPO_ROOT / "tests/scenarios"))

from evidence_graph import shadow, wave_keys
from reference_checks import Snapshot


def _sample(spec):
    # Distinct opaque stand-ins for actual result hashes. Signed replay is exercised separately.
    return Snapshot(json.dumps(spec).encode(), "context", tuple((c["id"], c["id"]) for c in spec["claims"]))


def _graphs():
    # All 64 DAGs compatible with this order, including diamonds and disconnected waves.
    edges = list(itertools.combinations(range(4), 2))
    for mask in range(1 << len(edges)):
        spec = contract()
        for wave in spec["waves"]:
            wave["depends_on"] = []
        for i, (a, b) in enumerate(edges):
            if mask & (1 << i):
                spec["waves"][b]["depends_on"].append(spec["waves"][a]["id"])
        yield spec


def test_dependency_keys_against_every_pair_of_ordered_four_wave_graphs():
    graphs = [(s, wave_keys(s)) for s in _graphs()]
    assert len(graphs) == 64
    for (old, before), (new, after) in itertools.product(graphs, repeat=2):
        expected = sorted(k for k in before if before[k] != after[k])
        observed = project_spec._impact(old, new, "old", "new")
        assert observed["affected_waves"] == expected
        assert sorted(c["wave"] for c in observed["checks"]) == expected


@pytest.mark.parametrize("change", ["claim", "move", "global", "remove", "bytes", "approval", "unchanged"])
def test_shadow_uses_both_graphs_and_keeps_whole_receipt_binding(change):
    old = contract()
    old["claims"].append(dict(old["claims"][0], id="other"))
    new = copy.deepcopy(old)
    if change == "claim":
        new["claims"][0]["positive"][0]["value"] = True
    elif change == "move":
        new["claims"][-1]["wave"] = "side"
    elif change == "global":
        new["assumptions"].append("Changed")
    elif change == "remove":
        new["waves"].pop()
        new["claims"].pop(-2)
    elif change == "approval":
        new["approval_tag"] = "owner/other"
    previous, fresh = _sample(old), _sample(new)
    if change == "bytes":
        fresh = replace(fresh, spec=fresh.spec + b"\n")
    report = shadow(previous, fresh)
    impact = project_spec._impact(old, new, "old", "old" if change == "unchanged" else "new")
    assert report["affected_waves"] == impact["affected_waves"]
    assert report["unchanged_claims"] == sorted({c["id"] for c in new["claims"]} - set(impact["affected_claims"]))
    assert report["spec_bytes_changed"] == bool(impact["stale_evidence"])
    assert report["fresh_checks"] == len(new["claims"])
    assert report["informational_only"] is True and report["reuse_permitted"] is False
    assert bool(report["same_bindings_and_result"]) == (change == "unchanged")
    if change == "claim":
        assert report["unchanged_claims"] == report["matching_results"] == ["side"]


def test_never_fill_missing_or_disagreeing_fresh_evidence():
    first = _sample(contract())
    for results in ((), first.results[1:], first.results * 2):
        with pytest.raises(ValueError, match="incomplete"):
            shadow(first, replace(first, results=results))
    damaged = (("c", "different"), *first.results[1:])
    with pytest.raises(ValueError, match="disagrees"):
        shadow(first, replace(first, results=damaged))
    changed = shadow(first, replace(first, context="different", results=damaged))
    assert changed["same_bindings_and_result"] == []
    assert changed["context_changed"] and "c" not in changed["matching_results"]


@pytest.mark.parametrize("defect", ["cycle", "dangling", "duplicate", "empty"])
def test_malformed_graph_cannot_produce_candidates(defect):
    spec = contract()
    if defect == "cycle":
        spec["waves"][0]["depends_on"] = ["last"]
    elif defect == "dangling":
        spec["waves"][0]["depends_on"] = ["unknown"]
    elif defect == "duplicate":
        spec["claims"] *= 2
    else:
        spec["claims"] = []
    with pytest.raises(ValueError):
        wave_keys(spec)

"""Offline dependency experiment. Both sides must already have fresh evidence."""

from __future__ import annotations

import json
from graphlib import TopologicalSorter

from reference_checks import Snapshot, digest


def wave_keys(spec):
    """Compute each declared subgraph from scratch, without reading a spec-diff.

    The caller supplies a validated project spec. The approval tag and serialization
    bind the whole receipt separately. No per-file independence is inferred from paths.
    """
    definitions = {w["id"]: w for w in spec["waves"]}
    if not definitions or len(definitions) != len(spec["waves"]):
        raise ValueError("missing or duplicate waves")
    local = {w: {} for w in definitions}
    seen = set()
    for claim in spec["claims"]:
        key = claim["id"]
        if key in seen or claim["wave"] not in local:
            raise ValueError("invalid claim ownership")
        seen.add(key)
        local[claim["wave"]][key] = claim
    deps = {w: definition["depends_on"] for w, definition in definitions.items()}
    shared = {k: v for k, v in spec.items() if k not in {"claims", "waves", "approval_tag"}}
    keys = {}
    for wave in TopologicalSorter(deps).static_order():
        if not local.get(wave):
            raise ValueError("missing wave or obligations")
        upstream = {parent: keys[parent] for parent in deps[wave]}
        keys[wave] = digest([shared, definitions[wave], local[wave], upstream])
    return keys


def _index(snapshot):
    spec = json.loads(snapshot.spec)
    keys = wave_keys(spec)
    owners = {c["id"]: c["wave"] for c in spec["claims"]}
    results = dict(snapshot.results)
    if owners.keys() != results.keys() or len(results) != len(snapshot.results):
        raise ValueError("incomplete evidence")
    return keys, owners, results


def shadow(previous: Snapshot, fresh: Snapshot):
    """Measure matches against a complete replay. Never fill holes from the old side."""
    old, _, prior = _index(previous)
    new, owners, current = _index(fresh)
    stable = {wave for wave in new if new[wave] == old.get(wave)}
    candidates = {k for k, owner in owners.items() if owner in stable}
    matches = {k for k in candidates if prior[k] == current[k]}
    context_changed = previous.context != fresh.context
    spec_changed = previous.spec != fresh.spec
    if not context_changed and matches != candidates:
        raise ValueError("stable dependency disagrees with fresh evidence")
    return {
        "informational_only": True, "reuse_permitted": False,
        "affected_waves": sorted((old.keys() | new.keys()) - stable),
        "unchanged_claims": sorted(candidates),
        "matching_results": sorted(matches),
        "context_changed": context_changed,
        "spec_bytes_changed": spec_changed,
        "same_bindings_and_result": [] if context_changed or spec_changed else sorted(matches),
        "fresh_checks": len(current),
    }

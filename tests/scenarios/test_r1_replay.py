"""Recount the preregistered replay comparison without Git, live services or subject code."""

import hashlib
import json
from collections import Counter
from datetime import datetime
from itertools import product
from pathlib import Path

DATA = Path(__file__).with_name("results") / "r1_replay_20261227"
PLAN = json.loads((DATA / "plan.json").read_bytes())
FRESH = ("before", "after", "reference")
HISTORY = ("history_after", "history_reference")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def rows(name, root=DATA):
    return [json.loads(line) for line in (root / (name + ".jsonl")).read_bytes().splitlines()]


def test_publication_and_paired_order():
    raw = (DATA / "registration.json").read_bytes()
    assert digest(raw) == "0e075c23296ddf050c6d49947c26bfedb7fc7fcd7e9478a06de322ee98c646e0"
    reg = json.loads(raw)
    sha = digest((DATA / "plan.json").read_bytes())
    assert reg["plan_sha256"] == sha
    assert set(PLAN["corpus"]).isdisjoint(PLAN["history"])
    assert digest((DATA.parent / "r1_general_20261227" / "plan.json").read_bytes()) == PLAN["prior_plan"]
    fresh = product(FRESH, PLAN["corpus"], ("fault", "control"), (672137, 672151))
    historical = product(HISTORY, PLAN["history"], ("fault", "clean"), (271933,))
    assert Counter(map(tuple, PLAN["order"][:72])) == Counter(fresh)
    assert Counter(map(tuple, PLAN["order"][72:])) == Counter(historical)
    check_bindings(DATA, PLAN, reg, "bench/r1-replay.json")


def check_bindings(root, plan, reg, path):
    bindings = {}
    for cell in rows("cells", root):
        route = cell.pop("route")
        assert cell["sha"] == plan["engines"][route]
        assert cell["corpus"] == [{"path": path, "sha256": reg["plan_sha256"]}]
        cell["corpus"] = [[path, reg["plan_sha256"]]]
        binding = {"schema": "lcb-preregistration-v1", "cells": [cell]}
        bindings[route] = digest(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode())
    assert reg["registration_digests"] == bindings


def test_single_edits_and_neutral_controls():
    for c in PLAN["corpus"].values():
        first, second = c["functions"]
        clean, one, two, joint, neutral = c["oracle"]
        assert clean == neutral == [v for f in (first, second) for v in (f["expected"], f["control"])]
        assert one == [first["observed"], *clean[1:]] != clean
        assert two == [*clean[:2], second["observed"], clean[3]] != clean
        assert joint == one[:2] + two[2:]
        assert len({s["tree"] for s in c["snapshots"].values()}) == 3


def test_claims_and_denominators():
    check_receipts(DATA, PLAN, "2026-12-27T07:09:27+05:00", 60, 96, 24)


def check_receipts(root, plan, published, packet_count, slots, denominator, *, expected_unknown=None):
    unknown = {}
    votes = rows("votes", root)
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", root)}
    assert len(packets) == packet_count
    assert len({r["response_id"] for r in votes}) == len(votes) == slots
    assert len({r["system"] for r in votes}) == 1
    previous = datetime.fromisoformat(published)
    for i, (v, order) in enumerate(zip(votes, plan["order"], strict=True), 1):
        assert i == v["slot"] and order == [v[k] for k in ("arm", "name", "mode", "seed")]
        arm, name, mode, _ = order
        c = plan["history" if arm in HISTORY else "corpus"][name]
        p = packets[arm, name, mode]
        assert p["sha"] == c["snapshots"][mode]["sha"]
        assert p["preservation_sha"] == (c["snapshots"]["clean"]["sha"] if arm.endswith("reference") else None)
        assert p["packet"] == v["packet_sha256"] and len(p["selected"]) <= 8
        assert v["issue"] is None and not v["timed_out"]
        assert datetime.fromisoformat(v["at"]) > previous
        previous = datetime.fromisoformat(v["at"])
        assert v["cpu"] < 75 and v["memory"] < 80 and v["kv"] < 0.1 and v["running"] <= 1
        assert v["preemptions"] == v["tools"] == v["waiting"] == 0
        assert v["tokens"] == v["prompt_tokens"] + v["completion_tokens"]
        assert v["completion_tokens"] <= 2048 and digest(v["answer"].encode()) == v["reply_sha256"]
        answer = json.loads(v["answer"])
        assert answer["packet"] == p["packet_id"]
        accepted = set(answer["accept"])
        if "PUBLIC" in accepted:
            accepted.remove("PUBLIC")
            accepted.update(k for k in p["ballot"] if k.startswith("P") and k not in answer["omit"])
        # An unknown v6 ID is a gap. Keep independent literal votes and
        # require every such exception to be identified in the dataset.
        invalid = accepted - p["ballot"].keys()
        if invalid:
            unknown[i] = invalid
            assert v["gaps"] == len(answer["gaps"]) + len(invalid)
            accepted -= invalid
        spans = {r["component"]: r["span"] for r in c["functions"]}
        expected = set(spans) if mode == "fault" else set()
        claims, confirmed = set(), set()
        for key in accepted:
            component, line, status = p["ballot"][key]
            if status == "defect":
                claims.add(component)
                if component in expected and spans[component][0] <= line <= spans[component][1]:
                    confirmed.add(component)
        assert v["secondary"] == v["extras"] == len(v["false_merges"]) == 0
        assert v["claimed"] == sorted(claims) and v["confirmed"] == sorted(confirmed)
        assert v["missed"] == sorted(expected - confirmed)
        assert (v["hits"], v["seeded"]) == (len(confirmed), len(expected))
    assert unknown == (expected_unknown or {})
    for gate in rows("gates", root):
        local = [v for v in votes if v["arm"] == gate["route"]]
        assert len(local) == gate["expected_attempts"] == gate["attempts"]
        assert sum(v["seeded"] for v in local) == gate["denominator"] == denominator
        n = sum(len(v["claimed"]) for v in local)
        hits = sum(v["hits"] for v in local)
        assert not gate["gate_verdict"]
        assert gate["scores"]["recall"] == hits / denominator
        assert gate["scores"].get("precision") == (hits / n if n else None)


def test_historical_recovery_and_independent_attribution():
    original, missing = set(), set()
    old = DATA.parent / "r1_general_20261227"
    packets = {
        p["name"]: p for p in rows("packets", old) if p["arm"] == "blind" and p["mode"] == "fault"
    }
    for name, project in PLAN["history"].items():
        packet = packets[name]
        assert packet["selected"] == project["prior_selected"]
        assert packet["sha"] == project["snapshots"]["fault"]["sha"]
        prior = [
            v["confirmed"] for v in rows("votes", old) if v["packet_sha256"] == packet["packet"]
        ]
        assert prior == [project["original"]] * 2
        in_file = {
            r["component"] for r in project["functions"]
            if r["component"].split("::")[0] in project["prior_selected"]
        }
        assert in_file - set(project["original"]) == set(project["missed_in_selected"])
        original.update(project["original"])
        missing.update(project["missed_in_selected"])
    assert len(original) == 6 and len(missing) == 13 and not original & missing
    found = {}
    for arm in FRESH + HISTORY:
        votes = [v for v in rows("votes") if v["arm"] == arm]
        assert all(v["claimed"] == v["confirmed"] for v in votes)
        by_seed = [
            {c for v in votes if v["seed"] == seed for c in v["confirmed"]}
            for seed in {v["seed"] for v in votes}
        ]
        assert all(items == by_seed[0] for items in by_seed)
        found[arm] = by_seed[0]
    assert found["history_after"] == original | {
        "markdown/extensions/toc.py::unique", "pygments/util.py::get_choice_opt"
    }
    assert found["history_reference"] == original | missing
    assert not found["before"] and not found["after"] and len(found["reference"]) == 6

    evidence = json.loads((DATA / "attribution.json").read_bytes())
    observed = {"history_reference": set(), "reference": set()}
    for row in evidence:
        group = observed[row["arm"]]
        assert row["component"] not in group
        group.add(row["component"])
        values = row["outcomes"]
        base, single, without, joint = [values[k] for k in ("base", "single", "without", "joint")]
        assert base != joint and row["witness"]
        if row["component"].endswith("::wcswidth"):
            assert row["result"] == "secondary" and base == single and joint == without
        else:
            assert row["result"] == "direct" and base == without and joint == single
    assert observed == {"history_reference": missing, "reference": found["reference"]}


def test_separate_direct_test_panel():
    root = DATA / "direct"
    raw = (root / "registration.json").read_bytes()
    assert digest(raw) == "bb64cd8cbe1a86f3cc8627a707de743dcdc823a811a8ce82f2716f9168c45fef"
    reg = json.loads(raw)
    assert digest((root / "plan.json").read_bytes()) == reg["plan_sha256"]
    plan = json.loads((root / "plan.json").read_bytes())
    check_bindings(root, plan, reg, "bench/r1-direct.json")
    assert set(plan["corpus"]).isdisjoint(PLAN["corpus"] | PLAN["history"])
    assert plan["client"] == PLAN["client"]
    assert plan["engines"] == {k: PLAN["engines"][k] for k in FRESH[:2]}
    pairs = product(FRESH[:2], plan["corpus"], ("fault", "clean"), (683143, 683159))
    assert Counter(map(tuple, plan["order"])) == Counter(pairs)
    for c in plan["corpus"].values():
        tests = [r["test"] for r in c["functions"]]
        assert c["failed_tests"] == [[], *([t] for t in tests), tests]
    check_receipts(root, plan, "2026-12-27T07:18:09+05:00", 12, 24, 10)
    check = json.loads((root / "countercheck.json").read_bytes())
    assert check["intervention"] == "src/werkzeug/urls.py::uri_to_iri"
    assert check["exit_codes"] == {"base": 0, "single": 1, "without": 0, "joint": 1}
    packets = rows("packets", root)
    for arm in FRESH[:2]:
        selected = {
            row["component"] for packet in packets if packet["arm"] == arm and packet["mode"] == "fault"
            for row in plan["corpus"][packet["name"]]["functions"]
            if row["component"].split("::")[0] in packet["selected"]
        }
        assert len(selected) == 3
        werkzeug, = [p for p in packets if (p["arm"], p["name"], p["mode"]) == (arm, "werkzeug", "fault")]
        assert any(
            d["test"] == check["test"] and d["component"] == "src/werkzeug/urls.py::iri_to_uri"
            for d in werkzeug["defects"]
        )
        for seed in (683143, 683159):
            group = [v for v in rows("votes", root) if v["arm"] == arm and v["seed"] == seed]
            assert all(not v["claimed"] for v in group if v["mode"] == "clean")
            hits = {c for v in group for c in v["confirmed"]}
            assert hits == (selected if arm == "after" else {"src/werkzeug/urls.py::uri_to_iri"})
            assert {c for v in group for c in v["claimed"]} - hits == {
                "src/werkzeug/urls.py::iri_to_uri", "src/werkzeug/routing/map.py::MapAdapter.match"
            }


BLIND = DATA.parent / "r1_blind_checks_20261227"


def test_single_snapshot_selection_protocol():
    raw = (BLIND / "registration.json").read_bytes()
    assert digest(raw) == "66ccd92c842ab36b803b0d004b5c8cca86d3365fe2a1f5f874d763fdc34fbe41"
    reg = json.loads(raw)
    plan = json.loads((BLIND / "plan.json").read_bytes())
    assert reg["plan_sha256"] == digest((BLIND / "plan.json").read_bytes())
    check_bindings(BLIND, plan, reg, "bench/r1-blind-checks.json")
    prior = json.loads((DATA / "direct" / "plan.json").read_bytes())
    assert set(plan["corpus"]).isdisjoint(PLAN["corpus"] | PLAN["history"] | prior["corpus"])
    assert plan["client"] == PLAN["client"]
    assert len(plan["corpus"]) == 7
    assert sum(len(c["functions"]) for c in plan["corpus"].values()) == 10
    assert set(plan["exclusions"]) == {"marshmallow::get_value", "requests::unquote_header_value"}
    expected = product(FRESH[:2], plan["corpus"], ("fault", "clean"), (791759, 791801))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
    for c in plan["corpus"].values():
        tests = [r["test"] for r in c["functions"]]
        assert c["failed_tests"] == [[], *([t] for t in tests), tests]
        assert c["snapshots"]["clean"]["tree"] != c["snapshots"]["fault"]["tree"]
    check_receipts(BLIND, plan, "2026-12-27T12:06:31+05:00", 28, 56, 20, expected_unknown={53: {"28"}})


def test_single_snapshot_funnel():
    plan = json.loads((BLIND / "plan.json").read_bytes())
    votes = rows("votes", BLIND)
    packets = rows("packets", BLIND)
    counts = {}
    for arm in FRESH[:2]:
        runs = [v for v in votes if v["arm"] == arm]
        ranks, offered = {}, set()
        for p in packets:
            assert p["preservation_sha"] is None
            if p["arm"] != arm or p["mode"] != "fault":
                continue
            functions = plan["corpus"][p["name"]]["functions"]
            for f in functions:
                key = f["component"]
                file = key.split("::")[0]
                if file in p["selected"]:
                    ranks[key] = p["selected"].index(file) + 1
                if any(c == key and s == "defect" and f["span"][0] <= line <= f["span"][1]
                       for c, line, s in p["ballot"].values()):
                    offered.add(key)
        assert offered <= ranks.keys()
        by_seed = []
        for seed in (791759, 791801):
            group = [v for v in runs if v["seed"] == seed]
            found = {c for v in group for c in v["confirmed"]}
            assert found <= offered
            errors = [len(set(v["claimed"]) - set(v["confirmed"])) for v in group]
            by_seed.append((len(found), sum(errors)))
        coverage = [sum(rank <= limit for rank in ranks.values()) for limit in (1, 2, 4, 8)]
        counts[arm] = (coverage, len(offered), by_seed, sum(v["tokens"] for v in runs))
    assert counts == {
        "before": ([4, 4, 7, 9], 6, [(6, 4), (6, 5)], 61637),
        "after": ([5, 7, 8, 10], 7, [(7, 5), (7, 5)], 61624),
    }
    for seed in (791759, 791801):
        pair = {}
        for arm in FRESH[:2]:
            group = [v for v in votes if v["seed"] == seed and v["arm"] == arm]
            pair[arm] = {component for v in group for component in v["confirmed"]}
            assert sum(len(v["claimed"]) for v in group if v["mode"] == "clean") == 2
            assert sum(v["controls_ok"] for v in group) == (7 if arm == "before" else 9)
        assert pair["after"] == pair["before"] | {"faker/decode/__init__.py::unidecode"}
    checks = json.loads((BLIND / "countercheck.json").read_bytes())
    wrapper, = [c for c in checks if c["name"] == "markupsafe"]
    assert wrapper["component"] == "src/markupsafe/__init__.py::escape_silent"
    assert wrapper["base"] == "pass" and wrapper["joint"] == "fail"
    assert wrapper["singles"] == {"src/markupsafe/__init__.py::escape": "fail"}

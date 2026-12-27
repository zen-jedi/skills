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


UNIT = DATA.parent / "r1_unittest_20261227"


FINAL_UNIT = DATA.parent / "r1_unittest_contract_20261227"


def _unit_registration(root, published_digest, filename, seeds, split):

    reg = json.loads((root / "registration.json").read_bytes())
    assert digest((root / "registration.json").read_bytes()) == published_digest
    raw = (root / "plan.json").read_bytes()
    assert reg["plan_sha256"] == digest(raw)
    plan = json.loads(raw)
    check_bindings(root, plan, reg, filename)
    old = json.loads((BLIND / "plan.json").read_bytes())
    assert plan["history"] == {k: old["corpus"][k] for k in ("distlib", "markupsafe")}
    assert set(plan["corpus"]).isdisjoint(old["corpus"])
    assert plan["client"]["ponytail"] is False and plan["client"]["tools"] == 0
    for prefix, panel, slots in (("", "corpus", slice(split)), ("history_", "history", slice(split, None))):
        routes = [prefix + k for k in ("before", "after")]
        expected = product(routes, plan[panel], ("fault", "clean"), seeds)
        assert Counter(map(tuple, plan["order"][slots])) == Counter(expected)
        for case in plan[panel].values():
            tests = [r["test"] for r in case["functions"]]
            assert case["failed_tests"] == [[], *([t] for t in tests), tests]
            assert case["snapshots"]["clean"]["tree"] != case["snapshots"]["fault"]["tree"]
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
    for c in plan["counterchecks"].values():
        assert not c["checks"]["clean"]
        assert set(c["checks"]["fault"]) == {c["cause"], c["symptom"]}


def _unit_votes(packet, vote):
    ballot = packet["ballot"]
    answer = json.loads(vote["answer"])
    assert answer["packet"] == packet["packet_id"]
    selected, omitted = set(answer["accept"]), set(answer.get("omit", []))
    if "PUBLIC" in selected and omitted <= ballot.keys():
        selected.update(k for k in ballot if k.startswith("P"))
    selected = selected.intersection(ballot) - omitted
    symptoms = []
    for proof in packet["interventions"]:
        child, parent = proof["symptom"], proof["cause"]
        assert proof["replays"] == 2 and proof["method"] == "text-subclass"
        assert proof["control_call"] != proof["call"] and proof["control_before"] != proof["control_after"]
        assert proof["observed"] == proof["caller_before"] != proof["caller_after"] == proof["substitute"]
        assert ballot[child][2] == ballot[parent][2] == "defect"
        if {child, parent} <= selected:
            selected.remove(child)
            symptoms.append(dict(component=ballot[child][0], cause=ballot[parent][0], evidence=proof))
    assert vote["symptoms"] == symptoms and vote["secondary"] == len(symptoms)
    return [ballot[key] for key in selected]


def _panel_accounting(root, published, slots, denominator, *, packets_expected=None, history_total=6):
    plan = json.loads((root / "plan.json").read_bytes())
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", root)}
    votes = rows("votes", root)
    assert len(packets) == (slots // 2 if packets_expected is None else packets_expected)
    assert len({v["response_id"] for v in votes}) == len(votes) == slots
    previous = datetime.fromisoformat(published)
    for i, (order, v) in enumerate(zip(plan["order"], votes, strict=True), 1):
        assert v["slot"] == i and [v[k] for k in ("arm", "name", "mode", "seed")] == order
        arm, name, mode, _ = order
        p = packets[arm, name, mode]
        c = plan["history" if arm.startswith("history_") else "corpus"][name]
        assert p["sha"] == c["snapshots"][mode]["sha"]
        assert p["preservation_sha"] == (c["snapshots"]["clean"]["sha"] if arm.endswith("_reference") else None)
        assert p["packet"] == v["packet_sha256"] and len(p["selected"]) <= 8
        assert v["issue"] is None and v["extras"] == v["tools"] == v["waiting"] == v["preemptions"] == 0
        assert v["cpu"] < 75 and v["memory"] < 80 and v["available_mib"] > 8192 and v["kv"] < 0.1 and v["running"] <= 1
        assert datetime.fromisoformat(v["at"]) > previous
        previous = datetime.fromisoformat(v["at"])
        assert v["tokens"] == v["prompt_tokens"] + v["completion_tokens"] and v["completion_tokens"] <= 2048
        assert digest(v["answer"].encode()) == v["reply_sha256"]
        targets = {r["component"]: r["span"] for r in c["functions"]}
        selected = _unit_votes(p, v)
        defects = [(n, line) for n, line, state in selected if state == "defect"]
        truth = targets if mode == "fault" else {}
        hits = {n for n, line in defects if n in truth and truth[n][0] <= line <= truth[n][1]}
        guards = {n for n, _, state in selected if state == "guarded" and n in targets and mode in ("clean", "control")}
        assert sorted({n for n, _ in defects}) == v["claimed"] and sorted(hits) == v["confirmed"]
        assert sorted(truth.keys() - hits) == v["missed"] and sorted(guards) == v["guarded"]
        assert (len(hits), len(truth), len(guards)) == (v["hits"], v["seeded"], v["controls_ok"])
        assert [s["component"] for s in v["symptoms"] if s["component"] in truth] == v["false_merges"] == []
    for gate in rows("gates", root):
        arm = gate["route"]
        turns = [v for v in votes if v["arm"] == arm]
        assert gate["attempts"] == len(turns) == gate["expected_attempts"]
        total = sum(v["seeded"] for v in turns)
        assert gate["denominator"] == total == (history_total if arm.startswith("history_") else denominator)
        hits = sum(v["hits"] for v in turns)
        claims = sum(len(v["claimed"]) for v in turns)
        assert gate["scores"]["recall"] == hits / total
        if claims:
            assert gate["scores"]["precision"] == hits / claims
        else:
            assert "precision" not in gate["scores"]


def test_unittest_and_text_panel_decisions():
    votes = rows("votes", UNIT)
    for seed in (982037, 982061):
        def results(arm, field, seed=seed):
            return {
                (v["name"], name)
                for v in votes if v["arm"] == arm and v["seed"] == seed
                for name in v[field]
            }

        old, new = (results(arm, "confirmed") for arm in ("before", "after"))
        assert old < new and (len(old), len(new)) == (2, 10)
        assert {name.split("::")[-1] for _, name in old} == {"cover", "beacon"}
        assert results("after", "claimed") == new
        assert len(results("before", "claimed") - old) == 2
        misses = {name.split("::")[-1] for _, name in results("after", "missed")}
        assert misses == {"ilen", "stamp" if seed == 982037 else "first"}
    assert votes[8]["request_sha256"] == votes[9]["request_sha256"]
    assert votes[8]["confirmed"] != votes[9]["confirmed"]

    cases = [v for v in votes if v["arm"] == "history_after" and v["mode"] == "fault"]
    assert sum(v["hits"] for v in cases) == sum(v["secondary"] for v in cases) == 2
    assert all(v["gaps"] == 3 and not v["claimed"] for v in cases if v["name"] == "distlib")


def test_unittest_and_text_panel_registration():
    _unit_registration(
        UNIT, "ece7629e688a4cae12b1ef32b9d146b67302c28266ead6dbf613430899e907b8",
        "bench/r1-unittest.json", (982037, 982061), 56,
    )
    _panel_accounting(UNIT, "2026-12-27T13:39:13+05:00", 72, 24)


def test_executable_unittest_followup():
    _unit_registration(
        FINAL_UNIT, "31c88b9ccb995ffc13f0c413f2e55b8735455f74bb6774edb086fe2e40664ba9",
        "bench/r1-unittest-contract.json", (300017, 300043), 32,
    )
    _panel_accounting(FINAL_UNIT, "2026-12-27T14:02:17+05:00", 48, 16)
    plan = json.loads((FINAL_UNIT / "plan.json").read_bytes())
    earlier = json.loads((UNIT / "plan.json").read_bytes())
    assert plan["prior_registration"] == digest((UNIT / "registration.json").read_bytes())
    assert plan["history"] == earlier["history"]
    assert plan["corpus"].keys().isdisjoint(earlier["corpus"])
    assert plan["engines"]["before"] == earlier["engines"]["before"]
    assert plan["client"] == earlier["client"]
    votes = rows("votes", FINAL_UNIT)
    for arm, hits, symptoms in (
        ("before", 2, 0), ("after", 16, 0), ("history_before", 0, 0), ("history_after", 6, 2),
    ):
        group = [v for v in votes if v["arm"] == arm]
        assert sum(v["hits"] for v in group) == hits
        assert sum(v["secondary"] for v in group) == symptoms
        if arm.endswith("after"):
            assert all(v["confirmed"] == v["claimed"] and not v["missed"] for v in group)
    for v in votes:
        if v["arm"] != "history_after" or v["mode"] != "fault":
            continue
        if v["name"] == "distlib":
            assert {k.split("::")[-1] for k in v["confirmed"]} == {"ensure_slash", "path_to_cache_dir"}
        else:
            (symptom,) = v["symptoms"]
            assert symptom["component"].endswith("::escape_silent")
            assert symptom["cause"].endswith("::escape") and [symptom["cause"]] == v["confirmed"]


INFILE = DATA.parent / "r1_infile_20261227"


def test_infile_registration_and_controls():
    reg = (INFILE / "registration.json").read_bytes()
    assert digest(reg) == "5f433c15e1043b90ad395bb223aaa43602a3f4c72c57ff3fd52a23567520f8b3"
    plan = json.loads((INFILE / "plan.json").read_bytes())
    assert digest((INFILE / "plan.json").read_bytes()) == json.loads(reg)["plan_sha256"]
    check_bindings(INFILE, plan, json.loads(reg), "bench/r1-infile.json")
    assert plan["client"]["tools"] == 0 and not plan["client"]["ponytail"]
    assert plan["engines"]["before"] == "edc505faeb14bf3f7e215e11bbd46807855c9c26"
    assert plan["engines"]["after"] == "e0ebbb75803a1b5fac94fbfcef2d8b04490d469d"
    for path, expected in plan["previous"].items():
        assert path.startswith("tests/scenarios/results/")
        assert digest((DATA.parent / path.removeprefix("tests/scenarios/results/")).read_bytes()) == expected
    old = DATA.parent / "r1_general_v2_20261227"
    prior = json.loads((old / "plan.json").read_bytes())
    assert plan["prior_plan"] == digest((old / "plan.json").read_bytes())
    assert plan["history"] == prior["corpus"]
    assert len(plan["corpus"]) == 4 and plan["corpus"].keys().isdisjoint(plan["history"])
    assert all(plan["corpus"].keys().isdisjoint(p["names"]) for p in prior["previous"].values())
    for case in plan["corpus"].values():
        a, b = case["functions"]
        clean, first, second, both, neutral = case["oracle"]
        assert clean == neutral == [v for f in (a, b) for v in (f["expected"], f["control"])]
        assert first == [a["observed"], *clean[1:]] != clean
        assert second == [*clean[:2], b["observed"], clean[3]] != clean
        assert both == first[:2] + second[2:]
        assert len({snap["tree"] for snap in case["snapshots"].values()}) == 3
    for packet in rows("packets", old):
        if packet["arm"] == "blind" and packet["mode"] == "fault":
            name = packet["name"]
            in_file = {r["component"] for r in plan["history"][name]["functions"]
                       if r["component"].split("::")[0] in packet["selected"]}
            assert sorted(in_file - set(packet["options"] + packet["relations"])) == plan["targets"][name]
    assert sum(map(len, plan["targets"].values())) == 10


def test_infile_paired_votes():
    plan = json.loads((INFILE / "plan.json").read_bytes())
    routes = ("before", "after", "before_reference", "after_reference")
    fresh = product(routes, plan["corpus"], ("clean", "control", "fault"), (631099, 631103))
    history = product(["history_" + k for k in routes], plan["history"], ("clean", "fault"), (581029,))
    assert Counter(map(tuple, plan["order"][:96])) == Counter(fresh)
    assert Counter(map(tuple, plan["order"][96:])) == Counter(history)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
        assert a[0].replace("before", "after") == b[0].replace("before", "after")
    for route, sha in plan["engines"].items():
        assert sha == plan["engines"]["before" if "before" in route else "after"]
    _panel_accounting(INFILE, "2026-12-27T17:30:50+05:00", 144, 16, packets_expected=96, history_total=24)
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", INFILE)}
    for v in rows("votes", INFILE):
        assert v["load1"] < 48 and not v["timed_out"]
        assert len(v["gap_detail"]) == v["gaps"] and not v["unverified"]
        assert all(r["provenance"] == "replayed" for r in v["expanded"])
        packet = packets[v["arm"], v["name"], v["mode"]]
        assert Counter(tuple(r) for r in _unit_votes(packet, v)) == Counter(
            (r["component"], r["line"], r["status"]) for r in v["expanded"]
        )
    assert {g["route"] for g in rows("gates", INFILE)} == plan["engines"].keys()


def test_infile_new_project_outcomes():
    votes = rows("votes", INFILE)
    expected = {
        ("hpack", "encode_integer"), ("charset_normalizer", "identify_sig_or_bom"),
        ("requests", "guess_json_utf"), ("requests", "to_native_string"),
        ("itsdangerous", "int_to_bytes"), ("itsdangerous", "want_bytes"),
    }
    for seed, old_fp, new_fp in [(631099, 1, 2), (631103, 2, 1)]:
        for arm, fp in [("before", 1), ("after", 1), ("before_reference", old_fp), ("after_reference", new_fp)]:
            turns = [v for v in votes if v["arm"] == arm and v["seed"] == seed]
            hits = {(v["name"], n.split("::")[-1]) for v in turns for n in v["confirmed"]}
            assert hits == (expected if arm == "after_reference" else set())
            false = [n for v in turns for n in set(v["claimed"]) - set(v["confirmed"])]
            assert false == ["requests/utils.py::from_key_val_list"] * fp
    # The second seed ties the model inputs on this neutral tree but changes
    # the false vote. Pooled counts cannot establish per-seed non-regression.
    pair = [v for v in votes if v["seed"] == 631103 and v["mode"] == "control" and v["name"] == "requests"
            and v["arm"].endswith("_reference")]
    assert len(pair) == 2 and pair[0]["request_sha256"] == pair[1]["request_sha256"]
    assert pair[0]["claimed"] != pair[1]["claimed"]


def test_infile_historical_recovery_and_individual_witnesses():
    plan = json.loads((INFILE / "plan.json").read_bytes())
    votes = rows("votes", INFILE)
    targets = {(n, name) for n, names in plan["targets"].items() for name in names}
    old = DATA.parent / "r1_general_v2_20261227"
    prior = {(v["name"], c) for v in rows("votes", old) if v["arm"] == "blind" for c in v["confirmed"]}
    assert len(prior) == 5 and not targets & prior
    for arm, recovered, total in [
        ("history_before", 0, 7), ("history_after", 1, 8),
        ("history_before_reference", 4, 10), ("history_after_reference", 10, 17),
    ]:
        turns = [v for v in votes if v["arm"] == arm]
        hits = {(v["name"], c) for v in turns for c in v["confirmed"]}
        assert all(v["claimed"] == v["confirmed"] for v in turns)
        assert prior <= hits and (len(hits & targets), len(hits)) == (recovered, total)
    witnesses = json.loads((INFILE / "causes.json").read_bytes())
    packets = {(p["arm"], p["name"]): p for p in rows("packets", INFILE) if p["mode"] == "fault"}
    observed = set()
    for row in witnesses:
        name, component = row["name"], row["component"]
        case = (plan["history"] | plan["corpus"])[name]
        expected = ["passed"] + ["failed" if f["component"] == component else "passed" for f in case["functions"]]
        assert expected.count("failed") == 1 and row["confirmed"] and row["results"] == expected
        for route in row["arms"]:
            assert any(all(r[k] == row[k] for k in ("component", "line", "test", "test_line", "comparison"))
                       for r in packets[route, name]["defects"])
        assert ("history_after_reference" if name in plan["history"] else "after_reference") in row["arms"]
        observed.add((name, component))
    fresh = {(v["name"], c) for v in votes if v["arm"] == "after_reference" for c in v["confirmed"]}
    assert len(witnesses) == len(observed) == 16 and observed == targets | fresh

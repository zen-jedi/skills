"""Recount the preregistered replay comparison without Git, live services or subject code."""

import ast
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
        assert proof["replays"] == 2
        if proof["method"] == "sequence-order":
            left, right = [ast.parse(proof[k], mode="eval").body for k in ("observed", "substitute")]
            assert isinstance(left, ast.List) and isinstance(right, ast.List)
            actual, wanted = [[ast.dump(item) for item in node.elts] for node in (left, right)]
            assert 2 <= len(actual) <= 8 and len(actual) == len(set(actual))
            assert actual != wanted and sorted(actual) == sorted(wanted)
            assert proof["caller_before"] != proof["caller_after"] and ballot[child][0] != ballot[parent][0]
            for key, expr in [(parent, "list"), (child, ballot[child][0].split("::")[-1])]:
                defect = packet["defects"][int(key[1:]) - 1]
                assert defect["behavior"].startswith(f"{expr}({proof['call']}) | expected ")
                assert [defect["component"], defect["line"]] == ballot[key][:2]
        else:
            assert proof["control_call"] != proof["call"] and proof["control_before"] != proof["control_after"]
        assert ballot[child][2] == ballot[parent][2] == "defect"
        if proof["method"] == "inverse-order":
            observed, substitute = proof["observed"], proof["substitute"]
            assert observed != substitute and sorted(observed) == sorted(substitute)
            assert proof["caller_before"].count(observed) == 1
            assert proof["caller_before"].replace(observed, substitute) == proof["caller_after"]
            assert ballot[child][0] != ballot[parent][0]
        elif proof["method"] != "sequence-order":
            assert proof["method"] == "text-subclass"
            assert proof["observed"] == proof["caller_before"] != proof["caller_after"] == proof["substitute"]
        if {child, parent} <= selected:
            selected.remove(child)
            if proof["method"] in {"inverse-order", "sequence-order"}:
                component, line, status = ballot[child]
                defect = packet["defects"][int(child[1:]) - 1]
                assert [defect["component"], defect["line"]] == [component, line]
                symptoms.append(dict(component=component, line=line, status=status, behavior=defect["behavior"],
                                     cause_component=ballot[parent][0], causal_role="unresolved",
                                     provenance="replayed", evidence=proof))
            else:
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


CONTRACTS = DATA.parent / "r1_contracts_20261227"


def test_single_snapshot_contracts_registration():
    raw = (CONTRACTS / "registration.json").read_bytes()
    assert digest(raw) == "e1bdd1d6709e6944f24b969107e3c5701fab9bc31013a5793467b6d835e816e2"
    plan = json.loads((CONTRACTS / "plan.json").read_bytes())
    reg = json.loads(raw)
    assert digest((CONTRACTS / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(CONTRACTS, plan, reg, "bench/r1-contracts.json")
    assert plan["engines"] == {
        **dict.fromkeys(("before", "history_before"), "87b28f07d5870a4bf04d8a7138a10d3975ba7b75"),
        **dict.fromkeys(("after", "history_after"), "d39801135b67a8a0c07975df99a0ba60897b7963"),
    }
    assert plan["client"]["tools"] == 0 and not plan["client"]["ponytail"]
    assert plan["prior_plan"] == digest((INFILE / "plan.json").read_bytes())
    old = json.loads((INFILE / "plan.json").read_bytes())
    assert set(plan["corpus"]).isdisjoint(old["history"] | old["corpus"])
    for path, expected in plan["previous"].items():
        assert path.startswith("tests/scenarios/results/")
        assert digest((DATA.parent / path.removeprefix("tests/scenarios/results/")).read_bytes()) == expected
    for name, project in old["history"].items():
        assert project == plan["history"][name]
        prior, = [v["confirmed"] for v in rows("votes", INFILE)
                  if v["arm"] == "history_after" and v["mode"] == "fault" and v["name"] == name]
        assert prior == plan["retained"][name]
        assert set(plan["targets"][name]) == set(old["targets"][name]) - set(prior)
    assert sum(map(len, plan["targets"].values())) == 9
    assert plan["history"]["requests"]["snapshots"] == {"clean": old["corpus"]["requests"]["snapshots"]["clean"]}
    for c in plan["corpus"].values():
        assert len({snap["tree"] for snap in c["snapshots"].values()}) == 3
        clean = [v for r in c["functions"] for v in (r["expected"], r["control"])]
        joint = clean.copy()
        expected = [clean]
        for index, edit in enumerate(c["functions"]):
            single = clean.copy()
            single[2 * index] = joint[2 * index] = edit["observed"]
            assert single != clean
            expected.append(single)
        assert c["oracle"] == [*expected, joint, clean]
    order = plan["order"]
    fresh = product(("before", "after"), plan["corpus"], ("clean", "control", "fault"), plan["seeds"])
    assert Counter(map(tuple, order[:84])) == Counter(fresh)
    assert Counter(map(tuple, order[84:])) == Counter(
        (arm, name, mode, 581029)
        for arm in ("history_before", "history_after")
        for name, item in plan["history"].items()
        for mode in item["snapshots"]
    )
    for first, second in zip(order[::2], order[1::2], strict=True):
        assert first[1:] == second[1:] and first[0] != second[0]


def test_single_snapshot_contracts_accounting():
    _panel_accounting(CONTRACTS, "2026-12-27T19:31:37+05:00", 110, 22, packets_expected=68, history_total=24)
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", CONTRACTS)}
    assert all(p["preservation_sha"] is None for p in packets.values())
    for (arm, name, mode), packet in packets.items():
        other = packets[arm.replace("before", "after"), name, mode]
        assert (packet["sha"], packet["selected"]) == (other["sha"], other["selected"])
    votes = rows("votes", CONTRACTS)
    for seed in (752791, 752797):
        for engine, totals in (("before", (2, 9)), ("after", (5, 5))):
            panel = [v for v in votes if v["arm"] == engine and v["seed"] == seed]
            assert (sum(v["hits"] for v in panel), sum(len(v["claimed"]) for v in panel)) == totals
    cases = json.loads((CONTRACTS / "causes.json").read_bytes())
    assert {c["component"] for c in cases if not c["confirmed"]} == {"xmltodict.py::parse"}
    assert {c["component"] for c in cases if c["confirmed"] and not c["endorsed"]} == {
        "src/wheel/cli/convert.py::normalize", "src/wheel/metadata.py::safe_name", "tqdm/utils.py::disp_trim"
    }
    # A stable pre-existing mismatch must not pay for a planted edit in the same function.
    assert not any("xmltodict.py::parse" in v["confirmed"] for v in votes)


FINAL_CONTRACTS = DATA.parent / "r1_contracts_v2_20261227"


def test_contract_followup_has_separate_inputs_and_new_votes():
    raw = (FINAL_CONTRACTS / "registration.json").read_bytes()
    assert digest(raw) == "c9e59ef838e1ce1341012b18b6ddee76039d967cb8ce5214db326beaeb573cc9"
    plan = json.loads((FINAL_CONTRACTS / "plan.json").read_bytes())
    reg = json.loads(raw)
    assert digest((FINAL_CONTRACTS / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(FINAL_CONTRACTS, plan, reg, "bench/r1-contracts-v2.json")
    assert plan["prior_plan"] == digest((CONTRACTS / "plan.json").read_bytes())
    old = json.loads((CONTRACTS / "plan.json").read_bytes())
    assert plan["history"] == old["history"] and plan["targets"] == old["targets"]
    assert plan["client"] == old["client"] and plan["retained"] == old["retained"]
    assert plan["engines"] == {
        **dict.fromkeys(("before", "history_before"), old["engines"]["before"]),
        **dict.fromkeys(("after", "history_after"), "cd3154b2db31e56c878d28ba0c01f74ff0a704b9"),
    }
    assert set(plan["new"]) == set(plan["corpus"]) - set(old["corpus"]) == {"harborline", "ledgerpath"}
    assert all(c == plan["corpus"][n] for n, c in old["corpus"].items())
    for name in plan["new"]:
        c = plan["corpus"][name]
        a, b = c["functions"]
        clean, first, second, joint, neutral = c["oracle"]
        assert clean == neutral == [a["expected"], a["control"], b["expected"], b["control"]]
        assert first == [a["observed"], *clean[1:]] != clean
        assert second == [*clean[:2], b["observed"], clean[3]] != clean
        assert joint == first[:2] + second[2:]
    baseline = {"-".join([p["arm"], p["name"], p["mode"]]): p["packet"]
                for p in rows("packets", CONTRACTS) if p["arm"].endswith("before")}
    assert len(baseline) == 34 and baseline == plan["cached_packets"]
    assert baseline == {"-".join([p["arm"], p["name"], p["mode"]]): p["packet"]
                        for p in rows("packets", FINAL_CONTRACTS) if p.get("reused")}
    order = plan["order"]
    modes = ("fault", "clean", "control")
    assert Counter(map(tuple, order[:24])) == Counter(product(("before", "after"), plan["new"], modes, plan["seeds"]))
    assert Counter(map(tuple, order[24:66])) == Counter(product(("before", "after"), old["corpus"], modes, [813241]))
    assert Counter(map(tuple, order[66:])) == Counter(
        (arm, name, mode, 813251)
        for arm in ("history_before", "history_after")
        for name, item in plan["history"].items()
        for mode in item["snapshots"]
    )
    for first, second in zip(order[::2], order[1::2], strict=True):
        assert first[1:] == second[1:] and first[0] != second[0]
    first_ids = {v["response_id"] for v in rows("votes", CONTRACTS)}
    assert first_ids.isdisjoint(v["response_id"] for v in rows("votes", FINAL_CONTRACTS))
    _panel_accounting(FINAL_CONTRACTS, "2026-12-27T19:56:02+05:00", 92, 19, packets_expected=80, history_total=24)


def test_contract_followup_attribution_and_counterexamples():
    plan = json.loads((FINAL_CONTRACTS / "plan.json").read_bytes())
    votes = rows("votes", FINAL_CONTRACTS)
    for seed in plan["seeds"]:
        for arm, expected in (("before", (0, 3)), ("after", (4, 4))):
            turns = [v for v in votes if v["arm"] == arm and v["seed"] == seed]
            assert (sum(v["hits"] for v in turns), sum(len(v["claimed"]) for v in turns)) == expected
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", FINAL_CONTRACTS)}
    for (arm, name, mode), packet in packets.items():
        other = packets[arm.replace("before", "after"), name, mode]
        assert (packet["sha"], packet["selected"]) == (other["sha"], other["selected"])
    for root in (CONTRACTS, FINAL_CONTRACTS):
        cases = json.loads((root / "causes.json").read_bytes())
        for r in cases:
            project = (plan["corpus"] | plan["history"])[r["name"]]
            expected = [False, *[e["component"] == r["component"] for e in project["functions"]], True]
            assert r["confirmed"] == (r["results"] == expected)
            assert not r["endorsed"] or r["confirmed"]
    assert "requests/utils.py::from_key_val_list" in packets["history_before", "requests", "clean"]["options"]
    assert packets["history_after", "requests", "clean"]["options"] == []
    assert packets["history_after", "requests", "clean"]["diagnostics"]["representation_only"] == 2
    assert not packets["after", "roster", "control"]["options"] and not packets["after", "roster", "clean"]["options"]
    assert set(packets["after", "roster", "fault"]["options"]) == {"records.py::associate", "records.py::ranks"}


PEER_CONTRACTS = DATA.parent / "r1_contracts_v3_20261227"


def test_peer_contract_registration_and_fresh_votes():
    root = PEER_CONTRACTS
    raw = (root / "registration.json").read_bytes()
    assert digest(raw) == "651a46e7269c8b67dacb3544507d1f398c50fedfc6ba2eb6f5171693839eace3"
    plan = json.loads((root / "plan.json").read_bytes())
    reg = json.loads(raw)
    assert digest((root / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(root, plan, reg, "bench/r1-contracts-v3.json")
    prior = json.loads((FINAL_CONTRACTS / "plan.json").read_bytes())
    assert plan["prior_plan"] == digest((FINAL_CONTRACTS / "plan.json").read_bytes())
    assert plan["engines"] == {
        **dict.fromkeys(("before", "history_before"), prior["engines"]["before"]),
        **dict.fromkeys(("after", "history_after"), "82b97806cc0b5a04c8443edef13aa0c561c6985d"),
    }
    for key in ("history", "targets", "retained", "client"):
        assert prior[key] == plan[key]
    assert set(plan["corpus"]) - set(prior["corpus"]) == set(plan["new"]) == {"crossindex"}
    assert all(plan["corpus"][n] == c for n, c in prior["corpus"].items())
    new = plan["corpus"]["crossindex"]
    clean, first, second, both, neutral = new["oracle"]
    a, b = new["functions"]
    assert clean == neutral == [a["expected"], a["control"], b["expected"], b["control"]]
    assert first == [a["observed"], *clean[1:]] != clean
    assert second == [*clean[:2], b["observed"], clean[3]] != clean
    assert both == first[:2] + second[2:]
    assert len(plan["cached_packets"]) == 40
    for stage in (FINAL_CONTRACTS, root):
        cached = {"-".join([p["arm"], p["name"], p["mode"]]): p["packet"]
                  for p in rows("packets", stage) if (p.get("reused") if stage == root else p["arm"].endswith("before"))}
        assert cached == plan["cached_packets"]
    modes = ("fault", "clean", "control")
    order = plan["order"]
    assert Counter(map(tuple, order[:12])) == Counter(product(("before", "after"), plan["new"], modes, plan["seeds"]))
    assert Counter(map(tuple, order[12:66])) == Counter(product(("before", "after"), prior["corpus"], modes, [918743]))
    assert Counter(map(tuple, order[66:])) == Counter(
        (arm, name, mode, 918751)
        for arm in ("history_before", "history_after")
        for name, item in plan["history"].items()
        for mode in item["snapshots"]
    )
    for left, right in zip(order[::2], order[1::2], strict=True):
        assert left[1:] == right[1:] and left[0] != right[0]
    assert len({v["response_id"] for folder in (CONTRACTS, FINAL_CONTRACTS, root)
                for v in rows("votes", folder)}) == 294
    _panel_accounting(root, "2026-12-27T20:24:25+05:00", 92, 19, packets_expected=86, history_total=24)


def test_peer_contracts_only_corroborate_matched_defects():
    root = PEER_CONTRACTS
    plan = json.loads((root / "plan.json").read_bytes())
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", root)}
    assert all(not p["preservation_sha"] for p in packets.values())
    for (arm, name, mode), packet in packets.items():
        other = packets[arm.replace("before", "after"), name, mode]
        assert (packet["sha"], packet["selected"]) == (other["sha"], other["selected"])
    for key, peer in [(("after", "crossindex", "fault"), "legacy.py:"),
                      (("history_after", "wheel", "fault"), "src/wheel/_bdist_wheel.py:")]:
        cited, = [r for r in packets[key]["defects"] if peer in (r["comparison"] or "")]
        assert "identical signature and docstring" in cited["comparison"]
    for seed in plan["seeds"]:
        for arm, total in (("before", 0), ("after", 2)):
            turns = [v for v in rows("votes", root) if v["arm"] == arm and v["seed"] == seed]
            assert len(turns) == 3
            assert sum(v["hits"] for v in turns) == sum(len(v["claimed"]) for v in turns) == total
    votes = rows("votes", root)
    final = [v for v in votes if v["arm"] == "history_after"]
    targets = {n for names in plan["targets"].values() for n in names}
    prior = {n for names in plan["retained"].values() for n in names}
    assert not targets & prior and (len(targets), len(prior)) == (9, 8)
    assert {n for v in final for n in v["confirmed"]} == targets | prior
    assert all(v["confirmed"] == v["claimed"] for v in votes if v["arm"].endswith("after"))
    assert sum(v["hits"] for v in votes if v["arm"] == "history_before") == 7
    assert sum(v["hits"] for v in votes if v["arm"] == "after" and v["seed"] == 918743) == 9
    assert packets["history_after", "requests", "clean"]["diagnostics"]["representation_only"] == 2
    assert not packets["history_after", "requests", "clean"]["options"]
    assert set(packets["after", "roster", "fault"]["options"]) == {"records.py::associate", "records.py::ranks"}
    assert not packets["after", "roster", "clean"]["options"] and not packets["after", "roster", "control"]["options"]
    cases = json.loads((root / "causes.json").read_bytes())
    for case in cases:
        project = (plan["corpus"] | plan["history"])[case["name"]]
        expected = [False, *[edit["component"] == case["component"] for edit in project["functions"]], True]
        assert case["confirmed"] == (case["results"] == expected)
        assert not case["endorsed"] or case["confirmed"]
    verified = [case["component"] for case in cases if case["confirmed"] and case["endorsed"]]
    assert set(verified) >= targets
    assert verified.count("src/wheel/cli/convert.py::normalize") == 2
    assert {case["component"] for case in cases if not case["confirmed"]} == {"xmltodict.py::parse"}


SURFACES = DATA.parent / "r1_surfaces_20261227"
FORWARDING = DATA.parent / "r1_surfaces_v2_20261227"


def _registered_surfaces(root, previous, expected, path, timestamp, seed, counts):
    raw = (root / "registration.json").read_bytes()
    assert digest(raw) == expected
    reg = json.loads(raw)
    plan = json.loads((root / "plan.json").read_bytes())
    assert digest((root / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(root, plan, reg, path)
    prior = json.loads((previous / "plan.json").read_bytes())
    assert plan["prior_plan"] == digest((previous / "plan.json").read_bytes())
    assert plan["history"] == prior["history"]
    assert set(plan["new"]).isdisjoint(set(prior["corpus"]) | set(plan["history"]))
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "4dfabe143b884d6877cafead38d6e66cc691392e"
    assert plan["engines"]["after"] == plan["engines"]["history_after"]
    for name, c in plan["corpus"].items():
        clean = [item for r in c["functions"] for item in (r["expected"], r["control"])]
        joint = clean.copy()
        expected_runs = [clean]
        for i, change in enumerate(c["functions"]):
            single = clean.copy()
            single[2 * i] = joint[2 * i] = change["observed"]
            assert single != clean
            expected_runs.append(single)
        assert c["oracle"] == [*expected_runs, joint, clean]
        if name not in plan["new"]:
            assert c == prior["corpus"][name]
    fresh = list(product(("before", "after"), plan["new"], ("fault", "control", "clean"), plan["seeds"]))
    repeat = list(product(("before", "after"), plan["corpus"].keys() - set(plan["new"]),
                          ("fault", "control", "clean"), [731221]))
    historical = [(arm, n, m, seed) for arm in ("history_before", "history_after")
                  for n, c in plan["history"].items() for m in c["snapshots"]]
    assert Counter(map(tuple, plan["order"])) == Counter(fresh + repeat + historical)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    slots, packets, total = counts
    _panel_accounting(root, timestamp, slots, total, packets_expected=packets, history_total=24)
    return plan


def test_boundary_panel_and_all_first_round_failures():
    plan = _registered_surfaces(
        SURFACES, PEER_CONTRACTS, "517e305dfb89c7b5f9dab6a27b343b143bfa56666df14cba7b7a0728cfb8cc42",
        "bench/r1-surfaces.json", "2026-12-27T22:05:33+05:00", 637139, (86, 56, 20),
    )
    assert not plan["cached_packets"] and set(plan["new"]) == set(plan["corpus"])
    assert plan["engines"]["after"] == "36379b40f7314a8d9da706c6a397cb9115e4c268"
    votes = rows("votes", SURFACES)
    for seed in plan["seeds"]:
        for arm, hits, false in (("before", 1, []), ("after", 7, ["natsort/natsort.py::humansorted"])):
            turns = [v for v in votes if v["arm"] == arm and v["seed"] == seed]
            assert sum(v["hits"] for v in turns) == hits
            assert [k for v in turns for k in set(v["claimed"]) - set(v["confirmed"])] == false
    assert {k for v in votes if v["arm"] == "after" for k in v["missed"]} == {
        "bundle/keys.py::decode_version", "humanfriendly/text.py::concatenate", "humanfriendly/text.py::compact_empty_lines",
    }


def test_forwarding_registration_and_independent_inputs():
    plan = _registered_surfaces(
        FORWARDING, SURFACES, "8c18ed24fb8412bf0ebf709e4e780863f10724d1d5df54b6d809eb3858dacbc8",
        "bench/r1-surfaces-v2.json", "2026-12-27T22:13:30+05:00", 731233, (80, 68, 16),
    )
    assert plan["engines"]["after"] == "603a8b59057e5f5a2824a0478d3791ed5a7564e6"
    assert set(plan["new"]) == {"carriage", "postbox"}
    assert len({v["response_id"] for root in (SURFACES, FORWARDING) for v in rows("votes", root)}) == 166
    for root in (SURFACES, FORWARDING):
        packets = {"-".join((p["arm"], p["name"], p["mode"])): p for p in rows("packets", root)}
        assert len(plan["cached_packets"]) == 28
        assert all(packets[k]["packet"] == h for k, h in plan["cached_packets"].items())
        assert all(p["chars"] < 58000 and not p["preservation_sha"] for p in packets.values())


def test_seven_boundaries_require_individual_replays_and_preserve_the_controls():
    for root in (SURFACES, FORWARDING):
        plan = json.loads((root / "plan.json").read_bytes())
        votes = rows("votes", root)
        packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", root)}
        cases = json.loads((root / "causes.json").read_bytes())
        prior = {c for names in plan["retained"].values() for c in names}
        targets = {c for names in plan["targets"].values() for c in names}
        assert not prior & targets and (len(prior), len(targets)) == (17, 7)
        verified = set()
        for case in cases:
            component = case["component"]
            project = (plan["corpus"] | plan["history"])[case["name"]]
            expected = [False, *[e["component"] == component for e in project["functions"]], True]
            assert case["confirmed"] == (case["results"] == expected)
            assert not case["endorsed"] or case["confirmed"]
            if case["confirmed"] and case["endorsed"]:
                verified.add(component)
            assert case["ballot"]["component"] == component
            assert case["ballot"]["status"] == "defect"
        for name, components in plan["targets"].items():
            if not components:
                continue
            old = packets["history_before", name, "fault"]
            new = packets["history_after", name, "fault"]
            paths = {s.split("::")[0] for s in components}
            assert not paths.intersection(old["selected"])
            assert paths <= set(new["selected"])
            assert set(components) <= set(new["options"])
        assert verified >= targets
        accepted = {x for v in votes if v["arm"] == "history_after" for x in v["confirmed"]}
        assert accepted == targets | prior
        assert {x for v in votes if v["arm"] == "history_before" for x in v["missed"]} == (
            targets | {"arrow/locales.py::get_locale"}
        )
        assert all(v["confirmed"] == v["claimed"] for v in votes if v["arm"] == "history_after")
        assert packets["history_after", "requests", "clean"]["diagnostics"]["representation_only"] == 2
        assert not packets["history_after", "requests", "clean"]["options"]


def test_forwarding_needs_the_documented_input_and_identical_return():
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", FORWARDING)}
    for name, underlying in (("natsort", "natsort/natsort.py::natsorted"), ("carriage", "entries.py::rank")):
        packet = packets["after", name, "fault"]
        assert packet["diagnostics"]["ambiguous_delegation"] == 1
        assert set(packet["options"]) == {underlying}
        assert not packets["after", name, "clean"]["options"]
    assert set(packets["after", "postbox", "fault"]["options"]) == {"view.py::display", "view.py::select"}
    votes = rows("votes", FORWARDING)
    repeated = [v for v in votes if v["seed"] == 731221 and v["arm"] == "after"]
    assert sum(v["hits"] for v in repeated) == 7
    assert all(v["claimed"] == v["confirmed"] for v in repeated)
    for seed in (731209, 731219):
        turns = [v for v in votes if v["seed"] == seed and v["arm"] == "after"]
        assert {c for v in turns for c in v["confirmed"]} == {
            "entries.py::rank", "view.py::display", "view.py::select",
        }
        assert all(v["claimed"] == v["confirmed"] for v in turns)


THREE = DATA.parent / "r1_three_20261227"


def test_three_registration_and_matched_inputs():
    raw = (THREE / "registration.json").read_bytes()
    assert digest(raw) == "1d25762fdaa1d6a0df3258d48b2e86e1432bf6b144c9457523b3ec6e2c326dbc"
    reg = json.loads(raw)
    plan = json.loads((THREE / "plan.json").read_bytes())
    assert digest((THREE / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(THREE, plan, reg, "bench/r1-three.json")
    prior = (FORWARDING / "plan.json").read_bytes()
    assert plan["prior_plan"] == digest(prior)
    older = json.loads(prior)
    assert plan["history"] == older["history"] | older["corpus"]
    assert not plan["cached_packets"] and set(plan["new"]) == set(plan["corpus"])
    assert set(plan["new"]).isdisjoint(plan["history"])
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "6a323c392cbc5ba7e6bb3a120d098c6a7af8868c"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "4d5df0bee7728e861b10cdc227e7f663a298c293"
    fresh = list(product(("before", "after"), plan["new"], ("fault", "control", "clean"), (811123, 811127)))
    historical = [(arm, n, m, 811129) for arm in ("history_before", "history_after")
                  for n, c in plan["history"].items() for m in c["snapshots"]]
    assert Counter(map(tuple, plan["order"])) == Counter(fresh + historical)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    for c in plan["corpus"].values():
        clean = [item for change in c["functions"] for item in (change["expected"], change["control"])]
        joint = clean.copy()
        singles = []
        for i, change in enumerate(c["functions"]):
            one = clean.copy()
            one[2 * i] = joint[2 * i] = change["observed"]
            assert one != clean
            singles.append(one)
        assert c["oracle"] == [clean, *singles, joint, clean]
    _panel_accounting(THREE, "2026-12-27T23:39:54+05:00", 128, 20, packets_expected=98, history_total=37)


def test_three_recoveries_require_their_own_intervention():
    plan = json.loads((THREE / "plan.json").read_bytes())
    votes = rows("votes", THREE)
    targets = {c for names in plan["targets"].values() for c in names}
    prior = {c for names in plan["retained"].values() for c in names}
    assert not prior & targets and len(prior) == 34
    assert targets == {
        "bundle/keys.py::decode_version", "humanfriendly/text.py::concatenate", "humanfriendly/text.py::compact_empty_lines",
    }
    corroborated = set()
    for case in json.loads((THREE / "causes.json").read_bytes()):
        component = case["component"]
        project = (plan["corpus"] | plan["history"])[case["name"]]
        expected = [False, *[e["component"] == component for e in project["functions"]], True]
        assert case["ballot"]["component"] == component and case["ballot"]["status"] == "defect"
        if case["endorsed"]:
            assert case["confirmed"] and case["results"] == expected
            corroborated.add(component)
    assert targets <= corroborated
    historical = [v for v in votes if v["arm"] == "history_after"]
    # The previous all-34 retention criterion failed. Keep the absent locale case in both denominators.
    baseline = [v for v in votes if v["arm"] == "history_before"]
    shared_miss = {"arrow/locales.py::get_locale"}
    assert {c for v in baseline for c in v["missed"]} == targets | shared_miss
    assert {c for v in historical for c in v["missed"]} == shared_miss
    assert {c for v in historical for c in v["confirmed"]} == (prior | targets) - shared_miss
    arrow = [p for p in rows("packets", THREE) if p["name"] == "arrow" and p["mode"] == "fault"]
    assert len(arrow) == 2 and arrow[0]["packet"] == arrow[1]["packet"]
    assert shared_miss.isdisjoint(arrow[0]["options"])
    assert all(v["claimed"] == v["confirmed"] and not v["false_merges"] for v in votes if v["arm"].endswith("after"))
    for seed in plan["seeds"]:
        paired = [v for v in votes if v["seed"] == seed]
        before, after = ({c for v in paired if v["arm"] == arm for c in v["confirmed"]} for arm in ("before", "after"))
        assert before < after <= corroborated
        assert (len(before), len(after)) == (5, 8)
        public = {e["component"] for c in plan["corpus"].values()
                  if not c["project"].startswith("controlled/") for e in c["functions"]}
        assert before & public == after & public
        assert public - after == {
            "tabulate/__init__.py::simple_separated_format", "unidecode/__init__.py::unidecode_expect_ascii",
        }


INDIRECT = DATA.parent / "r1_indirect_20261228"


def test_indirect_registration_and_matched_inputs():
    raw = (INDIRECT / "registration.json").read_bytes()
    assert digest(raw) == "daf353b11c7e0b7eba9ed60a53c6c77b52dfd8cd03153d44df823ca780b288d3"
    reg = json.loads(raw)
    plan = json.loads((INDIRECT / "plan.json").read_bytes())
    assert digest((INDIRECT / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(INDIRECT, plan, reg, "bench/r1-indirect.json")
    prior = (THREE / "plan.json").read_bytes()
    assert plan["prior_plan"] == digest(prior)
    older = json.loads(prior)
    assert plan["history"] == older["history"] | older["corpus"]
    assert not plan["cached_packets"] and set(plan["new"]) == set(plan["corpus"])
    assert set(plan["new"]).isdisjoint(plan["history"])
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "793b6463795c58993c3bebd7df5068a31faa6c4f"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "089d782bac9d50e9c425e563acd7dfe7306d63e9"
    fresh = list(product(("before", "after"), plan["new"], ("fault", "control", "clean"), (915181, 915191)))
    historical = [(arm, n, m, 915197) for arm in ("history_before", "history_after")
                  for n, c in plan["history"].items() for m in c["snapshots"]]
    assert Counter(map(tuple, plan["order"])) == Counter(fresh + historical)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    for c in plan["corpus"].values():
        clean = [item for change in c["functions"] for item in (change["expected"], change["control"])]
        joint = clean.copy()
        singles = []
        for i, change in enumerate(c["functions"]):
            one = clean.copy()
            one[2 * i] = joint[2 * i] = change["observed"]
            assert one != clean
            singles.append(one)
        assert c["oracle"] == [clean, *singles, joint, clean]
    _panel_accounting(INDIRECT, "2026-12-28T02:14:02+05:00", 170, 20, packets_expected=134, history_total=47)


def test_indirect_targets_match_their_own_failures():
    plan = json.loads((INDIRECT / "plan.json").read_bytes())
    targets = {c for names in plan["targets"].values() for c in names}
    prior = {c for names in plan["retained"].values() for c in names}
    assert not prior & targets and len(prior) == 44
    assert targets == {
        "arrow/locales.py::get_locale", "tabulate/__init__.py::simple_separated_format",
        "unidecode/__init__.py::unidecode_expect_ascii",
    }
    corroborated = set()
    for case in json.loads((INDIRECT / "causes.json").read_bytes()):
        component = case["component"]
        project = (plan["corpus"] | plan["history"])[case["name"]]
        expected = [False, *[e["component"] == component for e in project["functions"]], True]
        assert case["ballot"]["component"] == component and case["ballot"]["status"] == "defect"
        if case["confirmed"]:
            assert case["results"] == expected
            if case["endorsed"]:
                corroborated.add(component)
    assert targets <= corroborated
    assert all(c in corroborated for vote in rows("votes", INDIRECT) if vote["arm"] == "after"
               for c in vote["confirmed"])
    votes = rows("votes", INDIRECT)
    historical = [v for v in votes if v["arm"] == "history_after"]
    baseline = [v for v in votes if v["arm"] == "history_before"]
    abstained = {"src/urllib3/fields.py::guess_content_type"}
    assert {c for v in baseline for c in v["missed"]} == targets | abstained
    assert {c for v in historical for c in v["missed"]} == abstained
    assert {c for v in historical for c in v["confirmed"]} == (prior | targets) - abstained
    assert all(v["confirmed"] == v["claimed"] for v in baseline + historical)
    # The same historical input and answer abstained on both engines.
    pair = [v for v in baseline + historical if v["name"] == "urllib3" and v["mode"] == "fault"]
    older = [v for v in rows("votes", THREE) if v["name"] == "urllib3" and v["mode"] == "fault"]
    assert len(pair) == len(older) == 2
    assert len({v["packet_sha256"] for v in pair + older}) == 1
    assert pair[0]["answer"] == pair[1]["answer"] and pair[0]["gap_detail"]
    assert any(abstained.issubset(v["confirmed"]) for v in older)


def test_indirect_transfer_separates_public_edits_and_unmatched_claims():
    plan = json.loads((INDIRECT / "plan.json").read_bytes())
    votes = rows("votes", INDIRECT)
    public = {e["component"] for c in plan["corpus"].values()
              if not c["project"].startswith("controlled/") for e in c["functions"]}
    controlled = {e["component"] for c in plan["corpus"].values()
                  if c["project"].startswith("controlled/") for e in c["functions"]}
    assert len(public) == len(controlled) == 5
    assert not public & controlled
    for seed in plan["seeds"]:
        paired = [v for v in votes if v["seed"] == seed]
        before, after = ({c for v in paired if v["arm"] == arm for c in v["confirmed"]} for arm in ("before", "after"))
        assert before < after
        assert before & public == after & public == public - {"src/dateutil/utils.py::within_delta"}
        assert len(before & controlled) == 3 and controlled <= after
        # No new unmatched claim is introduced. The existing ones still count
        # against precision, including those on clean and no-op snapshots.
        unmatched = []
        for arm in ("before", "after"):
            arm_votes = [v for v in paired if v["arm"] == arm]
            wrong = Counter((v["name"], v["mode"], c) for v in arm_votes
                            for c in set(v["claimed"]) - set(v["confirmed"]))
            assert sum(wrong.values()) == 9
            assert {name for name, _, _ in wrong} == {"webcolors", "python-utils"}
            assert sum(len(v["claimed"]) for v in arm_votes if v["name"] in {"webcolors", "python-utils", "dateutil"}) == 13
            unmatched.append(wrong)
        assert unmatched[0] == unmatched[1]


PRECISION = DATA.parent / "r1_precision_20261228"


def test_precision_registration_and_matched_inputs():
    raw = (PRECISION / "registration.json").read_bytes()
    assert digest(raw) == "7d4ca7ef10d6d714cb7b207e5c93562f8b3f474167b4a10ff47f04d2ff5dc262"
    reg = json.loads(raw)
    plan = json.loads((PRECISION / "plan.json").read_bytes())
    assert digest((PRECISION / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(PRECISION, plan, reg, "bench/r1-precision.json")
    prior = (INDIRECT / "plan.json").read_bytes()
    assert plan["prior_plan"] == digest(prior)
    older = json.loads(prior)
    assert plan["history"] == older["history"] | older["corpus"]
    assert not plan["cached_packets"] and set(plan["new"]) == set(plan["corpus"])
    assert set(plan["new"]).isdisjoint(plan["history"])
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "09102ac17659d260b8188638a1e2da0a26d61c11"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "ac54ba997bc762710439596edf48f1e7f5c680ca"
    fresh = list(product(("before", "after"), plan["new"], ("fault", "control", "clean"), (916077, 916087)))
    historical = [(arm, n, m, 916091) for arm in ("history_before", "history_after")
                  for n, c in plan["history"].items() for m in c["snapshots"]]
    assert Counter(map(tuple, plan["order"])) == Counter(fresh + historical)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    for c in plan["corpus"].values():
        clean = [item for change in c["functions"] for item in (change["expected"], change["control"])]
        joint = clean.copy()
        singles = []
        for i, change in enumerate(c["functions"]):
            one = clean.copy()
            one[2 * i] = joint[2 * i] = change["observed"]
            assert one != clean
            singles.append(one)
        assert c["oracle"] == [clean, *singles, joint, clean]
    _panel_accounting(PRECISION, "2026-12-28T08:37:12+05:00", 206, 20, packets_expected=170, history_total=57)


def test_precision_keeps_unmatched_controls_in_each_denominator():
    plan = json.loads((PRECISION / "plan.json").read_bytes())
    votes = rows("votes", PRECISION)

    def unmatched(group):
        return sorted([v["name"], v["mode"], c] for v in group for c in set(v["claimed"]) - set(v["confirmed"]))

    previous = rows("votes", INDIRECT)
    for seed in (915181, 915191):
        older = [v for v in previous if v["arm"] == "after" and v["seed"] == seed]
        assert unmatched(older) == plan["prior_unmatched"] and len(unmatched(older)) == 9

    public = {e["component"] for c in plan["corpus"].values()
              if not c["project"].startswith("controlled/") for e in c["functions"]}
    assert len(public) == 4
    for seed, wrong in [(916077, 6), (916087, 5)]:
        before, after = ([v for v in votes if v["arm"] == arm and v["seed"] == seed] for arm in ("before", "after"))
        assert len(before) == len(after) == 18
        assert len(unmatched(before)) == wrong and not unmatched(after)
        baseline, current = ({c for v in group for c in v["confirmed"]} for group in (before, after))
        assert baseline < current and (len(baseline), len(current)) == (4, 6)
        assert current - baseline == {"agenda.py::accepts", "agenda.py::extends"}
        assert {c for v in after for c in v["missed"]} == public
        assert {c for v in before for c in v["missed"]} == public | (current - baseline)

    candidate = [v for v in votes if v["arm"] == "history_after"]
    baseline_history = [v for v in votes if v["arm"] == "history_before"]
    assert unmatched(baseline_history) == plan["prior_unmatched"]
    assert {c for v in baseline_history for c in v["missed"]} == {"src/dateutil/utils.py::within_delta"}
    assert not unmatched(candidate)
    # Withholding the exception message on the clean code must preserve the
    # independent wrong-value finding in the same function on the edited tree.
    changed = next(v for v in candidate if v["name"] == "webcolors" and v["mode"] == "fault")
    assert "src/webcolors/normalization.py::normalize_hex" in changed["confirmed"]


def test_precision_uses_isolated_evidence_for_both_historical_targets():
    plan = json.loads((PRECISION / "plan.json").read_bytes())
    targets = {n for names in plan["targets"].values() for n in names}
    retained = {n for names in plan["retained"].values() for n in names}
    assert targets == {"src/dateutil/utils.py::within_delta", "src/urllib3/fields.py::guess_content_type"}
    assert not targets & retained and len(retained) == 55
    votes = rows("votes", PRECISION)
    historical = [v for v in votes if v["arm"] == "history_after"]
    assert {c for v in historical for c in v["confirmed"]} == targets | retained
    witnessed = set()
    for case in json.loads((PRECISION / "causes.json").read_bytes()):
        name = case["component"]
        project = (plan["corpus"] | plan["history"])[case["name"]]
        assert case["ballot"]["component"] == name and case["ballot"]["status"] == "defect"
        if case["endorsed"]:
            assert case["confirmed"]
            assert case["results"] == [False, *[e["component"] == name for e in project["functions"]], True]
            witnessed.add(name)
    assert targets <= witnessed
    # Corroboration after the vote cannot retrospectively earn a hit.
    assert "src/pytz/__init__.py::FixedOffset" not in witnessed
    assert all(c in witnessed for v in votes if v["arm"] == "after" for c in v["confirmed"])
    packets = [p for p in rows("packets", PRECISION) if p["arm"] == "history_after" and p["mode"] == "fault"]
    evidence = {r["component"]: r["comparison"] for p in packets for r in p["defects"] if r["component"] in targets}
    assert "timedelta(days=-1)" in evidence["src/dateutil/utils.py::within_delta"]
    membership = evidence["src/urllib3/fields.py::guess_content_type"]
    assert "guess_content_type('notsure') returned None" in membership and "['application/octet-stream']" in membership


OBSERVE = DATA.parent / "r1_observe_20261228"


def test_observe_registration_and_matched_inputs():
    raw = (OBSERVE / "registration.json").read_bytes()
    assert digest(raw) == "72137663321e4254700a8091ce4a1aa0ad64926e9fd72e05ed1c8ad5444cab1f"
    reg = json.loads(raw)
    plan = json.loads((OBSERVE / "plan.json").read_bytes())
    assert digest((OBSERVE / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(OBSERVE, plan, reg, "bench/r1-observe.json")
    prior = (PRECISION / "plan.json").read_bytes()
    assert plan["prior_plan"] == digest(prior)
    older = json.loads(prior)
    assert plan["history"] == older["history"] | older["corpus"]
    assert not plan["cached_packets"] and set(plan["new"]) == set(plan["corpus"])
    assert set(plan["new"]).isdisjoint(plan["history"])
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "e7973c17a2cac5fd236ece2fb0e5459edab2cde2"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "3042edb7afb273bfa8fc8b0f193c52c13bac93fe"
    fresh = list(product(("before", "after"), plan["new"], ("fault", "control", "clean"), (917111, 917117)))
    historical = [(arm, n, m, 917123) for arm in ("history_before", "history_after")
                  for n, c in plan["history"].items() for m in c["snapshots"]]
    assert Counter(map(tuple, plan["order"])) == Counter(fresh + historical)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    for c in plan["corpus"].values():
        clean = [item for change in c["functions"] for item in (change["expected"], change["control"])]
        joint = clean.copy()
        singles = []
        for i, change in enumerate(c["functions"]):
            one = clean.copy()
            one[2 * i] = joint[2 * i] = change["observed"]
            assert one != clean
            singles.append(one)
        assert c["oracle"] == [clean, *singles, joint, clean]
    _panel_accounting(OBSERVE, "2026-12-28T10:13:14+05:00", 242, 20, packets_expected=206, history_total=67)


def test_observe_transfer_keeps_unselected_and_neutral_snapshots_in_the_score():
    plan = json.loads((OBSERVE / "plan.json").read_bytes())
    upstream = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert upstream == {"funcy", "jaconv", "python-json-pointer"}
    votes = rows("votes", OBSERVE)
    for seed in (917111, 917117):
        baseline, candidate = ([v for v in votes if v["arm"] == arm and v["seed"] == seed]
                               for arm in ("before", "after"))
        assert len(baseline) == len(candidate) == 18
        for group in (baseline, candidate):
            assert sum(v["hits"] for v in group if v["name"] in upstream) == 4
            assert all(v["claimed"] == v["confirmed"] for v in group)
        before, after = ({c for v in group for c in v["confirmed"]} for group in (baseline, candidate))
        assert before < after and (len(before), len(after)) == (6, 8)
        assert after - before == {"manifest.py::hub", "manifest.py::carrier"}
        assert {c for v in candidate for c in v["missed"]} == {"bins.py::coalesce", "bins.py::assigned"}
    empty = [p for p in rows("packets", OBSERVE) if p["name"] == "aislebins" and p["mode"] == "fault"]
    assert len(empty) == 2 and empty[0]["packet"] == empty[1]["packet"]
    assert all(not p["selected"] and not p["ballot"] for p in empty)


def test_observe_separates_identity_and_returned_fields_from_inferred_ranges():
    plan = json.loads((OBSERVE / "plan.json").read_bytes())
    intervals = {"idna/intranges.py::intranges_from_list", "idna/intranges.py::intranges_contain"}
    factory, parser = "src/pytz/__init__.py::FixedOffset", "docstring_parser/parser.py::parse"
    targets = {c for group in plan["targets"].values() for c in group}
    retained = {c for group in plan["retained"].values() for c in group}
    assert targets == intervals | {factory, parser}
    assert len(retained) == 63 and targets.isdisjoint(retained)
    for seed in (916077, 916087):
        prior = [v for v in rows("votes", PRECISION) if v["arm"] == "after" and v["seed"] == seed]
        assert {c for v in prior for c in v["missed"]} == targets

    packets = [p for p in rows("packets", OBSERVE) if p["arm"] == "history_after" and p["mode"] == "fault"]
    assert intervals <= {c for p in packets for c in p["relations"]}
    comparisons = {r["component"]: r["comparison"] for p in packets for r in p["defects"]
                   if r["component"] in (factory, parser)}
    assert "FixedOffset(0) is UTC" in comparisons[factory] and "distinct from UTC" in comparisons[factory]
    assert "short_description" in comparisons[parser] and "on return and at the assertion" in comparisons[parser]

    supported = set()
    for case in json.loads((OBSERVE / "causes.json").read_bytes()):
        name = case["component"]
        project = (plan["corpus"] | plan["history"])[case["name"]]
        assert case["ballot"]["component"] == name and case["ballot"]["status"] == "defect"
        if case["endorsed"]:
            assert case["confirmed"]
            assert case["results"] == [False, *[e["component"] == name for e in project["functions"]], True]
            supported.add(name)
    assert targets <= supported
    votes = rows("votes", OBSERVE)
    historical = [v for v in votes if v["arm"] == "history_after"]
    both = {"src/urllib3/util/util.py::to_bytes", "src/urllib3/util/util.py::to_str"}
    baseline = [v for v in votes if v["arm"] == "history_before"]
    assert {c for v in baseline for c in v["missed"]} == targets | both
    missed = both | {"cleanup.py::squash"}
    assert {c for v in historical for c in v["missed"]} == missed
    assert {c for v in historical for c in v["confirmed"]} == (retained | targets) - missed
    assert all(v["claimed"] == v["confirmed"] for v in historical + baseline)
    assert all(c in supported for v in votes if v["arm"] == "after" for c in v["confirmed"])


def test_observe_keeps_a_divergent_vote_even_on_an_identical_request():
    votes = rows("votes", OBSERVE)
    pair = {v["arm"]: v for v in votes if v["name"] == "linetidy" and v["mode"] == "fault"}
    before, after = pair["history_before"], pair["history_after"]
    assert before["seed"] == after["seed"] == 917123
    assert before["packet_sha256"] == after["packet_sha256"]
    assert before["request_sha256"] == after["request_sha256"]
    assert before["reply_sha256"] != after["reply_sha256"]
    assert set(before["confirmed"]) - set(after["confirmed"]) == {"cleanup.py::squash"}
    assert after["missed"] == ["cleanup.py::squash"]


EVIDENCE = DATA.parent / "r1_evidence_20261228"


def test_evidence_registration_and_matched_inputs():
    raw = (EVIDENCE / "registration.json").read_bytes()
    assert digest(raw) == "ab182cbd8299b4e43d1773866292bbee44a2757e20e416f13bdde4e0ef9a3e0f"
    reg = json.loads(raw)
    plan = json.loads((EVIDENCE / "plan.json").read_bytes())
    assert digest((EVIDENCE / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(EVIDENCE, plan, reg, "bench/r1-evidence.json")
    prior = (OBSERVE / "plan.json").read_bytes()
    assert plan["prior_plan"] == digest(prior)
    older = json.loads(prior)
    assert plan["history"] == older["history"] | older["corpus"]
    assert not plan["cached_packets"] and set(plan["new"]) == set(plan["corpus"])
    assert set(plan["new"]).isdisjoint(plan["history"])
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "6901da909faeaf938401e1cbe265335065bec587"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "21a295a026cceccb3f5ae0c60d9999d5deb38f0e"
    fresh = list(product(("before", "after"), plan["new"], ("fault", "control", "clean"), (918049, 918059)))
    historical = [(arm, n, m, 918067) for arm in ("history_before", "history_after")
                  for n, c in plan["history"].items() for m in c["snapshots"]]
    assert Counter(map(tuple, plan["order"])) == Counter(fresh + historical)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    for c in plan["corpus"].values():
        clean = [item for change in c["functions"] for item in (change["expected"], change["control"])]
        joint = clean.copy()
        singles = []
        for i, change in enumerate(c["functions"]):
            one = clean.copy()
            one[2 * i] = joint[2 * i] = change["observed"]
            assert one != clean
            singles.append(one)
        assert c["oracle"] == [clean, *singles, joint, clean]
    _panel_accounting(EVIDENCE, "2026-12-28T14:04:36+05:00", 278, 20, packets_expected=242, history_total=77)


def test_evidence_follows_all_five_prior_misses_without_a_reference():
    plan = json.loads((EVIDENCE / "plan.json").read_bytes())
    prior = rows("votes", OBSERVE)
    old = {c for v in prior if v["arm"] == "history_after" for c in v["missed"]}
    targets = {c for group in plan["targets"].values() for c in group}
    retained = {c for group in plan["retained"].values() for c in group}
    assert old == {"src/urllib3/util/util.py::to_bytes", "src/urllib3/util/util.py::to_str", "cleanup.py::squash"}
    for seed in (917111, 917117):
        extra = {c for v in prior if v["arm"] == "after" and v["seed"] == seed for c in v["missed"]}
        assert extra == {"bins.py::assigned", "bins.py::coalesce"}
        assert targets == old | extra
    assert len(retained) == 72 and targets.isdisjoint(retained)
    packets = {(v["arm"], v["name"]): v for v in rows("packets", EVIDENCE) if v["mode"] == "fault"}
    assert not packets["history_before", "aislebins"]["selected"]
    bins = packets["history_after", "aislebins"]
    assert bins["selected"] == ["bins.py"] and set(bins["relations"]) == set(plan["targets"]["aislebins"])
    codecs = packets["history_after", "urllib3"]
    assert set(plan["targets"]["urllib3"]) <= set(codecs["relations"])
    tidy = packets["history_after", "linetidy"]
    evidence = {r["component"]: r["comparison"] for r in tidy["defects"]}
    assert "input 2, required 1, returned 0" in evidence["cleanup.py::squash"]
    assert "input 2, required 1, returned 2" in evidence["cleanup.py::tidy"]


def test_evidence_single_edits_reproduce_the_accepted_comparisons():
    plan = json.loads((EVIDENCE / "plan.json").read_bytes())
    cases = json.loads((EVIDENCE / "causes.json").read_bytes())
    witnessed = set()
    for case in cases:
        name = case["component"]
        project = (plan["corpus"] | plan["history"])[case["name"]]
        assert case["ballot"]["component"] == name and case["ballot"]["status"] == "defect"
        if case["name"] == "urllib3":
            comparison = case["ballot"]["behavior"]
            assert "encoding='utf-8'" in comparison and "encoding='latin-1'" in comparison
            assert "both returned" in comparison and "inferred contract" in comparison
        if case["endorsed"]:
            assert case["confirmed"]
            assert case["results"] == [False, *[e["component"] == name for e in project["functions"]], True]
            witnessed.add(name)
    targets = {c for group in plan["targets"].values() for c in group}
    votes = rows("votes", EVIDENCE)
    supported = {c for v in votes if v["arm"] == "after" for c in v["confirmed"]}
    historical = {c for v in votes if v["arm"] == "history_after" for c in v["confirmed"]}
    assert witnessed == supported | (historical & targets)


def test_evidence_transfer_counts_repeated_unmatched_claims_and_lost_votes():
    votes = rows("votes", EVIDENCE)
    for seed, hits, unmatched in [(918049, 8, 31), (918059, 9, 30)]:
        groups = [[v for v in votes if v["arm"] == arm and v["seed"] == seed] for arm in ("before", "after")]
        for group, expected, wrong in zip(groups, (5, hits), (30, unmatched), strict=True):
            assert len(group) == 18 and sum(v["hits"] for v in group) == expected
            assert sum(v["hits"] for v in group if v["name"] in ("python-webencodings", "rfc3986", "pytimeparse")) == 3
            extra = [(v["name"], v["mode"], c) for v in group for c in set(v["claimed"]) - set(v["confirmed"])]
            assert len(extra) == wrong and {n for n, _, _ in extra} == {"rfc3986"}
            assert len({c for _, _, c in extra}) == 11
            assert Counter(m for _, m, _ in extra) == {"clean": 10, "control": 10, "fault": wrong - 20}
            assert ("rfc3986", "fault", "src/rfc3986/api.py::normalize_uri") in extra
        a, b = ({v["mode"]: v["request_sha256"] for v in g if v["name"] == "rfc3986"} for g in groups)
        assert a == b
        before, after = ({c for v in g for c in v["confirmed"]} for g in groups)
        assert after - before == {"berths.py::blocks", "berths.py::occupied", "mailio.py::prepare", "mailio.py::restore"}
        assert before - after == ({"poem.py::stanzas"} if seed == 918049 else set())


def test_evidence_history_separates_two_gains_from_three_recoveries():
    plan = json.loads((EVIDENCE / "plan.json").read_bytes())
    votes = rows("votes", EVIDENCE)
    before, after = ([v for v in votes if v["arm"] == arm] for arm in ("history_before", "history_after"))
    assert len(before) == len(after) == 103
    assert all(v["claimed"] == v["confirmed"] for v in before + after)
    baseline, current = ({c for v in group for c in v["confirmed"]} for group in (before, after))
    retained = {c for group in plan["retained"].values() for c in group}
    assert retained <= baseline < current
    assert (len(baseline), len(current)) == (75, 77)
    assert current - baseline == {"bins.py::coalesce", "bins.py::assigned"}
    assert baseline - retained == {"cleanup.py::squash", "src/urllib3/util/util.py::to_bytes",
                                   "src/urllib3/util/util.py::to_str"}


WITNESS = DATA.parent / "r1_witness_20261228"


def test_witness_registration_and_matched_inputs():
    raw = (WITNESS / "registration.json").read_bytes()
    assert digest(raw) == "f920e5d0debc5fff3bc4852b11d15b41798c5ff64a2df5a8e8cac1d752e3de89"
    reg = json.loads(raw)
    plan = json.loads((WITNESS / "plan.json").read_bytes())
    assert digest((WITNESS / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(WITNESS, plan, reg, "bench/r1-witness.json")
    prior = (EVIDENCE / "plan.json").read_bytes()
    assert plan["prior_plan"] == digest(prior)
    older = json.loads(prior)
    assert plan["history"] == older["history"] | older["corpus"]
    assert not plan["cached_packets"] and set(plan["new"]) == set(plan["corpus"])
    assert set(plan["new"]).isdisjoint(plan["history"])
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "0edb51307aa9631e4f7da832a9a7af2136386d00"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "0aedc8dd82198092080e8b2d6d7f8e7b53e0ed97"
    fresh = list(product(("before", "after"), plan["new"], ("fault", "control", "clean"), (919031, 919039)))
    historical = [(arm, n, m, 919043) for arm in ("history_before", "history_after")
                  for n, c in plan["history"].items() for m in c["snapshots"]]
    assert Counter(map(tuple, plan["order"])) == Counter(fresh + historical)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    for c in plan["corpus"].values():
        clean = [item for change in c["functions"] for item in (change["expected"], change["control"])]
        joint = clean.copy()
        singles = []
        for i, change in enumerate(c["functions"]):
            one = clean.copy()
            one[2 * i] = joint[2 * i] = change["observed"]
            assert one != clean
            singles.append(one)
        assert c["oracle"] == [clean, *singles, joint, clean]
    _panel_accounting(WITNESS, "2026-12-28T16:38:17+05:00", 314, 20, packets_expected=278, history_total=87)


def test_witness_prior_attribution_and_observation_are_counted_separately():
    plan = json.loads((WITNESS / "plan.json").read_bytes())
    prior = rows("votes", EVIDENCE)
    targets = {c for group in plan["targets"].values() for c in group}
    retained = {c for group in plan["retained"].values() for c in group}
    assert targets == {c for v in prior if v["arm"].endswith("after") for c in v["missed"]}
    assert targets == {"webencodings/__init__.py::ascii_lower", "poem.py::stanzas"}
    assert len(retained) == 85 and targets.isdisjoint(retained)
    for seed, total in [(918049, 31), (918059, 30)]:
        claims = [
            {"mode": v["mode"], "components": sorted(set(v["claimed"]) - set(v["confirmed"]))}
            for v in prior if v["arm"] == "after" and v["name"] == "rfc3986" and v["seed"] == seed
        ]
        assert plan["prior_unmatched"][str(seed)] == claims
        assert sum(len(r["components"]) for r in claims) == total
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", WITNESS)}
    for mode in ("clean", "control", "fault"):
        new = packets["history_after", "rfc3986", mode]
        expected = set(plan["retained"]["rfc3986"]) if mode == "fault" else set()
        assert set(new["options"]) == expected
        assert new["diagnostics"]["representation_only"] == (16 if mode == "fault" else 17)
        assert new["diagnostics"]["conflicting_example"] == 1
        assert new["diagnostics"].get("ambiguous_delegation", 0) == (2 if mode == "fault" else 0)
    assert not packets["history_before", "python-webencodings", "fault"]["options"]
    kelvin, = packets["history_after", "python-webencodings", "fault"]["defects"]
    assert kelvin["component"] in targets and "U+212A" in kelvin["comparison"]
    for arm in ("history_before", "history_after"):
        stanza, = [r for r in packets[arm, "versewrap", "fault"]["defects"] if r["component"] in targets]
        assert "input 2, required 1, returned 2" in stanza["comparison"]
        assert ("2 != 1 (1 extra)" in stanza["comparison"]) == (arm == "history_after")


def test_witness_single_edits_reproduce_the_accepted_comparisons():
    plan = json.loads((WITNESS / "plan.json").read_bytes())
    cases = json.loads((WITNESS / "causes.json").read_bytes())
    witnessed = set()
    for case in cases:
        name = case["component"]
        project = (plan["corpus"] | plan["history"])[case["name"]]
        assert case["ballot"]["component"] == name and case["ballot"]["status"] == "defect"
        if case["endorsed"]:
            assert case["confirmed"]
            assert case["results"] == [False, *[e["component"] == name for e in project["functions"]], True]
            witnessed.add(name)
    targets = {c for group in plan["targets"].values() for c in group}
    votes = rows("votes", WITNESS)
    supported = {c for v in votes if v["arm"] == "after" for c in v["confirmed"]}
    historical = {c for v in votes if v["arm"] == "history_after" for c in v["confirmed"]}
    assert witnessed == supported | (historical & targets)


def test_witness_no_pooling_or_credit_for_omitted_modules():
    votes = rows("votes", WITNESS)
    packets = {(p["arm"], p["name"]): p for p in rows("packets", WITNESS) if p["mode"] == "fault"}
    for arm in ("before", "after"):
        assert not packets[arm, "text-unidecode"]["selected"]
        package = packets[arm, "jaraco.functools"]
        assert "jaraco/functools/__init__.py" in package["selected"]
        assert package["diagnostics"]["module_origin_mismatch"] == 1 and not package["options"]
    for seed, unmatched in [(919031, 4), (919039, 2)]:
        before, after = [[v for v in votes if v["arm"] == a and v["seed"] == seed] for a in ("before", "after")]
        old, new = ({c for v in group for c in v["confirmed"]} for group in (before, after))
        assert old < new and (len(old), len(new)) == (6, 8)
        assert new - old == {"labels.py::upper_label", "labels.py::strip_tag"}
        assert {c for v in after for c in v["missed"]} == {
            "jaraco/functools/__init__.py::none_as", "src/text_unidecode/__init__.py::unidecode"
        }
        extras = [c for v in before for c in set(v["claimed"]) - set(v["confirmed"])]
        assert len(extras) == unmatched and set(extras) == {"keys.py::combine", "labels.py::Label.with_key"}
        assert all(v["claimed"] == v["confirmed"] for v in after)


def test_witness_distinguishes_reviewer_variation_from_packet_loss():
    votes = rows("votes", WITNESS)
    after, before = [v for v in votes if v["name"] == "funcy" and v["mode"] == "fault"]
    assert (after["slot"], before["slot"]) == (153, 154)
    assert after["packet_sha256"] == before["packet_sha256"]
    assert after["request_sha256"] == before["request_sha256"]
    assert after["seed"] == before["seed"] == 919043
    assert after["reply_sha256"] != before["reply_sha256"]
    assert set(after["missed"]) == set(before["confirmed"]) == {
        "funcy/strings.py::cut_prefix", "funcy/strings.py::cut_suffix"
    }
    assert "name:alex"[len("name:") + 1:] == "lex"
    assert "name.py"[:-len(".py") - 1] == "nam"


def test_witness_history_keeps_all_false_votes_and_losses_in_the_denominator():
    historical = [v for v in rows("votes", WITNESS) if v["arm"].startswith("history_")]
    old, new = [[v for v in historical if v["arm"] == a] for a in ("history_before", "history_after")]
    assert (sum(v["hits"] for v in old), sum(v["hits"] for v in new)) == (86, 85)
    assert {c for v in old for c in v["missed"]} == {"webencodings/__init__.py::ascii_lower"}
    assert {c for v in new for c in v["missed"]} == {"funcy/strings.py::cut_prefix", "funcy/strings.py::cut_suffix"}
    assert sum(len(v["claimed"]) for v in old) == 116
    assert all(v["claimed"] == v["confirmed"] for v in new)
    unmatched = [
        (v["name"], v["mode"]) for v in old for _ in set(v["claimed"]) - set(v["confirmed"])
    ]
    assert Counter(unmatched) == {("rfc3986", mode): 10 for mode in ("clean", "control", "fault")}
    for arm in (old, new):
        assert any("poem.py::stanzas" in v["confirmed"] for v in arm)
        assert sum(v["hits"] for v in arm if v["name"] == "rfc3986") == 2
    all_votes = rows("votes", WITNESS)
    pairs = [(a, b) for a, b in zip(all_votes[::2], all_votes[1::2], strict=True)
             if a["request_sha256"] == b["request_sha256"] and a["packet_sha256"] == b["packet_sha256"]]
    assert len(pairs) == 139
    assert sum(a["reply_sha256"] != b["reply_sha256"] for a, b in pairs) == 32
    assert [(a["slot"], b["slot"]) for a, b in pairs if a["confirmed"] != b["confirmed"]] == [(153, 154)]
    assert not any(v["false_merges"] for v in all_votes)


ORIGIN = DATA.parent / "r1_origin_20261228"


def test_origin_registration_and_matched_inputs():
    raw = (ORIGIN / "registration.json").read_bytes()
    assert digest(raw) == "b3c642c0fb34ae481fb54553aa65987c83c63744bd72cd6e2074c28d831aa726"
    reg = json.loads(raw)
    plan = json.loads((ORIGIN / "plan.json").read_bytes())
    assert digest((ORIGIN / "plan.json").read_bytes()) == reg["plan_sha256"]
    check_bindings(ORIGIN, plan, reg, "bench/r1-origin.json")
    prior = (WITNESS / "plan.json").read_bytes()
    assert plan["prior_plan"] == digest(prior)
    older = json.loads(prior)
    known = older["history"] | older["corpus"]
    assert plan["history"] == {n: known[n] for n in plan["history"]}
    assert not plan["cached_packets"] and set(plan["new"]) == set(plan["corpus"])
    assert len(plan["new"]) == 6 and set(plan["new"]).isdisjoint(known)
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "ac42853b7b5195c7b6bda84bbe92e8395e36587f"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "132b1d5ceb4b1e6e03fe83a8fa5b974811f44969"
    expected = []
    for prefix, names in (("", plan["corpus"]), ("history_", plan["history"])):
        expected.extend(product((prefix + "before", prefix + "after"), names,
                                ("fault", "clean", "control"), (920021, 920023)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    for c in plan["corpus"].values():
        edit, = c["functions"]
        clean = [edit["expected"], edit["control"]]
        fault = [edit["observed"], edit["control"]]
        assert fault != clean and c["oracle"] == [clean, fault, fault, clean]
    _panel_accounting(ORIGIN, "2026-12-28T22:50:57+05:00", 168, 12, packets_expected=84, history_total=28)


def test_origin_target_recoveries_need_replayed_votes_and_individual_changes():
    plan = json.loads((ORIGIN / "plan.json").read_bytes())
    targets = {c for group in plan["targets"].values() for c in group}
    prior = rows("votes", WITNESS)
    for seed in {v["seed"] for v in prior if v["arm"] == "after"}:
        assert targets == {c for v in prior if v["arm"] == "after" and v["seed"] == seed for c in v["missed"]}
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", ORIGIN)}
    assert not packets["history_before", "text-unidecode", "fault"]["selected"]
    assert packets["history_before", "jaraco.functools", "fault"]["diagnostics"]["module_origin_mismatch"] == 1
    translit = packets["history_after", "text-unidecode", "fault"]["defects"]
    assert len(translit) == 4
    assert all(r["test_line"] == 14 and r["test"].startswith("test_unidecode.py::test_transliterate[")
               and "(expected " in r["comparison"] for r in translit)
    fallback, = packets["history_after", "jaraco.functools", "fault"]["defects"]
    assert "none_as(None, 'foo')" in fallback["behavior"]
    votes = rows("votes", ORIGIN)
    causes = json.loads((ORIGIN / "causes.json").read_bytes())
    supported = set()
    for case in causes:
        if case["endorsed"]:
            assert case["confirmed"] and case["results"] == [False, True, True]
            supported.add(case["component"])
    for seed in plan["seeds"]:
        for arm in ("history_before", "history_after"):
            selected = [v for v in votes if v["arm"] == arm and v["seed"] == seed]
            found = {c for v in selected for c in v["confirmed"]}
            assert found & targets == (targets if arm == "history_after" else set())
        assert targets <= supported
        assert {c for v in votes if v["arm"] == "after" and v["seed"] == seed for c in v["confirmed"]} <= supported


def test_origin_separates_transfer_votes_from_candidate_coverage():
    plan = json.loads((ORIGIN / "plan.json").read_bytes())
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", ORIGIN)}
    votes = rows("votes", ORIGIN)
    releases = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert releases == {"jaraco.collections", "jaraco.itertools", "humps"}
    for arm in ("before", "after"):
        assert not packets[arm, "humps", "fault"]["selected"]
    for mode in ("fault", "control", "clean"):
        assert "jaraco/itertools.py::self_product" in packets["after", "jaraco.itertools", mode]["options"]
    assert "jaraco/itertools.py::maybe_single" in packets["after", "jaraco.itertools", "fault"]["options"]
    for seed, upstream_hits in [(920021, 2), (920023, 1)]:
        transfer = [v for v in votes if v["seed"] == seed and v["arm"] == "after"]
        assert sum(v["hits"] for v in transfer if v["name"] in releases) == upstream_hits
        assert sum(v["hits"] for v in transfer if v["name"] not in releases) == 3
        assert all(v["confirmed"] == v["claimed"] for v in transfer)
        assert not any(v["claimed"] for v in votes if v["seed"] == seed and v["arm"] == "before")
        for arm, total in (("history_before", 12), ("history_after", 14)):
            history = [v for v in votes if v["arm"] == arm and v["seed"] == seed]
            assert sum(v["hits"] for v in history) == total
            assert all(v["confirmed"] == v["claimed"] for v in history)


EXPORT = DATA.parent / "r1_export_20261229"


def test_export_registration_separates_matched_seeds_from_stability_repeats():
    raw = (EXPORT / "registration.json").read_bytes()
    assert digest(raw) == "f52570c43b985f2abcbfbc6097ee576db9ab6931102dd198a301879966b68424"
    reg = json.loads(raw)
    data = (EXPORT / "plan.json").read_bytes()
    plan = json.loads(data)
    assert digest(data) == reg["plan_sha256"]
    check_bindings(EXPORT, plan, reg, "bench/r1-export.json")
    previous = (ORIGIN / "plan.json").read_bytes()
    assert plan["prior_plan"] == digest(previous)
    prior = json.loads(previous)
    known = prior["history"] | prior["corpus"]
    assert plan["history"] == {n: known[n] for n in plan["history"]}
    assert set(plan["new"]) == set(plan["corpus"]) and set(plan["new"]).isdisjoint(known)
    assert len(plan["new"]) == 6 and not plan["cached_packets"]
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "272dedc9a49c2368c9308e6908c13829a433c8f9"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "dd33f8ee21c1d1adaac9a2d27db0058aeb4fd67f"
    for c in plan["corpus"].values():
        edit, = c["functions"]
        clean = [edit["expected"], edit["control"]]
        fault = [edit["observed"], edit["control"]]
        assert fault != clean and c["oracle"] == [clean, fault, fault, clean]
    targets = {c for group in plan["targets"].values() for c in group}
    assert targets == {c for v in rows("votes", ORIGIN) if v["arm"] == "after" for c in v["missed"]}
    assert targets == {"humps/main.py::camelize", "jaraco/itertools.py::maybe_single"}
    expected = []
    for prefix, names in (("", plan["corpus"]), ("history_", plan["history"])):
        expected.extend(product((prefix + "before", prefix + "after"), names,
                                ("fault", "clean", "control"), (930037, 930041)))
    expected.extend(product(("history_before", "history_after"), ("humps", "jaraco.itertools"), ("fault",),
                            (920021, 920023, 930047, 930053, 930059, 930061)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    _panel_accounting(EXPORT, "2026-12-29T00:16:53+05:00", 192, 12, packets_expected=84, history_total=32)


def test_export_transfer_counts_unmatched_components_on_all_three_snapshots():
    votes = rows("votes", EXPORT)
    plan = json.loads((EXPORT / "plan.json").read_bytes())
    upstream = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert upstream == {"python-case-converter", "emoji", "tomli-w"}
    for seed in plan["seeds"]:
        for arm in ("before", "after"):
            selected = [v for v in votes if v["arm"] == arm and v["seed"] == seed]
            hits = {v["name"] for v in selected if v["hits"]}
            assert hits & upstream == {"python-case-converter"}
            assert hits - upstream == ({"jettylabels", "grainpack"} | ({"archsigns"} if arm == "after" else set()))
            errors = {(v["name"], v["mode"], c) for v in selected for c in set(v["claimed"]) - set(v["confirmed"])}
            assert errors == set(product(("emoji",), ("clean", "control", "fault"),
                                         ("emoji/core.py::emojize", "emoji/core.py::demojize")))
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", EXPORT)}
    assert not packets["before", "tomli-w", "fault"]["selected"]
    assert packets["after", "tomli-w", "fault"]["selected"] == ["src/tomli_w/_writer.py"]
    assert packets["after", "tomli-w", "fault"]["diagnostics"]["paired_tests_unavailable"] == 1
    assert not packets["before", "archsigns", "fault"]["defects"]
    title, = packets["after", "archsigns", "fault"]["defects"]
    assert title["component"] == "archsigns/painter.py::title"


def _target_votes(root, expected):
    votes = rows("votes", root)
    for arm, counts in zip(("history_before", "history_after"), expected, strict=True):
        target = [v for v in votes if v["arm"] == arm and v["mode"] == "fault"]
        names = ("humps", "jaraco.itertools")
        assert all(len({v["seed"] for v in target if v["name"] == n}) == 8 for n in names)
        assert [sum(v["hits"] for v in target if v["name"] == n) for n in names] == list(counts[:2])
        extra = [c for v in votes if v["arm"] == arm for c in set(v["claimed"]) - set(v["confirmed"])]
        assert extra == ["jaraco/itertools.py::self_product"] * counts[2]
    causes = json.loads((root / "causes.json").read_bytes())
    for case in causes:
        if case["endorsed"]:
            assert case["confirmed"] and case["results"] == [False, True, True]
    supported = {case["component"] for case in causes if case["endorsed"]}
    assert {"humps/main.py::camelize", "jaraco/itertools.py::maybe_single"} <= supported
    assert {c for v in votes if v["arm"] == "after" for c in v["confirmed"]} <= supported
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", root)}
    assert not packets["history_before", "humps", "fault"]["selected"]
    found, = packets["history_after", "humps", "fault"]["defects"]
    assert found["component"] == "humps/main.py::camelize"
    assert found["test_line"] == 7 and found["test"] == "tests/test_humps.py::test_converting_strings"
    evidence = packets["history_after", "jaraco.itertools", "fault"]["defects"]
    singleton, = [r for r in evidence if r["component"] == "jaraco/itertools.py::maybe_single"]
    assert "Required str 'a'. Both runs returned list ['a']" in singleton["comparison"]


def test_export_original_run_preserves_the_unmatched_neighbor():
    _target_votes(EXPORT, ((0, 2, 1), (8, 8, 8)))
    original = rows("votes", EXPORT)
    for a, b in zip(original[::2], original[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert set(a["confirmed"]) <= set(b["confirmed"])


CORRECTED = DATA.parent / "r1_export_v2_20261229"


def test_corrective_comparison_is_independent_of_first_votes():
    raw = (CORRECTED / "registration.json").read_bytes()
    assert digest(raw) == "2e2f5af4506abff3cb482648555ae4c8a88bbc82a766e2f0e8719a63e78b051b"
    reg = json.loads(raw)
    data = (CORRECTED / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(CORRECTED, plan, reg, "bench/r1-export-v2.json")
    previous = (EXPORT / "plan.json").read_bytes()
    assert digest(previous) == plan["prior_plan"]
    prior = json.loads(previous)
    assert plan["history"] == {n: prior["history"][n] for n in ("humps", "jaraco.itertools")}
    assert set(plan["corpus"]) == {"shoregrid", "plumcodes"}
    assert set(plan["corpus"]).isdisjoint(prior["corpus"] | prior["history"])
    assert not plan["cached_packets"]
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == prior["engines"]["before"]
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "b7322a6400a3a5be3c74f024dc3ffc32d74f8d9d"
    expected = []
    for prefix, names in (("", plan["corpus"]), ("history_", plan["history"])):
        expected.extend(product((prefix + "before", prefix + "after"), names,
                                ("fault", "clean", "control"), (940007, 940009)))
    expected.extend(product(("history_before", "history_after"), plan["history"], ("fault",),
                            (940013, 940019, 940021, 940033, 940049, 940057)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    original = rows("votes", EXPORT)
    current = rows("votes", CORRECTED)
    assert {v["response_id"] for v in current}.isdisjoint(v["response_id"] for v in original)
    assert {v["seed"] for v in current}.isdisjoint(v["seed"] for v in original)
    _panel_accounting(CORRECTED, "2026-12-29T00:45:21+05:00", 72, 4, packets_expected=24, history_total=16)


def test_corrected_transfer_packets_and_elided_examples():
    checks = json.loads((CORRECTED / "transfer.json").read_bytes())
    previous = {(p["name"], p["mode"]): p for p in rows("packets", EXPORT) if p["arm"] == "after"}
    assert len(checks) == len(previous) == 18
    assert {(c["name"], c["mode"]) for c in checks} == set(previous)
    for check in checks:
        source = previous[check["name"], check["mode"]]
        assert check["sha"] == source["sha"]
        assert check["ballot"] and check["prompt"] and source["packet"] == check["base"] == check["final"]
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", CORRECTED)}
    for mode in ("clean", "control", "fault"):
        for arm, name, function in (("history_after", "jaraco.itertools", "maybe_single"), ("after", "shoregrid", "unwrap")):
            packet = packets[arm, name, mode]
            assert packet["diagnostics"]["abbreviated_sequence"] == 1
            assert [r["component"].split("::")[-1] for r in packet["defects"]] == ([function] if mode == "fault" else [])


def test_corrected_targets_need_no_votes_for_neighboring_abbreviations():
    _target_votes(CORRECTED, ((0, 3, 0), (8, 8, 0)))
    votes = rows("votes", CORRECTED)
    for seed in (940007, 940009):
        assert {v["name"] for v in votes if v["arm"] == "before" and v["seed"] == seed and v["hits"]} == {"shoregrid"}
        assert {v["name"] for v in votes if v["arm"] == "after" and v["seed"] == seed and v["hits"]} == {
            "shoregrid", "plumcodes",
        }
    assert all(v["confirmed"] == v["claimed"] for v in votes)
    assert all(not v["missed"] for v in votes if v["arm"].endswith("after"))


LOCAL_ASSERTIONS = DATA.parent / "r1_local_20261229"


def test_local_assertions_registration_and_untouched_controls():
    raw = (LOCAL_ASSERTIONS / "registration.json").read_bytes()
    assert digest(raw) == "92f5288be828cfa767705a7cd140ebcc26e9b2221d3220612061529b88623151"
    reg = json.loads(raw)
    data = (LOCAL_ASSERTIONS / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(LOCAL_ASSERTIONS, plan, reg, "bench/r1-local.json")
    previous = (EXPORT / "plan.json").read_bytes()
    assert digest(previous) == plan["prior_plan"]
    prior = json.loads(previous)
    known = prior["corpus"] | prior["history"]
    assert plan["history"] == {name: known[name] for name in plan["history"]}
    assert len(plan["history"]) == 8 and sum(len(c["functions"]) for c in plan["history"].values()) == 9
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(known) and not plan["cached_packets"]
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "edd090600b9ed916c09a14ac23c68b83caa98d42"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "ce56d63739ce732f9ef5e3e243aff2c7ab3aa4d8"
    for c in plan["corpus"].values():
        edit, = c["functions"]
        clean = [edit["expected"], edit["control"]]
        fault = [edit["observed"], edit["control"]]
        assert clean != fault and c["oracle"] == [clean, fault, fault, clean]
    targets = {name for group in plan["targets"].values() for name in group}
    assert targets == {"emoji/core.py::emoji_count", "src/tomli_w/_writer.py::dumps"}
    for seed in prior["seeds"]:
        assert targets == {c for v in rows("votes", EXPORT) if v["seed"] == seed and v["arm"] == "after" for c in v["missed"]}
    expected = []
    modes = ("clean", "control", "fault")
    for prefix, names in (("", plan["corpus"]), ("history_", plan["history"])):
        expected.extend(product((prefix + "before", prefix + "after"), names, modes, (950023, 950027)))
    expected.extend(product(("history_before", "history_after"), ("emoji", "tomli-w"), modes, (950033, 950039)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    _panel_accounting(LOCAL_ASSERTIONS, "2026-12-29T02:38:40+05:00", 192, 12, packets_expected=84, history_total=22)


def test_local_assertions_do_not_hide_the_collection_failure():
    packets = {(r["arm"], r["name"], r["mode"]): r for r in rows("packets", LOCAL_ASSERTIONS)}
    for name, component, test, line in (
        ("emoji", "emoji/core.py::emoji_count", "tests/test_core.py", 457),
        ("tomli-w", "src/tomli_w/_writer.py::dumps", "tests/test_style.py", 25),
    ):
        for mode in ("fault", "control", "clean"):
            before = packets["history_before", name, mode]
            after = packets["history_after", name, mode]
            assert before["selected"] == after["selected"] == [component.split("::")[0]]
            assert before["diagnostics"]["paired_tests_unavailable"] == after["diagnostics"]["paired_tests_unavailable"] == 1
            assert component not in before["options"]
            if name == "emoji":
                for reason in ("inconsistent_example_prefix", "possible_output_annotation", "ambiguous_presentation_selector"):
                    assert after["diagnostics"][reason] == 1
                assert set(before["options"]) == {"emoji/core.py::emojize", "emoji/core.py::demojize"}
            if mode == "fault":
                found, = after["defects"]
                assert (found["component"], found["test"], found["test_line"]) == (component, test, line)
                assert "Suite collection failed. Replayed the isolated assertion twice." in found["comparison"]
            else:
                assert not after["options"] and not after["defects"]


def test_local_assertions_count_all_release_misses_and_unmatched_control_claims():
    votes = rows("votes", LOCAL_ASSERTIONS)
    plan = json.loads((LOCAL_ASSERTIONS / "plan.json").read_bytes())
    releases = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert releases == {"tomlkit", "pyiso8601", "python-slugify"}
    for seed in plan["seeds"]:
        for arm in ("before", "after"):
            group = [v for v in votes if v["seed"] == seed and v["arm"] == arm]
            assert sum(v["seeded"] for v in group if v["name"] in releases) == 3
            assert not any(v["claimed"] for v in group if v["name"] in releases)
            hits = {v["name"] for v in group if v["hits"]}
            errors = {(v["name"], v["mode"], c) for v in group for c in set(v["claimed"]) - set(v["confirmed"])}
            if arm == "before":
                assert hits == {"yardticket"}
                assert errors == set(product(("glyphcounts",), ("clean", "fault", "control"),
                                             ("glyphcounts/letters.py::symbol", "glyphcounts/letters.py::number")))
            else:
                assert hits == {"yardticket", "glyphcounts", "maplepost"} and not errors


def test_local_assertions_only_endorse_the_independently_reproduced_owner():
    votes = rows("votes", LOCAL_ASSERTIONS)
    causes = json.loads((LOCAL_ASSERTIONS / "causes.json").read_bytes())
    supported = set()
    for case in causes:
        if case["endorsed"]:
            assert case["confirmed"] and case["results"] == [False, True, True]
            supported.add(case["component"])
    assert {"emoji/core.py::emoji_count", "src/tomli_w/_writer.py::dumps"} <= supported
    assert {c for v in votes if v["arm"] == "after" for c in v["confirmed"]} <= supported
    for left, right in zip(votes[::2], votes[1::2], strict=True):
        a, b = (left, right) if left["arm"].endswith("before") else (right, left)
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert b["claimed"] == b["confirmed"]
    for name, component in (("emoji", "emoji/core.py::emoji_count"), ("tomli-w", "src/tomli_w/_writer.py::dumps")):
        target = [v for v in votes if v["name"] == name]
        faults = [v for v in target if v["mode"] == "fault"]
        assert len(target) == 24 and len(faults) == 8
        assert not any(v["hits"] for v in faults if v["arm"] == "history_before")
        assert all(v["confirmed"] == [component] for v in faults if v["arm"] == "history_after")
        prior = Counter(c for v in target if v["arm"] == "history_before" for c in v["claimed"])
        expected = Counter({"emoji/core.py::emojize": 12, "emoji/core.py::demojize": 12}) if name == "emoji" else Counter()
        assert prior == expected


TRIPLET = DATA.parent / "r1_triplet_20261229"
TRIPLET_TARGETS = {
    "pyiso8601": "iso8601/iso8601.py::is_iso8601",
    "python-slugify": "slugify/slugify.py::slugify",
    "tomlkit": "tomlkit/api.py::array",
}


def test_triplet_registration_covers_all_previous_misses_and_new_inputs():
    raw = (TRIPLET / "registration.json").read_bytes()
    assert digest(raw) == "dfbf6379117d29e503799cf9b34fe792c079b1b520518f1a4e17c6dc50a87f77"
    reg = json.loads(raw)
    data = (TRIPLET / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(TRIPLET, plan, reg, "bench/r1-triplet.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "e1391b1675d2c021aee63aa039631c835f91237f"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "e5ddd258b0b9eb9b615d56352e5e7c4e7263638e"
    prior = (LOCAL_ASSERTIONS / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    previous = json.loads(prior)
    known = previous["corpus"] | previous["history"]
    assert plan["history"] == {n: known[n] for n in plan["history"]}
    assert sum(len(c["functions"]) for c in plan["history"].values()) == 9
    assert {k: v for k, v in plan["targets"].items() if v} == {n: [c] for n, c in TRIPLET_TARGETS.items()}
    for seed in previous["seeds"]:
        missed = {c for v in rows("votes", LOCAL_ASSERTIONS) if v["arm"] == "after" and v["seed"] == seed for c in v["missed"]}
        assert missed == set(TRIPLET_TARGETS.values())
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(known) and not plan["cached_packets"]
    for case in plan["corpus"].values():
        edit, = case["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert case["oracle"] == [clean, fault, fault, clean]
        assert len({s["tree"] for s in case["snapshots"].values()}) == 3
    expected = []
    modes = ("clean", "fault", "control")
    for prefix, names in (("", plan["corpus"]), ("history_", plan["history"])):
        expected.extend(product((prefix + "before", prefix + "after"), names, modes, (960023, 960029)))
    expected.extend(product(("history_before", "history_after"), TRIPLET_TARGETS, modes, (960031, 960043)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    _panel_accounting(TRIPLET, "2026-12-29T09:52:19+05:00", 204, 12, packets_expected=84, history_total=24)


def test_triplet_packets_keep_missing_evidence_visible():
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", TRIPLET)}
    for name, component in TRIPLET_TARGETS.items():
        for mode in ("clean", "fault", "control"):
            before = packets["history_before", name, mode]
            after = packets["history_after", name, mode]
            assert component.split("::")[0] in before["selected"] == after["selected"]
            assert not before["options"]
            assert set(after["options"]) == ({component} if mode == "fault" else set())
            if name == "tomlkit":
                assert before["diagnostics"]["unsupported_snapshot_entry"] == len(before["selected"])
                assert after["diagnostics"]["submodule"] == 1
                assert after["diagnostics"]["partial_snapshot_unverified"] > 0
            elif name == "pyiso8601":
                assert after["diagnostics"]["paired_tests_unavailable"] == 1
            if mode != "fault":
                assert not after["defects"]
                continue
            defects = after["defects"]
            assert {item["component"] for item in defects} == {component}
            if name == "pyiso8601":
                row, = defects
                assert row["test_line"] == 248 and "Replayed the isolated assertion twice" in row["comparison"]
            elif name == "python-slugify":
                assert len(defects) > 1
                assert all("assertEqual" in r["comparison"] and "failed twice" in r["comparison"] for r in defects)
            else:
                row, = defects
                assert row["line"] == 175 and "observed '[]'" in row["behavior"]


def test_triplet_transfer_separates_release_and_constructed_hits():
    plan = json.loads((TRIPLET / "plan.json").read_bytes())
    releases = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert releases == {"pycodestyle", "shortuuid", "backoff"}
    votes = rows("votes", TRIPLET)
    for seed in plan["seeds"]:
        for arm in ("before", "after"):
            group = [v for v in votes if v["seed"] == seed and v["arm"] == arm]
            assert len(group) == 18 and all(v["claimed"] == v["confirmed"] for v in group)
            hits = {v["name"] for v in group if v["hits"]}
            assert hits & releases == {"pycodestyle"}
            assert hits - releases == ({"duneclock", "hollowwords", "batchcrate"} if arm == "after" else set())
    for p in rows("packets", TRIPLET):
        if p["name"] in ("shortuuid", "backoff") and p["mode"] == "fault":
            edit, = plan["corpus"][p["name"]]["functions"]
            assert edit["component"].split("::")[0] not in p["selected"]
            assert not p["defects"] and not p["relations"]


def test_triplet_historical_hits_are_stable_and_interventions_are_specific():
    votes = rows("votes", TRIPLET)
    causes = json.loads((TRIPLET / "causes.json").read_bytes())
    endorsed = [c for c in causes if c["endorsed"]]
    assert all(c["confirmed"] and c["results"] == [False, True, True] for c in endorsed)
    assert {c["component"] for c in endorsed} == set(TRIPLET_TARGETS.values()) | {
        component for v in votes if v["arm"] == "after" for component in v["confirmed"]
    }
    for left, right in zip(votes[::2], votes[1::2], strict=True):
        a, b = (left, right) if left["arm"].endswith("before") else (right, left)
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert a["claimed"] == a["confirmed"] and b["claimed"] == b["confirmed"]
        if a["arm"] == "history_before":
            assert not b["missed"]
            if a["mode"] == "fault" and a["name"] in TRIPLET_TARGETS:
                target = TRIPLET_TARGETS[a["name"]]
                assert a["missed"] == b["confirmed"] == [target]
            else:
                assert a["confirmed"] == b["confirmed"]


CALLERS = DATA.parent / "r1_callers_20261229"
CALLER_TARGETS = {"shortuuid": "shortuuid/main.py::int_to_string", "backoff": "backoff/_wait_gen.py::expo"}


def test_callers_registration_and_pairing():
    raw = (CALLERS / "registration.json").read_bytes()
    assert digest(raw) == "72626e67971185ef22b921e9ef8837838cee0f86ebed1ba4d0b5909eacc3fbf9"
    reg = json.loads(raw)
    data = (CALLERS / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(CALLERS, plan, reg, "bench/r1-callers.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "6965c8c1f339e7b192f29b0dc378e01daceb6e83"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "431b8887e3b723d89a0b85a393da9ddb78fc9c38"
    prior = (TRIPLET / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    previous = json.loads(prior)
    known = previous["corpus"] | previous["history"]
    assert plan["history"] == {n: known[n] for n in plan["history"]}
    assert sum(len(c["functions"]) for c in plan["history"].values()) == 11
    assert {k: v for k, v in plan["targets"].items() if v} == {n: [c] for n, c in CALLER_TARGETS.items()}
    for seed in previous["seeds"]:
        missed = {c for v in rows("votes", TRIPLET) if v["arm"] == "after" and v["seed"] == seed for c in v["missed"]}
        assert missed == set(CALLER_TARGETS.values())
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(known) and not plan["cached_packets"]
    for case in plan["corpus"].values():
        edit, = case["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert case["oracle"] == [clean, fault, fault, clean]
        assert len({s["tree"] for s in case["snapshots"].values()}) == 3
    modes = ("clean", "fault", "control")
    expected = list(product(("before", "after"), plan["corpus"], modes, (970023, 970029)))
    arms = ("history_before", "history_after")
    expected.extend(product(arms, plan["history"], modes, (970023, 970029)))
    expected.extend(product(arms, CALLER_TARGETS, modes, (970031, 970043)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    _panel_accounting(CALLERS, "2026-12-29T11:29:09+05:00", 216, 12, packets_expected=96, history_total=26)


def test_callers_packets_require_concrete_evidence_on_fault_only():
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", CALLERS)}
    for name, component in CALLER_TARGETS.items():
        for mode in ("clean", "fault", "control"):
            before = packets["history_before", name, mode]
            after = packets["history_after", name, mode]
            path = component.split("::")[0]
            assert path not in before["selected"] and path in after["selected"]
            assert not before["options"]
            assert set(after["options"]) == ({component} if mode == "fault" else set())
        row, = packets["history_after", name, "fault"]["defects"]
        assert row["component"] == component
        if name == "backoff":
            assert row["test_line"] == 38 and row["test"].endswith("::test_expo_max_value")
            assert "yielded 2 at the failing comparison, expected 1" in row["comparison"]
        else:
            assert "Single digit controls passed" in row["behavior"]
            assert all(row["behavior"].count(f"in base {base}") == 2 for base in (3, 4))


def test_callers_transfer_separates_releases_from_constructed_projects():
    plan = json.loads((CALLERS / "plan.json").read_bytes())
    releases = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert releases == {"colorama", "pyflakes", "xlrd"}
    votes = rows("votes", CALLERS)
    for seed in plan["seeds"]:
        for arm in ("before", "after"):
            group = [v for v in votes if v["seed"] == seed and v["arm"] == arm]
            assert len(group) == 18 and all(v["claimed"] == v["confirmed"] for v in group)
            hits = {v["name"] for v in group if v["hits"]}
            assert not hits & releases
            assert hits == ({"cindersteps", "glyphmeter", "lanternrows"} if arm == "after" else {"cindersteps"})
    for p in rows("packets", CALLERS):
        if p["name"] in releases and p["mode"] == "fault":
            edit, = plan["corpus"][p["name"]]["functions"]
            assert (edit["component"].split("::")[0] in p["selected"]) == (p["name"] != "xlrd")
            assert not p["defects"] and not p["relations"]


def test_callers_historical_hits_are_stable_and_interventions_are_specific():
    votes = rows("votes", CALLERS)
    causes = json.loads((CALLERS / "causes.json").read_bytes())
    endorsed = [c for c in causes if c["endorsed"]]
    assert all(c["confirmed"] and c["results"] == [False, True, True] for c in endorsed)
    assert {c["component"] for c in endorsed} == set(CALLER_TARGETS.values()) | {
        component for v in votes if v["arm"] == "after" for component in v["confirmed"]
    }
    for left, right in zip(votes[::2], votes[1::2], strict=True):
        a, b = (left, right) if left["arm"].endswith("before") else (right, left)
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert a["claimed"] == a["confirmed"] and b["claimed"] == b["confirmed"]
        if a["arm"] == "history_before":
            assert not b["missed"]
            if a["mode"] == "fault" and a["name"] in CALLER_TARGETS:
                target = CALLER_TARGETS[a["name"]]
                assert a["missed"] == b["confirmed"] == [target]
            else:
                assert a["confirmed"] == b["confirmed"]


DOC_INPUTS = DATA.parent / "r1_docinputs_20261229"
DOC_TARGETS = {
    "colorama": "colorama/ansi.py::clear_line",
    "pyflakes": "pyflakes/api.py::iterSourceCode",
    "xlrd": "xlrd/formula.py::colname",
}


def test_documented_inputs_registration_covers_previous_misses():
    raw = (DOC_INPUTS / "registration.json").read_bytes()
    assert digest(raw) == "777ad62748d6365b92ec6d4ce98f4bedc3b70c62f47e11a339379e1911cfb20d"
    reg = json.loads(raw)
    data = (DOC_INPUTS / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(DOC_INPUTS, plan, reg, "bench/r1-docinputs.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "0247c6674e49396fea89d0bb226e196d27f95243"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "44c9df977fd1dbfdc87a72d0d9bf8ffb7011ad60"
    prior = (CALLERS / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    previous = json.loads(prior)
    known = previous["corpus"] | previous["history"]
    assert plan["history"] == {n: known[n] for n in plan["history"]}
    assert sum(len(c["functions"]) for c in plan["history"].values()) == 12
    assert {k: v for k, v in plan["targets"].items() if v} == {n: [c] for n, c in DOC_TARGETS.items()}
    for seed in previous["seeds"]:
        missed = {c for v in rows("votes", CALLERS) if v["arm"] == "after" and v["seed"] == seed for c in v["missed"]}
        assert missed == set(DOC_TARGETS.values())
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(known) and not plan["cached_packets"]
    for case in plan["corpus"].values():
        edit, = case["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert case["oracle"] == [clean, fault, fault, clean]
        assert len({s["tree"] for s in case["snapshots"].values()}) == 3
    modes = ("clean", "fault", "control")
    expected = list(product(("before", "after"), plan["corpus"], modes, (980023, 980029)))
    arms = ("history_before", "history_after")
    expected.extend(product(arms, plan["history"], modes, (980023, 980029)))
    expected.extend(product(arms, DOC_TARGETS, modes, (980031, 980043)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    _panel_accounting(DOC_INPUTS, "2026-12-29T18:44:11+05:00", 240, 12, packets_expected=102, history_total=30)


def test_documented_inputs_separate_missing_selection_from_missing_comparison():
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", DOC_INPUTS)}
    for name, component in DOC_TARGETS.items():
        path = component.split("::")[0]
        for mode in ("clean", "fault", "control"):
            before = packets["history_before", name, mode]
            after = packets["history_after", name, mode]
            assert (path in before["selected"]) == (name != "xlrd")
            assert path in after["selected"] and not before["options"]
            assert set(after["options"]) == ({component} if mode == "fault" else set())
        row, = packets["history_after", name, "fault"]["defects"]
        assert row["component"] == component
        if name == "colorama":
            assert "ESC [ mode K" in row["comparison"] and "0, 1, 2" in row["comparison"]
        elif name == "pyflakes":
            assert "nested/unit.py" in row["comparison"] and "bare filename control passed" in row["comparison"]
        else:
            assert "control 7 => 'H' passed" in row["comparison"] and "27 => 'AB'" in row["comparison"]


def test_documented_inputs_transfer_keeps_release_misses_visible():
    plan = json.loads((DOC_INPUTS / "plan.json").read_bytes())
    releases = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert releases == {"XlsxWriter", "pyproject-hooks", "termcolor"}
    votes = rows("votes", DOC_INPUTS)
    for seed in plan["seeds"]:
        for arm in ("before", "after"):
            group = [v for v in votes if v["seed"] == seed and v["arm"] == arm]
            assert len(group) == 18 and all(v["claimed"] == v["confirmed"] for v in group)
            hits = {v["name"] for v in group if v["hits"]}
            assert hits & releases == {"termcolor"}
            assert hits - releases == ({"footpathbox", "prismterm", "radixkey"} if arm == "after" else set())
    for p in rows("packets", DOC_INPUTS):
        if p["name"] in {"XlsxWriter", "pyproject-hooks"} and p["mode"] == "fault":
            edit, = plan["corpus"][p["name"]]["functions"]
            assert edit["component"].split("::")[0] not in p["selected"]
            assert not p["defects"] and not p["relations"]
            if p["name"] == "XlsxWriter":
                assert p["diagnostics"]["probe_error"] > 0


def test_documented_inputs_historical_hits_are_stable_and_interventions_are_specific():
    votes = rows("votes", DOC_INPUTS)
    causes = json.loads((DOC_INPUTS / "causes.json").read_bytes())
    endorsed = [c for c in causes if c["endorsed"]]
    assert all(c["confirmed"] and c["results"] == [False, True, True] for c in endorsed)
    assert {c["component"] for c in endorsed} == set(DOC_TARGETS.values()) | {
        component for v in votes if v["arm"] == "after" for component in v["confirmed"]
    }
    for left, right in zip(votes[::2], votes[1::2], strict=True):
        a, b = (left, right) if left["arm"].endswith("before") else (right, left)
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert a["claimed"] == a["confirmed"] and b["claimed"] == b["confirmed"]
        if a["arm"] == "history_before":
            assert not b["missed"]
            if a["mode"] == "fault" and a["name"] in DOC_TARGETS:
                target = DOC_TARGETS[a["name"]]
                assert a["missed"] == b["confirmed"] == [target]
            else:
                assert a["confirmed"] == b["confirmed"]


PATHCOLS = DATA.parent / "r1_pathcols_20261229"
PATH_TARGETS = {
    "XlsxWriter": "xlsxwriter/utility.py::xl_col_to_name",
    "pyproject-hooks": "src/pyproject_hooks/_impl.py::norm_and_check",
}


def test_table_paths_registration_covers_previous_misses():
    raw = (PATHCOLS / "registration.json").read_bytes()
    assert digest(raw) == "b1948f630456b44423d2c9d42de875c4c065344674915861a6db4dc99dcf92e9"
    reg = json.loads(raw)
    data = (PATHCOLS / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(PATHCOLS, plan, reg, "bench/r1-pathcols.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "9d0127e8d9d3141527438ca404045f3afa7d51ac"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "cd34e7f733d24719eafa37866d6e36ee84a98e6c"
    prior = (DOC_INPUTS / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    previous = json.loads(prior)
    known = previous["corpus"] | previous["history"]
    assert plan["history"] == {n: known[n] for n in plan["history"]}
    assert sum(len(c["functions"]) for c in plan["history"].values()) == 11
    assert {k: v for k, v in plan["targets"].items() if v} == {n: [c] for n, c in PATH_TARGETS.items()}
    for seed in previous["seeds"]:
        missed = {c for v in rows("votes", DOC_INPUTS) if v["arm"] == "after" and v["seed"] == seed for c in v["missed"]}
        assert missed == set(PATH_TARGETS.values())
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(known) and not plan["cached_packets"]
    for case in plan["corpus"].values():
        edit, = case["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert case["oracle"] == [clean, fault, fault, clean]
        assert len({s["tree"] for s in case["snapshots"].values()}) == 3
    modes = ("clean", "fault", "control")
    expected = list(product(("before", "after"), plan["corpus"], modes, (990023, 990029)))
    arms = ("history_before", "history_after")
    expected.extend(product(arms, plan["history"], modes, (990023, 990029)))
    expected.extend(product(arms, PATH_TARGETS, modes, (990031, 990043)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    _panel_accounting(PATHCOLS, "2026-12-29T20:42:36+05:00", 216, 12, packets_expected=96, history_total=26)


def test_table_paths_pair_the_omitted_modules_and_confirm_only_on_the_edit():
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", PATHCOLS)}
    for name, component in PATH_TARGETS.items():
        path = component.split("::")[0]
        for mode in ("clean", "fault", "control"):
            before = packets["history_before", name, mode]
            after = packets["history_after", name, mode]
            assert path not in before["selected"] and not before["options"]
            assert path in after["selected"]
            assert after["options"] == ([component] if mode == "fault" else [])
        row, = packets["history_after", name, "fault"]["defects"]
        assert row["component"] == component
        if name == "XlsxWriter":
            assert row["test_line"] == 49 and "xl_col_to_name(254)" in row["behavior"]
            assert "Required 'IU', returned 'UI'" in row["comparison"]
        else:
            assert "left/leaf" in row["comparison"] and "right/leaf" in row["comparison"]
            assert "root/leaf (expected root/left/leaf)" in row["comparison"]


def test_table_paths_separate_transfer_and_controlled_gains():
    plan = json.loads((PATHCOLS / "plan.json").read_bytes())
    releases = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert releases == {"xlwt", "jmespath.py", "iniconfig"}
    votes = rows("votes", PATHCOLS)
    for seed in plan["seeds"]:
        for arm in ("before", "after"):
            group = [v for v in votes if v["seed"] == seed and v["arm"] == arm]
            assert len(group) == 18 and all(v["claimed"] == v["confirmed"] for v in group)
            hits = {v["name"] for v in group if v["hits"]}
            assert hits & releases == {"iniconfig", "jmespath.py"}
            assert hits - releases == ({"branchroute", "ranktiles", "leafmark"} if arm == "after" else {"leafmark"})
    for p in rows("packets", PATHCOLS):
        if p["name"] == "xlwt" and p["mode"] == "fault":
            assert "xlwt/Utils.py" not in p["selected"]
            assert not p["defects"] and not p["relations"]
            assert p["diagnostics"]["probe_error"] > 0


def test_table_paths_historical_hits_are_stable_and_interventions_are_specific():
    votes = rows("votes", PATHCOLS)
    causes = json.loads((PATHCOLS / "causes.json").read_bytes())
    endorsed = [c for c in causes if c["endorsed"]]
    assert all(c["confirmed"] and c["results"] == [False, True, True] for c in endorsed)
    assert {c["component"] for c in endorsed} == set(PATH_TARGETS.values()) | {
        component for v in votes if v["arm"] == "after" for component in v["confirmed"]
    }
    for left, right in zip(votes[::2], votes[1::2], strict=True):
        a, b = (left, right) if left["arm"].endswith("before") else (right, left)
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert a["claimed"] == a["confirmed"] and b["claimed"] == b["confirmed"]
        if a["arm"] == "history_before":
            assert not b["missed"]
            if a["mode"] == "fault" and a["name"] in PATH_TARGETS:
                target = PATH_TARGETS[a["name"]]
                assert a["missed"] == b["confirmed"] == [target]
            else:
                assert a["confirmed"] == b["confirmed"]


CELLREFS = DATA.parent / "r1_cellrefs_20261229"
CELL_TARGETS = {"xlwt": "xlwt/Utils.py::rowcol_to_cell"}


def test_a1_columns_registration_covers_previous_misses():
    raw = (CELLREFS / "registration.json").read_bytes()
    assert digest(raw) == "53ec705aa6d569a7d65676bfeb8dd1bc988e63038fb20724bd2afe104bf509fd"
    reg = json.loads(raw)
    data = (CELLREFS / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(CELLREFS, plan, reg, "bench/r1-cellrefs.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "7f7c21f81a2577edf6459ea81168caab7f5ca574"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "bd46fd458b998bb4ee37f23de45b766a6acf32a4"
    prior = (PATHCOLS / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    previous = json.loads(prior)
    known = previous["corpus"] | previous["history"]
    assert plan["history"] == {n: known[n] for n in plan["history"]}
    assert sum(len(c["functions"]) for c in plan["history"].values()) == 14
    assert {k: v for k, v in plan["targets"].items() if v} == {n: [c] for n, c in CELL_TARGETS.items()}
    for seed in previous["seeds"]:
        missed = {c for v in rows("votes", PATHCOLS) if v["arm"] == "after" and v["seed"] == seed for c in v["missed"]}
        assert missed == set(CELL_TARGETS.values())
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(known) and not plan["cached_packets"]
    for case in plan["corpus"].values():
        edit, = case["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert case["oracle"] == [clean, fault, fault, clean]
        assert len({s["tree"] for s in case["snapshots"].values()}) == 3
    modes = ("clean", "fault", "control")
    expected = list(product(("before", "after"), plan["corpus"], modes, (1000023, 1000029)))
    arms = ("history_before", "history_after")
    expected.extend(product(arms, plan["history"], modes, (1000023, 1000029)))
    expected.extend(product(arms, CELL_TARGETS, modes, (1000031, 1000043)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    _panel_accounting(CELLREFS, "2026-12-29T23:36:35+05:00", 240, 12, packets_expected=114, history_total=30)


def test_a1_columns_require_replayed_adjacent_reversals_on_the_edited_root():
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", CELLREFS)}
    for mode in ("clean", "fault", "control"):
        before = packets["history_before", "xlwt", mode]
        after = packets["history_after", "xlwt", mode]
        assert "xlwt/Utils.py" not in before["selected"] and not before["options"]
        assert "xlwt/Utils.py" in after["selected"]
        assert after["options"] == ([CELL_TARGETS["xlwt"]] if mode == "fault" else [])
        assert before["diagnostics"]["probe_error"] == after["diagnostics"]["probe_error"] == 3
    row, = packets["history_after", "xlwt", "fault"]["defects"]
    assert row["component"] == CELL_TARGETS["xlwt"]
    assert all(f"rowcol_to_cell(0, {col})" in row["behavior"] for col in (27, 28))
    assert "['AB1', 'AC1']" in row["comparison"] and "['BA1', 'CA1']" in row["comparison"]
    assert "Z1 to AA1 controls passed" in row["comparison"]


def test_a1_columns_separate_controlled_gains_and_unresolved_public_projects():
    plan = json.loads((CELLREFS / "plan.json").read_bytes())
    public = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert public == {"pylightxl", "python-a1-notation-converter", "int-to-a1"}
    votes = rows("votes", CELLREFS)
    for seed in plan["seeds"]:
        for arm in ("before", "after"):
            group = [v for v in votes if v["seed"] == seed and v["arm"] == arm]
            assert len(group) == 18 and all(v["claimed"] == v["confirmed"] for v in group)
            hits = {v["name"] for v in group if v["hits"]}
            assert hits == ({"tilecodes", "cellroute", "gridstamp"} if arm == "after" else {"gridstamp"})
    for p in rows("packets", CELLREFS):
        if p["name"] in public and p["mode"] == "fault":
            edit, = plan["corpus"][p["name"]]["functions"]
            selected = edit["component"].split("::")[0] in p["selected"]
            assert selected == (p["name"] != "int-to-a1")
            assert not p["defects"] and not p["relations"]


def test_a1_columns_historical_hits_are_stable_and_interventions_are_specific():
    votes = rows("votes", CELLREFS)
    causes = json.loads((CELLREFS / "causes.json").read_bytes())
    endorsed = [c for c in causes if c["endorsed"]]
    assert all(c["confirmed"] and c["results"] == [False, True, True] for c in endorsed)
    assert {c["component"] for c in endorsed} == set(CELL_TARGETS.values()) | {
        component for v in votes if v["arm"] == "after" for component in v["confirmed"]
    }
    for left, right in zip(votes[::2], votes[1::2], strict=True):
        a, b = (left, right) if left["arm"].endswith("before") else (right, left)
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert a["claimed"] == a["confirmed"] and b["claimed"] == b["confirmed"]
        if a["arm"] == "history_before":
            assert not b["missed"]
            if a["mode"] == "fault" and a["name"] in CELL_TARGETS:
                target = CELL_TARGETS[a["name"]]
                assert a["missed"] == b["confirmed"] == [target]
            else:
                assert a["confirmed"] == b["confirmed"]


SHEETOPS = DATA.parent / "r1_sheetops_20261230"
SHEET_TARGETS = {
    "int-to-a1": "int_to_a1.py::int_to_a1",
    "pylightxl": "pylightxl/pylightxl.py::utility_index2address",
    "python-a1-notation-converter": "src/a1_notation_converter/a1_converter.py::column_row_to_a1",
}


def test_sheet_contracts_registration_covers_previous_misses():
    raw = (SHEETOPS / "registration.json").read_bytes()
    assert digest(raw) == "2117c10f03cda5bc39ca393cfe09e082e31e5f4baca6477b9928e4a00c3c9b41"
    reg = json.loads(raw)
    data = (SHEETOPS / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(SHEETOPS, plan, reg, "bench/r1-sheetops.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "a272dfc05b3e68f50c4969ba0a5382aa96c3304b"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "3dc7f0b571ed623c60173810c3258cab9b94c917"
    prior = (CELLREFS / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    previous = json.loads(prior)
    known = previous["corpus"] | previous["history"]
    assert plan["history"] == {n: known[n] for n in plan["history"]}
    assert sum(len(c["functions"]) for c in plan["history"].values()) == 17
    assert {k: v for k, v in plan["targets"].items() if v} == {n: [c] for n, c in SHEET_TARGETS.items()}
    for seed in previous["seeds"]:
        missed = {c for v in rows("votes", CELLREFS) if v["arm"] == "after" and v["seed"] == seed for c in v["missed"]}
        assert missed == set(SHEET_TARGETS.values())
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(known) and not plan["cached_packets"]
    for case in plan["corpus"].values():
        edit, = case["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert case["oracle"] == [clean, fault, fault, clean]
        assert len({s["tree"] for s in case["snapshots"].values()}) == 3
    modes = ("clean", "fault", "control")
    expected = list(product(("before", "after"), plan["corpus"], modes, (1010023, 1010029)))
    arms = ("history_before", "history_after")
    expected.extend(product(arms, plan["history"], modes, (1010023, 1010029)))
    expected.extend(product(arms, SHEET_TARGETS, modes, (1010031, 1010043)))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    _panel_accounting(SHEETOPS, "2026-12-30T10:08:08+05:00", 300, 12, packets_expected=132, history_total=40)


def test_sheet_contracts_observe_the_actual_assembly_and_keep_inference_separate():
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", SHEETOPS)}
    for name, target in SHEET_TARGETS.items():
        path = target.split("::")[0]
        for mode in ("clean", "fault", "control"):
            a = packets["history_before", name, mode]
            b = packets["history_after", name, mode]
            assert (path in a["selected"]) == (name != "int-to-a1")
            assert path in b["selected"] and not a["options"]
            assert b["options"] == ([target] if mode == "fault" else [])
            if mode != "fault":
                assert not b["relations"]
                continue
            if name == "python-a1-notation-converter":
                assert b["relations"] == [target] and not b["defects"]
                assert b["ballot"]["R1"][0] == target
            else:
                defect, = b["defects"]
                assert not b["relations"] and defect["component"] == target
                evidence = "ASCII uppercase alphabet" if name == "int-to-a1" else "utility_num2columnletters returned AB and AC"
                assert evidence in defect["behavior"]


def test_sheet_contracts_separate_public_misses_and_propagated_failures():
    plan = json.loads((SHEETOPS / "plan.json").read_bytes())
    public = {n for n, c in plan["corpus"].items() if not c["project"].startswith("controlled/")}
    assert public == {"A1notation", "a1col", "pyxlsb"}
    votes = rows("votes", SHEETOPS)
    for seed in plan["seeds"]:
        for arm in ("before", "after"):
            group = [v for v in votes if v["seed"] == seed and v["arm"] == arm]
            assert len(group) == 18
            assert {v["name"] for v in group if v["hits"] and v["name"] in public} == {"a1col"}
            assert {v["name"] for v in group if v["missed"] and v["name"] in public} == {"A1notation", "pyxlsb"}
            assert {v["name"] for v in group if v["hits"] and v["name"] not in public} == (
                {"runletters", "bookaxes", "tilecoord"} if arm == "after" else set()
            )
            for v in group:
                unmatched = set(v["claimed"]) - set(v["confirmed"])
                if v["name"] == "a1col" and v["mode"] == "fault":
                    assert unmatched == {"src/a1col/_columns.py::index0_to_column", "src/a1col/_r1c1.py::r1c1_to_a1"}
                else:
                    assert not unmatched
    for p in rows("packets", SHEETOPS):
        if p["name"] in {"A1notation", "pyxlsb"}:
            edit, = plan["corpus"][p["name"]]["functions"]
            assert edit["component"].split("::")[0] not in p["selected"]


def test_sheet_contracts_check_every_historical_pair_and_replay_the_single_edit():
    votes = rows("votes", SHEETOPS)
    causes = json.loads((SHEETOPS / "causes.json").read_bytes())
    endorsed = [c for c in causes if c["endorsed"]]
    assert all(c["confirmed"] and c["results"] == [False, True, True] for c in endorsed)
    assert {c["component"] for c in endorsed} == set(SHEET_TARGETS.values()) | {
        component for v in votes if v["arm"] == "after" for component in v["confirmed"]
    }
    for left, right in zip(votes[::2], votes[1::2], strict=True):
        a, b = (left, right) if left["arm"].endswith("before") else (right, left)
        assert set(a["confirmed"]) <= set(b["confirmed"])
        if a["arm"] == "history_before":
            assert not b["missed"]
            assert a["claimed"] == a["confirmed"] and b["claimed"] == b["confirmed"]
            if a["mode"] == "fault" and a["name"] in SHEET_TARGETS:
                assert a["missed"] == b["confirmed"] == [SHEET_TARGETS[a["name"]]]
            else:
                assert a["confirmed"] == b["confirmed"]


ROOTCASE = DATA.parent / "r1_rootcase_20261230"
ROOT_TARGET = "main.py::convert"
ROOTTEXT = DATA.parent / "r1_roottext_20261230"
DISPLAY = "htmlelements/utils.py::html"


def _check_root_trial(root, prior, name, registration, revision, seeds, extra):
    raw = (root / "registration.json").read_bytes()
    assert digest(raw) == registration
    reg = json.loads(raw)
    data = (root / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(root, plan, reg, f"bench/r1-{name}.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "b9c5f9286acd4f22e195692445e24e0478d857d8"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == revision
    prior = (prior / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    previous = json.loads(prior)
    known = previous["corpus"] | previous["history"]
    assert plan["history"] == {n: known[n] for n in plan["history"]}
    assert {k: v for k, v in plan["targets"].items() if v} == {"A1notation": [ROOT_TARGET]}
    assert set(plan["new"]) == set(plan["corpus"])
    assert set(plan["new"]).isdisjoint(known) and not plan["cached_packets"]
    for case in plan["corpus"].values():
        edit, = case["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert case["oracle"] == [clean, fault, fault, clean]
        assert len({s["tree"] for s in case["snapshots"].values()}) == 3
    modes = ("clean", "fault", "control")
    expected = list(product(("before", "after"), plan["corpus"], modes, seeds))
    arms = ("history_before", "history_after")
    expected.extend(product(arms, plan["history"], modes, seeds))
    expected.extend(product(arms, ["A1notation"], modes, extra))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[1:] == b[1:] and a[0] != b[0]
    return plan, previous


def test_root_case_registration_and_disjoint_panels():
    plan, previous = _check_root_trial(
        ROOTCASE, SHEETOPS, "rootcase", "874ee27fa57932ab38a7ca0a15e2eebc2ea6d2018b762d2f4b9380eaf3e5ba96",
        "9cb24be0bc6dfc3c6487398d086fdc7c25e9ab25", (1020023, 1020029), (1020031, 1020043),
    )
    assert len(plan["new"]) == 6
    assert plan["unresolved"] == ["pyxlsb/__init__.py::convert_date"]
    for seed in previous["seeds"]:
        missed = {c for v in rows("votes", SHEETOPS) if v["arm"] == "after" and v["seed"] == seed for c in v["missed"]}
        assert missed == {ROOT_TARGET, *plan["unresolved"]}
    _panel_accounting(ROOTCASE, "2026-12-30T13:48:54+05:00", 156, 12, packets_expected=72, history_total=14)


def _check_root_effect(root):
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", root)}
    assert not packets["history_before", "A1notation", "fault"]["selected"]
    packet = packets["history_after", "A1notation", "fault"]
    assert packet["selected"] == ["main.py"]
    defect, = packet["defects"]
    assert (defect["component"], defect["line"]) == (ROOT_TARGET, 12)
    assert (defect["test"], defect["test_line"]) == ("test.py::A1NotationTest::test_convert", 20)
    assert "convert(28)" in defect["behavior"] and "returned 'BA'" in defect["behavior"]
    causes = json.loads((root / "causes.json").read_bytes())
    cause, = [c for c in causes if c["name"] == "A1notation"]
    assert cause["confirmed"] and cause["endorsed"] and cause["results"] == [False, True, True]
    votes = rows("votes", root)
    added = []
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert set(a["confirmed"]) <= set(b["confirmed"])
        if a["name"] == "A1notation":
            assert not a["claimed"]
            assert b["claimed"] == b["confirmed"] == ([ROOT_TARGET] if b["mode"] == "fault" else [])
        extra = (set(b["claimed"]) - set(b["confirmed"])) - (set(a["claimed"]) - set(a["confirmed"]))
        if extra:
            added.append((a["slot"], b["slot"], sorted(extra)))
    return votes, added


def test_root_case_rejects_added_unmatched_claims_despite_target_hits():
    votes, added = _check_root_effect(ROOTCASE)
    assert (20, 19, [DISPLAY]) in added
    fresh = [v for v in votes if v["arm"] in {"before", "after"}]
    for arm, hits, unmatched in (("before", 2, 2), ("after", 8, 4)):
        group = [v for v in fresh if v["arm"] == arm]
        assert sum(v["hits"] for v in group) == hits
        assert [n for v in group for n in set(v["claimed"]) - set(v["confirmed"])] == [DISPLAY] * unmatched
        assert {"durationpy", "fibonacci-calculator"} <= {v["name"] for v in group if v["missed"]}


def test_root_text_corrective_registration_uses_new_panel():
    plan, previous = _check_root_trial(
        ROOTTEXT, ROOTCASE, "roottext", "ae0941519c553e3c7584af88fc1fc3b797fd44a43fc657483c3f7a37eb281186",
        "b6778e9975e7e08a56425b9c0f8b420f442b3d40", (1030023, 1030029), (1030031, 1030043),
    )
    assert len(plan["new"]) == 5 and not plan["unresolved"]
    assert set(plan["history"]) == {"A1notation", "python-htmlelements"}
    assert plan["client"] == previous["client"]
    assert {v["response_id"] for v in rows("votes", ROOTCASE)}.isdisjoint(v["response_id"] for v in rows("votes", ROOTTEXT))
    _panel_accounting(ROOTTEXT, "2026-12-30T19:14:17+05:00", 96, 10, packets_expected=42, history_total=6)


def test_root_text_keeps_independent_evidence_and_display_uncertainty():
    votes, added = _check_root_effect(ROOTTEXT)
    assert not added
    fixed = [v for v in votes if v["arm"].endswith("after")]
    assert not any(DISPLAY in v["claimed"] for v in fixed)
    assert sum(v["hits"] for v in fixed if v["name"] == "python-htmlelements") == 2
    checks = [p for p in rows("packets", ROOTTEXT) if p["arm"].endswith("after")]
    for p in checks:
        if p["name"] in {"python-htmlelements", "signaltext"}:
            assert p["diagnostics"]["representation_only"] == 1
            assert DISPLAY not in p["options"] and "notice.py::heading" not in p["options"]
    replay, = [p for p in checks if p["diagnostics"].get("replay_failed")]
    assert (replay["name"], replay["mode"], replay["options"]) == ("A1notation", "control", [])
    uncertain = [v for v in fixed if v["name"] == "A1notation" and v["mode"] == "control"]
    assert len(uncertain) == 4 and not any(v["controls_ok"] or v["expanded"] for v in uncertain)
    for seed in (1030023, 1030029):
        current = [v for v in fixed if v["arm"] == "after" and v["seed"] == seed]
        assert {v["name"] for v in current if v["hits"]} == {"decamelize", "tocamelcase", "signaltext", "daycount"}
        assert [v["name"] for v in current if v["missed"]] == ["truncate"]
        assert not any(set(v["claimed"]) - set(v["confirmed"]) for v in current)


CALLMODULE = DATA.parent / "r1_callmodule_20261230"
CALLABLE_TARGET = "truncate.py::truncate"


def test_callable_module_panel_and_registration():
    raw = (CALLMODULE / "registration.json").read_bytes()
    assert digest(raw) == "c5af64987c742c84bcbef4e1eb9e0acb0cea7e1ab650336eb1d27ec705e8bc24"
    reg = json.loads(raw)
    data = (CALLMODULE / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(CALLMODULE, plan, reg, "bench/r1-callmodule.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "c027224a3fc76f53245f2cc792e2af4ab80ffa3a"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "58e9bf529e03aa48da9bad0de0427475bb87b09c"
    prior = (ROOTTEXT / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    earlier = json.loads(prior)
    assert plan["client"] == earlier["client"]
    assert plan["history"] == {"truncate": earlier["corpus"]["truncate"]}
    assert plan["targets"] == {"truncate": [CALLABLE_TARGET]}
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(earlier["corpus"] | earlier["history"])
    for example in plan["corpus"].values():
        edit, = example["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert example["oracle"] == [clean, fault, fault, clean]
    all_trees = plan["corpus"] | plan["history"]
    assert len({s["tree"] for c in all_trees.values() for s in c["snapshots"].values()}) == 21
    assert not plan["cached_packets"]
    modes = ("clean", "fault", "control")
    seeds = (1040023, 1040029)
    order = list(product(("before", "after"), plan["corpus"], modes, seeds))
    order.extend(product(("history_before", "history_after"), ["truncate"], modes, (*seeds, 1040031, 1040043)))
    assert Counter(map(tuple, plan["order"])) == Counter(order)
    assert {v["response_id"] for v in rows("votes", ROOTTEXT)}.isdisjoint(v["response_id"] for v in rows("votes", CALLMODULE))
    _panel_accounting(CALLMODULE, "2026-12-30T21:40:23+05:00", 96, 12, packets_expected=42, history_total=4)


def test_callable_module_replays_the_earlier_miss_without_a_reference():
    prior = rows("votes", ROOTTEXT)
    assert [v["missed"] for v in prior if v["arm"] == "after" and v["missed"]] == [[CALLABLE_TARGET]] * 2
    packets = {(p["arm"], p["mode"]): p for p in rows("packets", CALLMODULE) if p["name"] == "truncate"}
    assert not packets["history_before", "fault"]["selected"]
    current = packets["history_after", "fault"]
    assert current["selected"] == ["truncate.py"]
    assert current["diagnostics"]["module_origin_mismatch"] == 1
    assert {r["component"] for r in current["defects"]} == {CALLABLE_TARGET}
    assert all(r["test_line"] in {7, 11} and r["line"] == 3 for r in current["defects"])
    assert any("returned 'heqing...'" in r["behavior"] for r in current["defects"])
    votes = [v for v in rows("votes", CALLMODULE) if v["name"] == "truncate"]
    assert sum(v["hits"] for v in votes if v["arm"] == "history_after") == 4
    assert not any(v["claimed"] for v in votes if v["arm"] == "history_before" or v["mode"] != "fault")
    assert sum(v["controls_ok"] for v in votes if v["arm"] == "history_after") == 8
    causes = json.loads((CALLMODULE / "causes.json").read_bytes())
    supported = [c for c in causes if c["endorsed"] and c["confirmed"]]
    assert any(c["component"] == CALLABLE_TARGET and c["results"] == [False, True, True] for c in supported)


def test_callable_module_separates_fresh_positives_and_competing_exports():
    votes = rows("votes", CALLMODULE)
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[key] == b[key] for key in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert set(b["claimed"]) - set(b["confirmed"]) <= set(a["claimed"]) - set(a["confirmed"])
    for packet in rows("packets", CALLMODULE):
        if packet["name"] == "sidelamp":
            assert "sidelamp.py" not in packet["selected"]
    for seed in (1040023, 1040029):
        for arm in ("before", "after"):
            group = [v for v in votes if v["arm"] == arm and v["seed"] == seed]
            expected = {"base62", "sidelamp"}
            if arm == "after":
                expected.update(("edgepad", "rotalabel"))
            assert {v["name"] for v in group if v["hits"]} == expected
            assert all(v["claimed"] == v["confirmed"] for v in group)
            assert {"python-stringcase", "python-titlecase"} <= {v["name"] for v in group if v["missed"]}


LISTRESULT = DATA.parent / "r1_listresult_20261231"
LIST_TARGET = "fibonacci.py::sequence_calc"


def test_saved_list_panel_and_registration():
    raw = (LISTRESULT / "registration.json").read_bytes()
    assert digest(raw) == "10d8369909e4a30de93f2fa967f06c4005ad50e988b94884a739e2dde6e8963b"
    reg = json.loads(raw)
    data = (LISTRESULT / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(LISTRESULT, plan, reg, "bench/r1-listresult.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "9b8d12ff0f4fd111f172fa8a0f5ca636c39090f0"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "9e6ea148ec71f7b139c4ff68bd4d5929caf039f9"
    prior = (ROOTCASE / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    earlier = json.loads(prior)
    assert plan["client"] == earlier["client"]
    assert plan["history"] == {"fibonacci-calculator": earlier["corpus"]["fibonacci-calculator"]}
    assert plan["targets"] == {"fibonacci-calculator": [LIST_TARGET]}
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(earlier["corpus"] | earlier["history"])
    for example in plan["corpus"].values():
        edit, = example["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert example["oracle"] == [clean, fault, fault, clean]
    all_trees = plan["corpus"] | plan["history"]
    assert len({s["tree"] for c in all_trees.values() for s in c["snapshots"].values()}) == 21
    assert not plan["cached_packets"]
    modes = ("clean", "fault", "control")
    seeds = (1050023, 1050029)
    order = list(product(("before", "after"), plan["corpus"], modes, seeds))
    order.extend(product(("history_before", "history_after"), ["fibonacci-calculator"], modes, (*seeds, 1050031, 1050043)))
    assert Counter(map(tuple, plan["order"])) == Counter(order)
    assert {v["response_id"] for v in rows("votes", ROOTCASE)}.isdisjoint(v["response_id"] for v in rows("votes", LISTRESULT))
    _panel_accounting(LISTRESULT, "2026-12-31T01:25:49+05:00", 96, 12, packets_expected=42, history_total=4)


def test_saved_list_replays_the_previous_miss_and_retains_the_leading_zero_on_controls():
    name = "fibonacci-calculator"
    prior = [v for v in rows("votes", ROOTCASE) if v["arm"] == "after" and v["name"] == name and v["mode"] == "fault"]
    assert [v["missed"] for v in prior] == [[LIST_TARGET]] * 2
    packets = {(p["arm"], p["mode"]): p for p in rows("packets", LISTRESULT) if p["name"] == name}
    assert not packets["history_before", "fault"]["selected"]
    current = packets["history_after", "fault"]
    assert current["selected"] == ["fibonacci.py"]
    defect, = current["defects"]
    assert (defect["component"], defect["line"], defect["test_line"]) == (LIST_TARGET, 9, 8)
    assert "sequence_calc(10) at line 7" in defect["behavior"]
    assert "returned [1, 1, 2, 3, 5, 8, 13, 21, 34]" in defect["behavior"]
    votes = [v for v in rows("votes", LISTRESULT) if v["name"] == name]
    assert sum(v["hits"] for v in votes if v["arm"] == "history_after") == 4
    assert not any(v["claimed"] for v in votes if v["arm"] == "history_before" or v["mode"] != "fault")
    assert sum(v["controls_ok"] for v in votes if v["arm"] == "history_after") == 8
    causes = json.loads((LISTRESULT / "causes.json").read_bytes())
    supported = [c for c in causes if c["endorsed"] and c["confirmed"]]
    assert any(c["component"] == LIST_TARGET and c["results"] == [False, True, True] for c in supported)


def test_saved_list_transfer_and_ambiguous_cases_on_each_seed():
    votes = rows("votes", LISTRESULT)
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[key] == b[key] for key in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert a["claimed"] == a["confirmed"] and b["claimed"] == b["confirmed"]
    for packet in rows("packets", LISTRESULT):
        if packet["name"] == "trailbox":
            assert "mirrors.py" not in packet["selected"]
    for seed in (1050023, 1050029):
        for arm in ("before", "after"):
            group = [v for v in votes if v["arm"] == arm and v["seed"] == seed]
            expected = {"trailbox"}
            if arm == "after":
                expected.update(("CodeCoolAdvancesPythonTasks", "turnqueue", "placemarks"))
            assert {v["name"] for v in group if v["hits"]} == expected
            assert {"Fizzbuzz", "five-programming-problems"} <= {v["name"] for v in group if v["missed"]}


TIMEDELTA = DATA.parent / "r1_timedelta_20261231"
DURATION_TARGET = "durationpy/duration.py::from_str"


def test_duration_table_panel_and_registration():
    raw = (TIMEDELTA / "registration.json").read_bytes()
    assert digest(raw) == "bceb6611b555ce42cb1e41d20739368e11012826e95379f7022cf06f998f7ae5"
    reg = json.loads(raw)
    data = (TIMEDELTA / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(TIMEDELTA, plan, reg, "bench/r1-timedelta.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "2d7333ec54d87859fce13c6fc5a6badca4c5cf74"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "1f2ad082130f51fc41ff12c35ceb8eb568613768"
    prior = (ROOTCASE / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    earlier = json.loads(prior)
    assert plan["client"] == earlier["client"]
    assert plan["history"] == {"durationpy": earlier["corpus"]["durationpy"]}
    assert plan["targets"] == {"durationpy": [DURATION_TARGET]}
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(earlier["corpus"] | earlier["history"])
    for example in plan["corpus"].values():
        edit, = example["functions"]
        assert edit["expected"] != edit["observed"]
        clean, fault = [[edit[k], edit["control"]] for k in ("expected", "observed")]
        assert example["oracle"] == [clean, fault, fault, clean]
    all_trees = plan["corpus"] | plan["history"]
    assert len({s["tree"] for c in all_trees.values() for s in c["snapshots"].values()}) == 21
    assert not plan["cached_packets"]
    modes = ("clean", "fault", "control")
    seeds = (1060023, 1060029)
    order = list(product(("before", "after"), plan["corpus"], modes, seeds))
    order.extend(product(("history_before", "history_after"), ["durationpy"], modes, (*seeds, 1060031, 1060043)))
    assert Counter(map(tuple, plan["order"])) == Counter(order)
    assert {v["response_id"] for v in rows("votes", ROOTCASE)}.isdisjoint(v["response_id"] for v in rows("votes", TIMEDELTA))
    _panel_accounting(TIMEDELTA, "2026-12-31T02:52:54+05:00", 96, 12, packets_expected=42, history_total=4)


def test_duration_table_tracks_negative_input_and_keeps_formatter_out_of_primary_claims():
    prior = [v for v in rows("votes", ROOTCASE)
             if v["arm"] == "after" and v["name"] == "durationpy" and v["mode"] == "fault"]
    assert [v["missed"] for v in prior] == [[DURATION_TARGET]] * 2
    packets = {(p["arm"], p["mode"]): p for p in rows("packets", TIMEDELTA) if p["name"] == "durationpy"}
    assert not packets["history_before", "fault"]["selected"]
    current = packets["history_after", "fault"]
    assert current["selected"] == ["durationpy/duration.py"]
    defect, = current["defects"]
    assert (defect["component"], defect["line"], defect["test_line"]) == (DURATION_TARGET, 39, 125)
    assert "from_str('-5s').total_seconds() * 1000" in defect["behavior"]
    assert "expected = -5000" in defect["behavior"] and "actual = 5000.0" in defect["behavior"]
    votes = [v for v in rows("votes", TIMEDELTA) if v["name"] == "durationpy"]
    for v in votes:
        expected = [DURATION_TARGET] if v["arm"] == "history_after" and v["mode"] == "fault" else []
        assert v["claimed"] == v["confirmed"] == expected
    assert sum(v["controls_ok"] for v in votes if v["arm"] == "history_after") == 8
    causes = json.loads((TIMEDELTA / "causes.json").read_bytes())
    supported = [c for c in causes if c["endorsed"] and c["confirmed"]]
    assert any(c["component"] == DURATION_TARGET and c["results"] == [False, True, True] for c in supported)


def test_duration_table_paired_transfer_and_ambiguous_round_trip():
    votes = rows("votes", TIMEDELTA)
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[key] == b[key] for key in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert a["claimed"] == a["confirmed"] and b["claimed"] == b["confirmed"]
    for packet in rows("packets", TIMEDELTA):
        if packet["name"] == "brokenroute":
            assert "hops.py" not in packet["selected"]
    for seed in (1060023, 1060029):
        for arm in ("before", "after"):
            group = [v for v in votes if v["arm"] == arm and v["seed"] == seed]
            expected = {"goduration-python", "duration_parser", "brokenroute"}
            if arm == "after":
                expected.add("frameholds")
                if seed == 1060029:
                    expected.add("tideclock")
            assert {v["name"] for v in group if v["hits"]} == expected
            assert any(v["name"] == "gitlab-duration-parser" and v["missed"] for v in group)
    # Both seeds got the same replay. One reviewer abstained.
    pair = [v for v in votes if v["arm"] == "after" and v["name"] == "tideclock" and v["mode"] == "fault"]
    assert len({v["packet_sha256"] for v in pair}) == 1
    assert {v["seed"]: v["hits"] for v in pair} == {1060023: 0, 1060029: 1}
    abstention, = [v for v in pair if v["missed"]]
    assert abstention["gaps"] and not abstention["expanded"]


PROPAGATION = DATA.parent / "r1_propagation_20261231"
ORDER_TARGET = "src/a1col/_columns.py::index_to_column"
ORDERTRACE = DATA.parent / "r1_ordertrace_20261231"


def _paired_replay_panel(
    root, previous, subject, target, *, filename, registration, baseline, candidate, published, start, edits_count,
):
    raw = (root / "registration.json").read_bytes()
    assert digest(raw) == registration
    reg = json.loads(raw)
    data = (root / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(root, plan, reg, filename)
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == baseline
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == candidate
    prior = (previous / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    earlier = json.loads(prior)
    assert plan["client"] == earlier["client"]
    assert plan["history"] == {subject: (earlier["history"] | earlier["corpus"])[subject]}
    targets = [target] if isinstance(target, str) else target
    assert plan["targets"] == {subject: targets}
    assert set(plan["new"]) == set(plan["corpus"]) and len(plan["new"]) == 6
    assert set(plan["new"]).isdisjoint(earlier["corpus"] | earlier["history"])
    assert sum(len(x["functions"]) for x in plan["corpus"].values()) == edits_count
    for example in plan["corpus"].values():
        edits = example["functions"]
        clean = [value for e in edits for value in (e["expected"], e["control"])]
        joint = clean.copy()
        changes = []
        for index, edit in enumerate(edits):
            assert edit["expected"] != edit["observed"]
            single = clean.copy()
            single[2 * index] = joint[2 * index] = edit["observed"]
            changes.append(single)
        assert example["oracle"] == [clean, *changes, joint, clean]
    all_trees = plan["corpus"] | plan["history"]
    assert len({s["tree"] for c in all_trees.values() for s in c["snapshots"].values()}) == 21
    assert not plan["cached_packets"]
    modes = ("clean", "fault", "control")
    seeds = (start + 23, start + 29)
    order = list(product(("before", "after"), plan["corpus"], modes, seeds))
    order.extend(product(("history_before", "history_after"), [subject], modes, (*seeds, start + 31, start + 43)))
    assert Counter(map(tuple, plan["order"])) == Counter(order)
    assert {v["response_id"] for v in rows("votes", previous)}.isdisjoint(v["response_id"] for v in rows("votes", root))
    _panel_accounting(root, published, 96, 2 * edits_count, packets_expected=42, history_total=4 * len(targets))
    return plan


def test_propagation_panel_and_registration():
    plan = _paired_replay_panel(
        PROPAGATION, ROOTCASE, "a1col", ORDER_TARGET, filename="bench/r1-propagation.json",
        registration="82930aa2f640c4b67660d3c9d2c3e75d726a953741506c835fd5ccb90c00db05",
        baseline="1b45d6cde4da49033809c0443ccb9f413d131db8",
        candidate="e9550b3e121f65b71b04a2a82357628ea24266e8",
        published="2026-12-31T04:11:30+05:00", start=1070000, edits_count=9,
    )
    sheet = (SHEETOPS / "plan.json").read_bytes()
    assert digest(sheet) == plan["prior_sheet"]
    assert plan["history"]["a1col"] == json.loads(sheet)["corpus"]["a1col"]


def test_propagation_keeps_the_primary_and_explains_both_previous_extras():
    extras = {"src/a1col/_columns.py::index0_to_column", "src/a1col/_r1c1.py::r1c1_to_a1"}
    for source, arm in ((SHEETOPS, "after"), (ROOTCASE, "history_after")):
        earlier = [v for v in rows("votes", source)
                   if v["arm"] == arm and v["name"] == "a1col" and v["mode"] == "fault"]
        assert len(earlier) == 2
        assert all(v["confirmed"] == [ORDER_TARGET] and set(v["claimed"]) == {ORDER_TARGET} | extras for v in earlier)
    packets = {(p["arm"], p["mode"]): p for p in rows("packets", PROPAGATION) if p["name"] == "a1col"}
    assert not packets["history_before", "fault"]["interventions"]
    packet = packets["history_after", "fault"]
    assert {(i["caller_before"], i["caller_after"]) for i in packet["interventions"]} == {
        ("DFX", "XFD"), ("VI", "IV"), ("$VI$1", "$IV$1")
    }
    for v in rows("votes", PROPAGATION):
        if v["arm"] != "history_after":
            continue
        if v["mode"] != "fault":
            assert not v["claimed"] and not v["symptoms"]
            continue
        assert v["claimed"] == v["confirmed"] == [ORDER_TARGET]
        assert {s["component"] for s in v["symptoms"]} == extras
        for s in v["symptoms"]:
            proof = s["evidence"]
            assert proof in packet["interventions"] and proof["replays"] == 2
            assert proof["method"] == "inverse-order" and proof["inverse"] == "column_to_index"
            assert packet["ballot"][proof["cause"]][0] == s["cause_component"] == ORDER_TARGET
            assert packet["ballot"][proof["symptom"]][0] == s["component"]
            assert proof["caller_before"].replace(proof["observed"], proof["substitute"]) == proof["caller_after"]


def test_propagation_rejects_unresolved_rotation_and_keeps_independent_faults():
    votes = rows("votes", PROPAGATION)
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[key] == b[key] for key in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert set(b["claimed"]) - set(b["confirmed"]) <= set(a["claimed"]) - set(a["confirmed"])
        if b["mode"] != "fault":
            continue
        if b["name"] in {"twinsigns", "markqueue"}:
            assert b["hits"] == 2 and not b["symptoms"]
        if b["name"] == "orbitlabels":
            assert b["confirmed"] == ["fleet.py::beacon"]
            assert set(b["claimed"]) == {"fleet.py::beacon", "fleet.py::label"}
            assert not b["symptoms"]
    causes = json.loads((PROPAGATION / "causes.json").read_bytes())
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


def test_ordertrace_panel_and_registration():
    plan = _paired_replay_panel(
        ORDERTRACE, PROPAGATION, "orbitlabels", "fleet.py::beacon", filename="bench/r1-ordertrace.json",
        registration="2e78baad270748ca670e2ecc379bba3b9c56c4f4170764d17b297c8c13b60065",
        baseline="1b45d6cde4da49033809c0443ccb9f413d131db8",
        candidate="8125364035b4d9b5879274dcf8b18e4f87bb4afa",
        published="2026-12-31T04:28:02+05:00", start=1080000, edits_count=8,
    )
    assert plan["previous_archive"] == "656abc5b34c4134f9c526119dc892cf250097d95fda6571787d26bcd963667ba"
    assert plan["prior_extras"] == ["fleet.py::label"]
    assert {v["request_sha256"] for v in rows("votes", PROPAGATION)}.isdisjoint(
        v["request_sha256"] for v in rows("votes", ORDERTRACE)
    )


def test_ordertrace_preserves_primary_and_requires_observed_effect_on_new_input():
    for name, root, symptom, expected in (
        ("orbitlabels", "fleet.py::beacon", "fleet.py::label", 4),
        ("lotserials", "mint.py::token", "mint.py::serial", 2),
    ):
        votes = [v for v in rows("votes", ORDERTRACE) if v["name"] == name and v["mode"] == "fault"]
        assert len(votes) == 2 * expected
        for v in votes:
            assert v["confirmed"] == [root]
            if v["arm"].endswith("before"):
                assert not v["symptoms"]
                continue
            assert v["claimed"] == [root]
            secondary, = v["symptoms"]
            assert secondary["component"] == symptom and secondary["cause_component"] == root
            proof = secondary["evidence"]
            assert proof["method"] == "inverse-order" and proof["replays"] == 2
            assert proof["call"] != proof["control_call"] and len(proof["observed"]) >= 3


def test_ordertrace_preserves_both_independent_faults_and_all_paired_hits():
    votes = rows("votes", ORDERTRACE)
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[key] == b[key] for key in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert set(b["claimed"]) - set(b["confirmed"]) <= set(a["claimed"]) - set(a["confirmed"])
        if b["mode"] != "fault":
            assert not b["claimed"] and not b["symptoms"]
        elif b["name"] in {"stripeframes", "bookbins"}:
            assert b["hits"] == 2 and not b["symptoms"]
    causes = json.loads((ORDERTRACE / "causes.json").read_bytes())
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


NUMERIC = DATA.parent / "r1_numeric_20261231"
NUMERIC_TARGET = "gitlab_duration_parser/_parser.py::parse"


def test_numeric_table_panel_and_registration():
    plan = _paired_replay_panel(
        NUMERIC, TIMEDELTA, "gitlab-duration-parser", NUMERIC_TARGET, filename="bench/r1-numeric.json",
        registration="3bf3001984b602877399ccd27e4d6444b29bd7825bc52808120bb6b8a243ef62",
        baseline="70cd623861f74646b643f1b25500e7efd0bfa7ce",
        candidate="dd35fdba0029f9cfbd8a2d51c864926221e16a57",
        published="2026-12-31T06:00:39+05:00", start=1090000, edits_count=6,
    )
    assert plan["separate_abstention"] == {"tideclock": [24, 60]}
    assert "tideclock" not in plan["history"] | plan["corpus"]
    previous = [v for v in rows("votes", TIMEDELTA) if v["arm"] == "after" and v["missed"]]
    assert [(v["slot"], v["missed"]) for v in previous] == [
        (7, [NUMERIC_TARGET]), (24, ["cycles.py::delay"]), (65, [NUMERIC_TARGET]),
    ]


def test_numeric_table_binds_both_signed_rows_to_one_reexported_function():
    packets = [p for p in rows("packets", NUMERIC) if p["name"] == "gitlab-duration-parser"]
    assert len(packets) == 6
    for p in packets:
        if p["arm"] == "history_before":
            assert not p["selected"] and not p["defects"]
            continue
        assert p["selected"] == ["gitlab_duration_parser/_parser.py"]
        if p["mode"] != "fault":
            assert not p["defects"]
            continue
        assert {(o["component"], o["line"], o["test_line"]) for o in p["defects"]} == {(NUMERIC_TARGET, 15, 18)}
        assert {o["comparison"] for o in p["defects"]} == {
            "parse('subtracted 1h 6s of time') -> 3606.0 (expected -3606)",
            "parse('subtracted 4h 30m of time') -> 16200.0 (expected -16200)",
        }
    votes = [v for v in rows("votes", NUMERIC) if v["arm"].startswith("history_")]
    for v in votes:
        expected = [NUMERIC_TARGET] if v["mode"] == "fault" and v["arm"] == "history_after" else []
        assert v["claimed"] == v["confirmed"] == expected


def test_numeric_table_transfer_and_nonexecution():
    votes = rows("votes", NUMERIC)
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[k] == b[k] for k in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert set(b["claimed"]) - set(b["confirmed"]) <= set(a["claimed"]) - set(a["confirmed"])
    # Unrecognised tokens remain gaps. They cannot stand in for the missing
    # ballot IDs or cancel an independent primary on the same reply.
    for slot, token in ((33, "26"), (37, "13")):
        v = votes[slot - 1]
        accepted = json.loads(v["answer"])["accept"]
        assert token in accepted and "P" + token not in accepted
        assert v["gap_detail"] == ["Unknown ballot ID: " + token] and v["issue"] is None
    assert votes[32]["confirmed"] == ["clock/parse.py::parse_duration"]
    hits = Counter(v["name"] for v in votes if v["arm"] == "after" and v["hits"])
    assert hits["clock"] == 2 and max(hits["tagmeter"], hits["rankstream"]) == 2
    for p in rows("packets", NUMERIC):
        if p["name"] == "droppedcase":
            assert all(r[0] != "frames.py::frequency" for r in p["ballot"].values())
    causes = json.loads((NUMERIC / "causes.json").read_bytes())
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


COVERAGE = DATA.parent / "r1_coverage_20261231"
COVERAGE_TARGET = "humansize/__init__.py::parse"


def test_pair_coverage_panel_and_registration():
    _paired_replay_panel(
        COVERAGE, NUMERIC, "humansize", COVERAGE_TARGET, filename="bench/r1-coverage.json",
        registration="91078e7e57259a3cf3760f72d85296d502aa5ca3ae5f473548d70defc98daa34",
        baseline="ebee07d4b202a88d2bf465a8663db9edf8211e4d",
        candidate="59e3fdf0df2e9b9dcacc9300699e6a904f778ee4",
        published="2026-12-31T07:27:00+05:00", start=1100000, edits_count=6,
    )
    misses = [(v["slot"], v["missed"]) for v in rows("votes", NUMERIC) if v["arm"] == "after" and v["missed"]]
    assert misses == [(6, [COVERAGE_TARGET]), (69, [COVERAGE_TARGET])]


def test_pair_coverage_adds_two_signed_examples_for_one_cause():
    packets = rows("packets", COVERAGE)
    primary = {(p["name"], p["mode"]): p["selected"] for p in packets if p["arm"].endswith("before")}
    for p in packets:
        assert p["selected"] == primary[p["name"], p["mode"]]
        if p["name"] != "humansize":
            continue
        if p["arm"] != "history_after" or p["mode"] != "fault":
            assert not p["defects"]
            continue
        assert len(p["defects"]) == 2
        assert {(o["component"], o["line"], o["test_line"]) for o in p["defects"]} == {(COVERAGE_TARGET, 67, 60)}
        assert {o["test"] for o in p["defects"]} == {
            "tests/test_parse.py::test_parse_rounding_and_sign[-2.5B--3]",
            "tests/test_parse.py::test_parse_rounding_and_sign[-1KiB--1024]",
        }
    for v in rows("votes", COVERAGE):
        if v["arm"].startswith("history_"):
            expected = [COVERAGE_TARGET] if v["mode"] == "fault" and v["arm"] == "history_after" else []
            assert v["claimed"] == v["confirmed"] == expected


def test_pair_coverage_transfer_preserves_hits_and_excludes_skipped_checks():
    votes = rows("votes", COVERAGE)
    gains = Counter()
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[k] == b[k] for k in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert b["claimed"] == b["confirmed"] and not b["false_merges"]
        if b["arm"] == "after" and b["hits"] > a["hits"]:
            gains[b["name"]] += 1
    assert gains == {"software-factory": 2, "fieldweights": 2}
    for p in rows("packets", COVERAGE):
        if p["name"] == "framemargin" and p["arm"] == "after":
            assert p["diagnostics"]["paired_owner_unverified"] == 1
            assert all(r[0] != "frames.py::frequency" for r in p["ballot"].values())
        if p["name"] == "ci-tests":
            assert not p["selected"] and not p["defects"]
    causes = json.loads((COVERAGE / "causes.json").read_bytes())
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


COMPOSITION = DATA.parent / "r1_composition_20261231"
COMPOSED_CALLS = {
    "romnomnom": ("src/romnomnom/lexer.py::lex", "src/romnomnom/parser.py::parse"),
    "deckruns": ("lanes.py::draws", "ranker.py::tally"),
}


def test_sequence_order_panel_and_registration():
    producer, consumer = COMPOSED_CALLS["romnomnom"]
    plan = _paired_replay_panel(
        COMPOSITION, ORDERTRACE, "romnomnom", producer, filename="bench/r1-composition.json",
        registration="fa99e555fd7993957e0e290aeea6133307f6562ec1bc8bf249cb3ab4d95914d8",
        baseline="4003edf39d81a031bff7f17e7252ddaa35758183",
        candidate="c2eda384de810038bdf6dfbd26a833b193532bd8",
        published="2026-12-31T08:38:56+05:00", start=1110000, edits_count=7,
    )
    assert digest((COVERAGE / "plan.json").read_bytes()) == plan["prior_coverage"]
    assert plan["prior_extras"] == [consumer]
    prior = [v for v in rows("votes", ORDERTRACE)
             if v["arm"] == "after" and v["name"] == "romnomnom" and v["mode"] == "fault"]
    assert [v["slot"] for v in prior] == [22, 53]
    assert all(v["confirmed"] == [producer] and set(v["claimed"]) == {producer, consumer} for v in prior)


def test_sequence_order_links_both_replayed_examples_and_keeps_the_cause():
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", COMPOSITION)}
    for v in rows("votes", COMPOSITION):
        p = packets[v["arm"], v["name"], v["mode"]]
        if v["mode"] != "fault" or v["name"] not in COMPOSED_CALLS:
            assert not p["interventions"] and not v["symptoms"]
            continue
        cause, consumer = COMPOSED_CALLS[v["name"]]
        assert v["confirmed"] == [cause]
        if v["arm"].endswith("before"):
            assert set(v["claimed"]) == {cause, consumer} and not v["symptoms"] and not p["interventions"]
            continue
        assert v["claimed"] == [cause]
        symptom, = v["symptoms"]
        link, = p["interventions"]
        assert symptom["evidence"] == link and symptom["component"] == consumer
        assert symptom["cause_component"] == cause
        assert link["method"] == "sequence-order" and link["replays"] == 2
        assert p["ballot"][link["cause"]][0] == cause and p["ballot"][link["symptom"]][0] == consumer
        for component, before, after in [(cause, "observed", "substitute"), (consumer, "caller_before", "caller_after")]:
            defect, = [d for d in p["defects"] if d["component"] == component]
            assert f"expected {link[after]!r} | observed {link[before]!r}" in defect["behavior"]


def test_sequence_order_keeps_independent_edits_and_ambiguous_orders_visible():
    votes = rows("votes", COMPOSITION)
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[k] == b[k] for k in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"]) and not b["false_merges"]
        assert set(b["claimed"]) - set(b["confirmed"]) <= set(a["claimed"]) - set(a["confirmed"])
        if b["mode"] != "fault":
            assert not a["claimed"] and not b["claimed"]
        elif b["name"] == "dualstamps":
            assert set(b["confirmed"]) == {"strips.py::count", "strips.py::roll"}
        elif b["name"] == "repeatrack":
            assert b["confirmed"] == ["wires.py::weave"]
            assert b["claimed"] == a["claimed"] == ["wires.py::render", "wires.py::weave"]
        elif b["name"] in {"rom", "python-base45"}:
            assert a["hits"] == b["hits"] == 0 and a["missed"] == b["missed"]
    causes = json.loads((COMPOSITION / "causes.json").read_bytes())
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


ROOTUNIT = DATA.parent / "r1_rootunit_20261231"
ROOTUNIT_TARGET = "word2number/w2n.py::word_to_num"


def test_rootunit_panel_and_registration():
    plan = _paired_replay_panel(
        ROOTUNIT, ORDERTRACE, "w2n", ROOTUNIT_TARGET, filename="bench/r1-rootunit.json",
        registration="2d2931e0c5b2fd52098f4a685dce76666e29566218df72c01c448cebc8b30a96",
        baseline="8341f59c91e370b66af5a90a48b0d90c14fb019c",
        candidate="155f4d12bd9b87cceb9d1c48f0373cec45746e4f",
        published="2026-12-31T09:54:10+05:00", start=1120000, edits_count=6,
    )
    assert digest((COMPOSITION / "plan.json").read_bytes()) == plan["prior_composition"]
    prior = [(v["slot"], v["missed"]) for v in rows("votes", ORDERTRACE)
             if v["arm"] == "after" and v["name"] == "w2n" and v["missed"]]
    assert prior == [(24, [ROOTUNIT_TARGET]), (52, [ROOTUNIT_TARGET])]


def test_rootunit_direct_assertion_only_fails_on_edit():
    for p in rows("packets", ROOTUNIT):
        if p["name"] != "w2n":
            continue
        if p["arm"] == "history_before":
            assert not p["selected"] and not p["ballot"]
            continue
        assert p["selected"] == ["word2number/w2n.py"]
        if p["mode"] != "fault":
            assert not p["defects"] and len(p["ballot"]) == 26
            continue
        failure, = p["defects"]
        assert failure["component"] == ROOTUNIT_TARGET and failure["line"] == 132
        assert failure["test"] == "unit_testing.py::TestW2N::test_positives" and failure["test_line"] == 7
        assert "2003984" in failure["comparison"] and "2003985" in failure["comparison"]
    for v in rows("votes", ROOTUNIT):
        if v["name"] == "w2n":
            expected = [ROOTUNIT_TARGET] if v["mode"] == "fault" and v["arm"] == "history_after" else []
            assert v["claimed"] == v["confirmed"] == expected


def test_rootunit_transfer_keeps_conventional_hits_and_excludes_skips():
    votes = rows("votes", ROOTUNIT)
    gains = Counter()
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[k] == b[k] for k in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert b["claimed"] == b["confirmed"] and not b["false_merges"]
        if b["arm"] == "after" and b["hits"] > a["hits"]:
            gains[b["name"]] += 1
    assert gains == {"SSW-567": 2, "wordmeter": 2, "braceprice": 2}
    for p in rows("packets", ROOTUNIT):
        if p["name"] == "stillbill" and p["arm"] == "after":
            assert p["diagnostics"]["paired_owner_unverified"] == 1
            assert all(r[0] != "fare.py::duration" for r in p["ballot"].values())
        if p["name"] == "SimpleTitleCap":
            assert not p["selected"] and not p["defects"]
    causes = json.loads((ROOTUNIT / "causes.json").read_bytes())
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


ENTRY_SCRIPT = DATA.parent / "r1_entryscript_20261231"
SCRIPT_OWNERS = ["casefy/casefy.py::constcase", "casefy/casefy.py::sentencecase"]


def test_entryscript_panel_and_registration():
    plan = _paired_replay_panel(
        ENTRY_SCRIPT, PROPAGATION, "python-casefy", SCRIPT_OWNERS, filename="bench/r1-entryscript.json",
        registration="6428fc3f5b68be78aced0b9a988122fbdf49d81183723f02501af0fd6d74a156",
        baseline="ff0b803ac43fd414a7a298b10742d9783a6b3737",
        candidate="330177f8ff888f9d797371eac9dddf8aa22753e5",
        published="2026-12-31T11:09:05+05:00", start=1130000, edits_count=6,
    )
    assert digest((ROOTUNIT / "plan.json").read_bytes()) == plan["prior_rootunit"]
    prior = [(v["slot"], v["missed"]) for v in rows("votes", PROPAGATION)
             if v["arm"] == "after" and v["name"] == "python-casefy" and v["missed"]]
    assert prior == [(21, SCRIPT_OWNERS), (70, SCRIPT_OWNERS)]


def _entryscript_supported():
    causes = (ENTRY_SCRIPT / "causes.json").read_bytes()
    audit = json.loads((ENTRY_SCRIPT / "endorsements.json").read_bytes())
    assert audit["causes_sha256"] == digest(causes)
    votes = rows("votes", ENTRY_SCRIPT)
    for cause, item in zip(json.loads(causes), audit["rows"], strict=True):
        assert item["witness_sha256"] == cause["witness_sha256"]
        assert item["original"] == cause["endorsed"] is False
        assert item["component"] == cause["component"]
        target = cause["ballot"]
        slots = [
            v["slot"] for v in votes
            if v["arm"].endswith("after") and v["name"] == cause["name"] and v["mode"] == "fault"
            and any(r["provenance"] == "replayed" and all(r[k] == target[k] for k in ("component", "line", "status"))
                    for r in v["expanded"])
        ]
        assert slots == item["slots"] and slots
        assert cause["confirmed"]
        yield cause


def test_entryscript_replays_two_independent_examples_without_claiming_script_execution():
    for p in rows("packets", ENTRY_SCRIPT):
        if p["name"] != "python-casefy":
            continue
        assert p["selected"] == ["casefy/casefy.py"]
        if p["arm"] == "history_before":
            assert not p["defects"]
            continue
        assert p["diagnostics"]["script_examples_omitted"] == 1
        assert len(p["ballot"]) == 12
        if p["mode"] != "fault":
            assert not p["defects"]
            continue
        assert {o["component"]: o["test_line"] for o in p["defects"]} == dict(zip(SCRIPT_OWNERS, (81, 156), strict=True))
        assert all("in isolation" in o["comparison"] and "script itself was not run" in o["comparison"]
                   for o in p["defects"])
    for v in rows("votes", ENTRY_SCRIPT):
        if v["name"] == "python-casefy":
            expected = SCRIPT_OWNERS if v["arm"] == "history_after" and v["mode"] == "fault" else []
            assert v["confirmed"] == v["claimed"] == expected
    actual = {c["component"]: c["results"] for c in _entryscript_supported() if c["name"] == "python-casefy"}
    assert actual == {SCRIPT_OWNERS[0]: [False, True, False, True], SCRIPT_OWNERS[1]: [False, False, True, True]}


def test_entryscript_paired_transfer_and_counterexamples():
    votes = rows("votes", ENTRY_SCRIPT)
    gains = Counter()
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[k] == b[k] for k in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert set(b["claimed"]) - set(b["confirmed"]) <= set(a["claimed"]) - set(a["confirmed"])
        if b["arm"] == "after" and b["hits"] > a["hits"]:
            gains[b["name"]] += 1
    assert gains == {"labelwidth": 2, "parcelfees": 2}
    for p in rows("packets", ENTRY_SCRIPT):
        if p["name"] == "stopcounts":
            assert all(b[0] != "stops.py::route" for b in p["ballot"].values())
        if p["name"] == "toml":
            assert p["diagnostics"]["probe_error"] and not p["defects"]
        if p["name"] == "mccabe" and p["mode"] != "fault":
            assert {o["component"] for o in p["defects"]} == {"mccabe.py::get_module_complexity"}
    supported = {c["component"] for c in _entryscript_supported()}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


SAVED_EXPECTED = DATA.parent / "r1_savedexpected_20261231"
SAVED_EXPECTED_TARGET = "simpcap.py::convert_to_title_case"


def test_savedexpected_panel_and_registration():
    plan = _paired_replay_panel(
        SAVED_EXPECTED, ROOTUNIT, "SimpleTitleCap", SAVED_EXPECTED_TARGET, filename="bench/r1-savedexpected.json",
        registration="d50e2aae767508ab84b71096e982971a6e76f10785dc01fddcc6ed4a9ac0f9fa",
        baseline="129b5a57286ad79d196309ea9e57a2c4c4d4faef",
        candidate="4396014737c2bb80e0ddc99f72e1850d546aba51",
        published="2026-12-31T13:09:56+05:00", start=1140000, edits_count=6,
    )
    assert digest((ENTRY_SCRIPT / "plan.json").read_bytes()) == plan["prior_entryscript"]
    prior = [(v["slot"], v["missed"]) for v in rows("votes", ROOTUNIT)
             if v["arm"] == "after" and v["name"] == "SimpleTitleCap" and v["missed"]]
    assert prior == [(31, [SAVED_EXPECTED_TARGET]), (72, [SAVED_EXPECTED_TARGET])]


def test_savedexpected_direct_assertion_only_fails_on_edit():
    for p in rows("packets", SAVED_EXPECTED):
        if p["name"] != "SimpleTitleCap":
            continue
        if p["arm"] == "history_before":
            assert not p["selected"] and not p["ballot"]
            continue
        assert p["selected"] == ["simpcap.py"] and len(p["ballot"]) == 4
        if p["mode"] != "fault":
            assert not p["defects"]
            continue
        assert {r["test_line"] for r in p["defects"]} == {14, 19, 24, 29}
        for failure in p["defects"]:
            assert failure["component"] == SAVED_EXPECTED_TARGET and failure["line"] == 33
            assert "expected_output" in failure["comparison"]
            assert failure["test"].startswith("unitTests.py::TestTitleCaseConversion::")
    for v in rows("votes", SAVED_EXPECTED):
        if v["name"] == "SimpleTitleCap":
            expected = [SAVED_EXPECTED_TARGET] if v["mode"] == "fault" and v["arm"] == "history_after" else []
            assert v["claimed"] == v["confirmed"] == expected


def test_savedexpected_transfer_keeps_conventional_hits_and_excludes_skips():
    votes = rows("votes", SAVED_EXPECTED)
    gains = Counter()
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[k] == b[k] for k in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert not b["false_merges"]
        extra = set(b["claimed"]) - set(b["confirmed"])
        assert extra <= set(a["claimed"]) - set(a["confirmed"])
        if b["name"] == "python-string-utils" and b["mode"] == "fault":
            assert extra == {"string_utils/manipulation.py::roman_decode"}
            assert b["missed"] == ["string_utils/manipulation.py::reverse"]
        else:
            assert not extra
        if b["arm"] == "after" and b["hits"] > a["hits"]:
            gains[b["name"]] += 1
    assert gains == {"faretiers": 2, "pinlabels": 2, "simple-invoice-time-tracker": 2}
    for p in rows("packets", SAVED_EXPECTED):
        if p["name"] == "unitbox":
            assert all(r[0] != "weights.py::fee" for r in p["ballot"].values())
    causes = json.loads((SAVED_EXPECTED / "causes.json").read_bytes())
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


DICT_LOOP = DATA.parent / "r1_dictloop_20261231"
DICT_LOOP_TARGET = "camelcase.py::first_word"


def test_dictloop_panel_and_registration():
    plan = _paired_replay_panel(
        DICT_LOOP, PROPAGATION, "CamelCaseWithTests", DICT_LOOP_TARGET, filename="bench/r1-dictloop.json",
        registration="f231cc4ba0ca9357478e44af9a97d7c1d0cabf136097c6f604450989480a7432",
        baseline="29a05b2a5b3b344e69ceb657aa368680d7471b7d",
        candidate="6e97096b6afad322c92ae2ba879c08296c85f71a",
        published="2026-12-31T15:26:07+05:00", start=1150000, edits_count=6,
    )
    assert digest((SAVED_EXPECTED / "plan.json").read_bytes()) == plan["prior_savedexpected"]
    prior = [(v["slot"], v["missed"]) for v in rows("votes", PROPAGATION)
             if v["arm"] == "after" and v["name"] == "CamelCaseWithTests" and v["missed"]]
    assert prior == [(23, [DICT_LOOP_TARGET]), (64, [DICT_LOOP_TARGET])]


def test_dictloop_direct_assertion_only_fails_on_edit():
    for p in rows("packets", DICT_LOOP):
        if p["name"] != "CamelCaseWithTests":
            continue
        if p["arm"] == "history_before":
            assert not p["selected"] and not p["ballot"]
            continue
        assert p["selected"] == ["camelcase.py"] and len(p["ballot"]) == 2
        assert {v[0] for v in p["ballot"].values()} == {DICT_LOOP_TARGET, "camelcase.py::camelcase_word"}
        if p["mode"] != "fault":
            assert not p["defects"]
            continue
        failure, = p["defects"]
        assert failure["component"] == DICT_LOOP_TARGET and failure["line"] == 50
        assert failure["test_line"] == 44 and "first_word('ZEBRA')" in failure["behavior"]
        assert "Required 'zebra', returned 'ZEBRA'" in failure["comparison"]
        assert failure["test"].endswith("::TestCamelCase::test_first_word")
    for v in rows("votes", DICT_LOOP):
        if v["name"] == "CamelCaseWithTests":
            expected = [DICT_LOOP_TARGET] if v["mode"] == "fault" and v["arm"] == "history_after" else []
            assert v["claimed"] == v["confirmed"] == expected


def test_dictloop_transfer_keeps_conventional_hits_and_excludes_skips():
    votes = rows("votes", DICT_LOOP)
    gains = Counter()
    for a, b in zip(votes[::2], votes[1::2], strict=True):
        if a["arm"].endswith("after"):
            a, b = b, a
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[k] == b[k] for k in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert b["claimed"] == b["confirmed"] and not b["false_merges"]
        if b["arm"] == "after" and b["hits"] > a["hits"]:
            gains[b["name"]] += 1
    assert gains == {"lanecode": 2, "streamprefix": 2}
    for p in rows("packets", DICT_LOOP):
        if p["name"] == "foilmarks":
            assert all(r[0] != "seals.py::tag" for r in p["ballot"].values())
    causes = json.loads((DICT_LOOP / "causes.json").read_bytes())
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


IF_RAISE = DATA.parent / "r1_ifraise_20261231"
SUBTRACT_TARGET = "src/mathpack/maths.py::subtract"


def test_ifraise_paired_panel_and_original_misses():
    plan = _paired_replay_panel(
        IF_RAISE, COVERAGE, "ci-tests", SUBTRACT_TARGET, filename="bench/r1-ifraise.json",
        registration="a2d08b8446c820486a1f6b53170f75184e65c4be3ac7f0fb57dce85037556504",
        baseline="b67dfef22698e2775b741c1f040d0838ade9c442",
        candidate="2e5cf82d573ea751bad01fe0105d82a150f8ca50",
        published="2026-12-31T17:02:35+05:00", start=1160000, edits_count=6,
    )
    assert digest((DICT_LOOP / "plan.json").read_bytes()) == plan["prior_dictloop"]
    misses = [(v["slot"], v["missed"]) for v in rows("votes", COVERAGE)
              if v["arm"] == "after" and v["name"] == "ci-tests" and v["missed"]]
    assert misses == [(24, [SUBTRACT_TARGET]), (61, [SUBTRACT_TARGET])]


def test_ifraise_only_raised_branch_earns_defect_credit():
    for p in rows("packets", IF_RAISE):
        if p["name"] != "ci-tests":
            continue
        if p["arm"] == "history_before":
            assert not p["selected"] and not p["ballot"]
            continue
        assert p["selected"] == ["src/mathpack/maths.py"]
        assert {v[0] for v in p["ballot"].values()} == {
            "src/mathpack/maths.py::" + name for name in ("addition", "divide", "multiply", "subtract")
        }
        if p["mode"] != "fault":
            assert not p["defects"]
            continue
        failure, = p["defects"]
        assert failure["component"] == SUBTRACT_TARGET and failure["line"] == 6
        assert failure["test"] == "tests/test_subtract.py::test_subtract_integers" and failure["test_line"] == 9
        assert failure["comparison"] == "subtract(15, 7) -> 22 (expected 8)"
    for v in rows("votes", IF_RAISE):
        if v["name"] == "ci-tests":
            expected = [SUBTRACT_TARGET] if v["mode"] == "fault" and v["arm"] == "history_after" else []
            assert v["claimed"] == v["confirmed"] == expected


def test_ifraise_transfer_preserves_existing_hits_and_ignores_inert_checks():
    votes = rows("votes", IF_RAISE)
    gains = Counter()
    for x, y in zip(votes[::2], votes[1::2], strict=True):
        a, b = (x, y) if x["arm"].endswith("before") else (y, x)
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[k] == b[k] for k in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert b["claimed"] == b["confirmed"] and not b["false_merges"]
        if b["arm"] == "after" and b["hits"] > a["hits"]:
            gains[b["name"]] += 1
    assert gains == {"milecode": 2, "riverfees": 2}
    assert all(v[0] != "prints.py::spare" for p in rows("packets", IF_RAISE) for v in p["ballot"].values())
    causes = json.loads((IF_RAISE / "causes.json").read_bytes())
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} <= supported


ITEM_OWNER = DATA.parent / "r1_itemowner_20261231"
ITEM_TARGETS = {"haversine": ["haversine/haversine.py::haversine"], "python-semver": ["semver.py::compare"]}


def test_itemowner_panel_and_original_misses():
    raw = (ITEM_OWNER / "registration.json").read_bytes()
    assert digest(raw) == "40624ca4235627b407429e1a277ea3a12d55ee4a0a74f8c043f3e02b6a15e562"
    reg = json.loads(raw)
    data = (ITEM_OWNER / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(ITEM_OWNER, plan, reg, "bench/r1-itemowner.json")
    assert plan["engines"]["before"] == plan["engines"]["history_before"] == "3eb59636363ce031b044f9a4d42b623612b56c9e"
    assert plan["engines"]["after"] == plan["engines"]["history_after"] == "7f6715c467035c609b5c2cffc0d8db919bba8fc3"
    prior = (IF_RAISE / "plan.json").read_bytes()
    assert digest(prior) == plan["prior_plan"]
    earlier = json.loads(prior)
    assert plan["targets"] == ITEM_TARGETS
    assert plan["history"] == {n: earlier["corpus"][n] for n in ITEM_TARGETS}
    assert len(plan["corpus"]) == 6 and set(plan["new"]) == set(plan["corpus"])
    assert set(plan["new"]).isdisjoint(earlier["corpus"] | earlier["history"])
    misses = [(v["slot"], v["missed"]) for v in rows("votes", IF_RAISE) if v["arm"] == "after" and v["missed"]]
    assert misses == [(slot, ITEM_TARGETS[name]) for slot, name in (
        (16, "python-semver"), (26, "haversine"), (44, "python-semver"), (64, "haversine")
    )]
    assert {v["response_id"] for v in rows("votes", IF_RAISE)}.isdisjoint(v["response_id"] for v in rows("votes", ITEM_OWNER))
    subjects = plan["corpus"] | plan["history"]
    assert not plan["cached_packets"] and len({t["tree"] for c in subjects.values() for t in c["snapshots"].values()}) == 24
    for c in subjects.values():
        edit, = c["functions"]
        clean = [edit["expected"], edit["control"]]
        changed = [edit["observed"], edit["control"]]
        assert changed != clean and c["oracle"] == [clean, changed, changed, clean]
    modes, seeds = ("clean", "fault", "control"), (1170023, 1170029)
    order = list(product(("before", "after"), plan["corpus"], modes, seeds))
    order.extend(product(("history_before", "history_after"), ITEM_TARGETS, modes, seeds))
    assert Counter(map(tuple, plan["order"])) == Counter(order)
    _panel_accounting(ITEM_OWNER, "2026-12-31T18:32:34+05:00", 96, 12, packets_expected=48, history_total=4)


def test_itemowner_original_tests_and_controls():
    for p in rows("packets", ITEM_OWNER):
        assert all(row[0] != "stamp.py::sum_plus_one" for row in p["ballot"].values())
        name = p["name"]
        if name not in ITEM_TARGETS:
            continue
        target, = ITEM_TARGETS[name]
        assert p["selected"] == [target.split("::")[0]]
        assert (target in {v[0] for v in p["ballot"].values()}) == (p["arm"] == "history_after")
        if p["mode"] != "fault" or p["arm"] == "history_before":
            assert not p["defects"]
            continue
        assert {d["component"] for d in p["defects"]} == {target}
        for defect in p["defects"]:
            if name == "haversine":
                assert defect["test_line"] == 17 and defect["test"].startswith("tests/test_haversine.py::test_")
                assert "::test_haversine_" not in defect["test"]
            else:
                assert defect["test_line"] in (186, 203, 302, 309, 322)
                assert defect["test"].startswith("test_semver.py::test_should_")
    for v in rows("votes", ITEM_OWNER):
        if v["name"] in ITEM_TARGETS:
            expected = ITEM_TARGETS[v["name"]] if v["mode"] == "fault" and v["arm"] == "history_after" else []
            assert v["claimed"] == v["confirmed"] == expected


def test_itemowner_transfer_and_limits():
    votes = rows("votes", ITEM_OWNER)
    gains = Counter()
    for x, y in zip(votes[::2], votes[1::2], strict=True):
        a, b = (x, y) if x["arm"].endswith("before") else (y, x)
        assert a["arm"].endswith("before") and b["arm"].endswith("after")
        assert all(a[k] == b[k] for k in ("name", "mode", "seed"))
        assert set(a["confirmed"]) <= set(b["confirmed"])
        assert a["claimed"] == a["confirmed"] and b["claimed"] == b["confirmed"]
        if b["arm"] == "after" and b["hits"] > a["hits"]:
            gains[b["name"]] += 1
    assert gains == {"itemprices": 2, "stepscale": 2}
    public = [v for v in votes if v["name"] in ("validators", "isodate", "html2text") and v["mode"] == "fault"]
    assert len(public) == 12 and all(v["missed"] and not v["hits"] for v in public)
    causes = json.loads((ITEM_OWNER / "causes.json").read_bytes())
    assert all(c["confirmed"] and c["results"] == [False, True, True] for c in causes if c["endorsed"])
    supported = {c["component"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert {t for v in votes if v["arm"].endswith("after") for t in v["confirmed"]} == supported


SRC_ROOT = DATA.parent / "r1_srcroot_20261231"


def test_srcroot_paired_panel_keeps_both_arms_blind():
    raw = (SRC_ROOT / "registration.json").read_bytes()
    assert digest(raw) == "836f1dbd58988b09db9ac40a280227173c91620384105c1ba9023dedc4172e44"
    reg = json.loads(raw)
    data = (SRC_ROOT / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(SRC_ROOT, plan, reg, "bench/r1-srcroot.json")
    assert digest((ITEM_OWNER / "plan.json").read_bytes()) == plan["prior_plan"]
    assert len(plan["corpus"]) == 3 and all(c["kind"] == "constructed" for c in plan["corpus"].values())
    assert len({s["tree"] for c in plan["corpus"].values() for s in c["snapshots"].values()}) == 9
    expected = product(("before", "after"), plan["corpus"], ("clean", "control", "fault"), (803227, 803231))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
    assert len({v["request_sha256"] for v in rows("votes", SRC_ROOT)}) == 36
    _panel_accounting(SRC_ROOT, "2026-12-31T17:16:36+00:00", 36, 6)


def test_srcroot_only_credits_reproduced_edits():
    causes = json.loads((SRC_ROOT / "causes.json").read_bytes())
    confirmed = {r["component"] for r in causes if r["confirmed"] and r["endorsed"]}
    assert len(confirmed) == 3
    assert all(r["results"] == [False, True, True] for r in causes if r["endorsed"])
    for seed in (803227, 803231):
        seen = set()
        for v in rows("votes", SRC_ROOT):
            if v["seed"] != seed:
                continue
            if v["arm"] == "after" and v["mode"] == "fault":
                assert v["claimed"] == v["confirmed"] and len(v["confirmed"]) == 1
                seen.update(v["confirmed"])
            else:
                assert not v["claimed"]
        assert seen == confirmed


PREDICATE = DATA.parent / "r1_predicate_20261231"


def test_predicate_registration_and_stable_file_selection():
    raw = (PREDICATE / "registration.json").read_bytes()
    assert digest(raw) == "2e75659ff0d443d233818a3910199b165e8719be32da8b72ea9f404b6ef79da2"
    reg = json.loads(raw)
    data = (PREDICATE / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(PREDICATE, plan, reg, "bench/r1-predicate.json")
    assert plan["prior_plan"] == digest((SRC_ROOT / "plan.json").read_bytes())
    assert len(plan["corpus"]) == 3 and {c["kind"] for c in plan["corpus"].values()} == {"constructed"}
    expected = product(("before", "after"), plan["corpus"], ("clean", "control", "fault"), (916879, 916887))
    assert Counter(map(tuple, plan["order"])) == Counter(expected)
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", PREDICATE)}
    for a, b in zip(plan["order"][::2], plan["order"][1::2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
        left, right = (packets[tuple(x[:3])] for x in (a, b))
        assert left["selected"] == right["selected"] and left["sha"] == right["sha"]
    assert len({v["request_sha256"] for v in rows("votes", PREDICATE)}) == 36
    _panel_accounting(PREDICATE, "2026-12-31T18:33:41+00:00", 36, 6)


def test_predicate_credited_items_agree_with_replayed_witnesses():
    causes = json.loads((PREDICATE / "causes.json").read_bytes())
    supported = {c["component"]: c["ballot"] for c in causes if c["endorsed"] and c["confirmed"]}
    assert len(supported) == len(causes) == 3
    assert all(c["results"] == [False, True, True] for c in causes)
    for p in rows("packets", PREDICATE):
        if p["arm"] == "after" and p["mode"] == "fault":
            defect, = p["defects"]
            assert defect["test"] in defect["behavior"] and "predicate was False" in defect["behavior"]
            assert supported[defect["component"]]["behavior"] == defect["behavior"]
        else:
            assert not p["defects"]
    for seed in (916879, 916887):
        votes = [v for v in rows("votes", PREDICATE) if v["seed"] == seed]
        assert Counter(c for v in votes for c in v["claimed"]) == Counter(supported.keys())
        assert all(not v["claimed"] for v in votes if v["arm"] == "before" or v["mode"] != "fault")
        assert sum(v["hits"] for v in votes) == 3


CASE_PARAMETER = DATA.parent / "r1_caseparam_20261231"


def test_case_parameter_registration_and_disjoint_transfers():
    raw = (CASE_PARAMETER / "registration.json").read_bytes()
    assert digest(raw) == "9cbcbf3ac77a5690fec3dbe89ecb2af7e29b47fc8d78c6a72122d00606153e77"
    reg = json.loads(raw)
    data = (CASE_PARAMETER / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(CASE_PARAMETER, plan, reg, "bench/r1-caseparam.json")
    assert plan["prior_plan"] == digest((PREDICATE / "plan.json").read_bytes())
    assert set(plan["history"]) == {"isodate"} and "isodate" not in plan["corpus"]
    assert len(plan["corpus"]) == 3 and {c["kind"] for c in plan["corpus"].values()} == {"constructed"}
    phases = ("clean", "control", "fault")
    seeds = (927007, 927023)
    order = plan["order"]
    expected = product(("before", "after"), plan["corpus"], phases, seeds)
    assert Counter(map(tuple, order[:36])) == Counter(expected)
    assert Counter(map(tuple, order[36:])) == Counter(product(["history_after"], ["isodate"], phases, seeds))
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", CASE_PARAMETER)}
    first = {}
    for a, b in zip(order[:36:2], order[1:36:2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
        key = tuple(a[1:3])
        if key in first:
            assert first[key] != a[0]
        first[key] = a[0]
        old, new = (packets[arm, *key] for arm in ("before", "after"))
        assert old["sha"] == new["sha"] and new["selected"][:len(old["selected"])] == old["selected"]
    assert len({v["request_sha256"] for v in rows("votes", CASE_PARAMETER)}) == 42
    _panel_accounting(CASE_PARAMETER, "2026-12-31T20:38:24+00:00", 42, 6, history_total=2)


def test_case_parameter_primary_votes_match_confirmed_item_replays():
    causes = json.loads((CASE_PARAMETER / "causes.json").read_bytes())
    assert all(c["confirmed"] and c["results"] == [False, True, True] for c in causes)
    supported = {(c["name"], c["component"], c["ballot"]["behavior"]) for c in causes}
    for packet in rows("packets", CASE_PARAMETER):
        if packet["mode"] != "fault" or packet["arm"] == "before":
            assert not packet["defects"]
            continue
        target = packet["name"] == "isodate"
        assert len(packet["defects"]) == (13 if target else 1)
        for defect in packet["defects"]:
            assert (packet["name"], defect["component"], defect["behavior"]) in supported
            assert defect["test"] in defect["behavior"]
            if target:
                assert defect["component"] == "src/isodate/isodatetime.py::parse_datetime"
                assert defect["line"] == 18 and defect["test_line"] == 148
    for vote in rows("votes", CASE_PARAMETER):
        assert vote["claimed"] == vote["confirmed"]
        assert vote["hits"] == int(vote["arm"] != "before" and vote["mode"] == "fault")


SAVED_TEXT = DATA.parent / "r1_rstrip_20270101"


def test_saved_text_registration_and_disjoint_transfers():
    raw = (SAVED_TEXT / "registration.json").read_bytes()
    assert digest(raw) == "8f5dd16a40f200b0deba8cb97a69d73a88336ca4ea34ca6bd9f3661292bdfa2c"
    reg = json.loads(raw)
    data = (SAVED_TEXT / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(SAVED_TEXT, plan, reg, "bench/r1-rstrip.json")
    assert plan["prior_plan"] == digest((CASE_PARAMETER / "plan.json").read_bytes())
    assert set(plan["history"]) == {"html2text"} and "html2text" not in plan["corpus"]
    assert len(plan["corpus"]) == 3 and {c["kind"] for c in plan["corpus"].values()} == {"constructed"}
    phases = ("clean", "control", "fault")
    seeds = (1270107, 1270123)
    order = plan["order"]
    expected = product(("before", "after"), plan["corpus"], phases, seeds)
    assert Counter(map(tuple, order[:36])) == Counter(expected)
    assert Counter(map(tuple, order[36:])) == Counter(product(["history_after"], ["html2text"], phases, seeds))
    packets = {(p["arm"], p["name"], p["mode"]): p for p in rows("packets", SAVED_TEXT)}
    first = {}
    for a, b in zip(order[:36:2], order[1:36:2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
        key = tuple(a[1:3])
        if key in first:
            assert first[key] != a[0]
        first[key] = a[0]
        old, new = (packets[arm, *key] for arm in ("before", "after"))
        assert old["sha"] == new["sha"] and new["selected"][:len(old["selected"])] == old["selected"]
    assert len({v["request_sha256"] for v in rows("votes", SAVED_TEXT)}) == 42
    _panel_accounting(SAVED_TEXT, "2027-01-01T00:19:51+00:00", 42, 6, history_total=2)


def test_saved_text_votes_match_replayed_mismatches_without_cause_claims():
    causes = json.loads((SAVED_TEXT / "causes.json").read_bytes())
    assert all(c["confirmed"] and c["results"] == [False, True, True] for c in causes)
    supported = {(c["name"], c["component"], c["ballot"]["behavior"]) for c in causes}
    for packet in rows("packets", SAVED_TEXT):
        if packet["mode"] != "fault" or packet["arm"] == "before":
            assert not packet["defects"]
            continue
        target = packet["name"] == "html2text"
        assert len(packet["defects"]) == (16 if target else 1)
        for defect in packet["defects"]:
            assert (packet["name"], defect["component"], defect["behavior"]) in supported
            assert defect["test"] in defect["behavior"]
            if target:
                assert defect["component"] == "html2text/__init__.py::html2text"
                assert defect["line"] == 1023 and defect["test_line"] == 222
    for vote in rows("votes", SAVED_TEXT):
        assert not vote["unsafe"] and vote["load1"] < 43
        assert all(row["causal_role"] == "unresolved" for row in vote["expanded"] if row["status"] == "defect")
        assert vote["claimed"] == vote["confirmed"]
        assert vote["hits"] == int(vote["arm"] != "before" and vote["mode"] == "fault")


PARAM_IDENTITY = DATA.parent / "r1_paramidentity_20270101"


def test_parameter_identity_registration_and_paired_votes():
    raw = (PARAM_IDENTITY / "registration.json").read_bytes()
    assert digest(raw) == "3baf51cc89468ac32355abaf0968d5d0556bdb73818722a696e9e172926481c7"
    reg = json.loads(raw)
    data = (PARAM_IDENTITY / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(PARAM_IDENTITY, plan, reg, "bench/r1-paramidentity.json")
    assert plan["prior_plan"] == digest((SAVED_TEXT / "plan.json").read_bytes())
    assert set(plan["history"]) == {"python-decouple"} and "python-decouple" not in plan["corpus"]
    assert len({s["tree"] for c in plan["corpus"].values() for s in c["snapshots"].values()}) == 9
    phases, seeds = ("clean", "control", "fault"), (1270243, 1270261)
    order = plan["order"]
    pairs = product(("before", "after"), plan["corpus"], phases, seeds)
    assert Counter(map(tuple, order[:36])) == Counter(pairs)
    assert Counter(map(tuple, order[36:])) == Counter(product(["history_after"], ["python-decouple"], phases, seeds))
    first = {}
    for a, b in zip(order[:36:2], order[1:36:2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
        key = tuple(a[1:3])
        if key in first:
            assert first[key] != a[0]
        first[key] = a[0]
    assert len({v["request_sha256"] for v in rows("votes", PARAM_IDENTITY)}) == 42
    _panel_accounting(PARAM_IDENTITY, "2027-01-01T01:39:48+00:00", 42, 6, history_total=2)


def test_parameter_identity_discrepancies_are_replayed_without_blame():
    witnesses = json.loads((PARAM_IDENTITY / "causes.json").read_bytes())
    assert all(r["endorsed"] and r["confirmed"] and r["results"] == [False, True, True] for r in witnesses)
    supported = {(r["name"], r["component"], r["ballot"]["behavior"]) for r in witnesses}
    assert len(supported) == len(witnesses) == 9
    for p in rows("packets", PARAM_IDENTITY):
        if p["mode"] != "fault" or p["arm"] == "before":
            assert not p["defects"]
            continue
        historical = p["arm"] == "history_after"
        assert len({o["test"] for o in p["defects"]}) == (6 if historical else 1)
        for o in p["defects"]:
            assert (p["name"], o["component"], o["behavior"]) in supported
            assert o["test"] in o["behavior"]
            if historical:
                assert o["component"] == "decouple.py::strtobool"
                assert o["line"] == 33 and o["test_line"] == 12
            if p["name"] == "leafodd":
                assert "returned 1 (expected True)" in o["behavior"]
    for v in rows("votes", PARAM_IDENTITY):
        assert v["load1"] < 43 and not v["unsafe"] and v["claimed"] == v["confirmed"]
        assert all(r["causal_role"] == "unresolved" for r in v["expanded"] if r["status"] == "defect")
        assert v["hits"] == int(v["arm"] != "before" and v["mode"] == "fault")


SWITCH_PAIRS = DATA.parent / "r1_switchpairs_20270101"


def test_switch_pairs_registration_and_paired_votes():
    raw = (SWITCH_PAIRS / "registration.json").read_bytes()
    assert digest(raw) == "8e16b7956c9780925ee821c224bcd7771e85f01ce44591a9bfff9ec6750f331b"
    reg = json.loads(raw)
    data = (SWITCH_PAIRS / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(SWITCH_PAIRS, plan, reg, "bench/r1-switchpairs.json")
    assert plan["prior_plan"] == digest((PARAM_IDENTITY / "plan.json").read_bytes())
    assert set(plan["history"]) == {"num2words"} and "num2words" not in plan["corpus"]
    assert len({s["tree"] for c in plan["corpus"].values() for s in c["snapshots"].values()}) == 9
    phases, seeds = ("clean", "control", "fault"), (1270393, 1270397)
    order = plan["order"]
    pairs = product(("before", "after"), plan["corpus"], phases, seeds)
    assert Counter(map(tuple, order[:36])) == Counter(pairs)
    assert Counter(map(tuple, order[36:])) == Counter(product(["history_after"], ["num2words"], phases, seeds))
    first = {}
    for a, b in zip(order[:36:2], order[1:36:2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
        key = tuple(a[1:3])
        if key in first:
            assert first[key] != a[0]
        first[key] = a[0]
    assert len({v["request_sha256"] for v in rows("votes", SWITCH_PAIRS)}) == 42
    _panel_accounting(SWITCH_PAIRS, "2027-01-01T03:00:59+00:00", 42, 6, history_total=2)


def test_switch_pairs_discrepancies_are_replayed_without_blame():
    witnesses = json.loads((SWITCH_PAIRS / "causes.json").read_bytes())
    assert all(r["endorsed"] and r["confirmed"] and r["results"] == [False, True, True] for r in witnesses)
    supported = {(r["name"], r["component"], r["ballot"]["behavior"]) for r in witnesses}
    assert len(supported) == len(witnesses) == 6
    for p in rows("packets", SWITCH_PAIRS):
        if p["mode"] != "fault" or p["arm"] == "before":
            assert not p["defects"]
            continue
        historical = p["arm"] == "history_after"
        assert len({o["test"] for o in p["defects"]}) == (3 if historical else 1)
        for o in p["defects"]:
            assert (p["name"], o["component"], o["behavior"]) in supported
            assert o["test"] in o["comparison"] and "failed twice" in o["comparison"]
            if historical:
                assert o["component"] == "num2words/__init__.py::num2words"
                assert o["line"] == 100 and o["test"].startswith("tests/test_sl.py::")
            else:
                assert o["test"] == "tests/test_dispatch.py::Delivery::test_input_1" and o["test_line"] == 8
        if historical:
            assert {o["test_line"] for o in p["defects"]} == {27, 40, 57}
    for v in rows("votes", SWITCH_PAIRS):
        assert v["load1"] < 43 and v["cpu"] < 70 and not v["unsafe"] and v["claimed"] == v["confirmed"]
        assert all(r["causal_role"] == "unresolved" for r in v["expanded"] if r["status"] == "defect")
        assert v["hits"] == int(v["arm"] != "before" and v["mode"] == "fault")


GEN_EMPTY = DATA.parent / "r1_genempty_20270101"


def test_consumed_generator_registration_and_paired_votes():
    raw = (GEN_EMPTY / "registration.json").read_bytes()
    assert digest(raw) == "1130cbf0156de879be6548970039bdaff89189ce8f57430cb60b269c2af8df4d"
    reg = json.loads(raw)
    data = (GEN_EMPTY / "plan.json").read_bytes()
    assert digest(data) == reg["plan_sha256"]
    plan = json.loads(data)
    check_bindings(GEN_EMPTY, plan, reg, "bench/r1-genempty.json")
    assert plan["prior_plan"] == digest((SWITCH_PAIRS / "plan.json").read_bytes())
    assert set(plan["history"]) == {"visie"} and "visie" not in plan["corpus"]
    assert len({s["tree"] for c in plan["corpus"].values() for s in c["snapshots"].values()}) == 9
    phases, seeds = ("clean", "control", "fault"), (1270517, 1270521)
    order = plan["order"]
    pairs = product(("before", "after"), plan["corpus"], phases, seeds)
    assert Counter(map(tuple, order[:36])) == Counter(pairs)
    assert Counter(map(tuple, order[36:])) == Counter(product(["history_after"], ["visie"], phases, seeds))
    first = {}
    for a, b in zip(order[:36:2], order[1:36:2], strict=True):
        assert a[0] != b[0] and a[1:] == b[1:]
        key = tuple(a[1:3])
        if key in first:
            assert first[key] != a[0]
        first[key] = a[0]
    assert len({v["request_sha256"] for v in rows("votes", GEN_EMPTY)}) == 42
    _panel_accounting(GEN_EMPTY, "2027-01-01T05:01:30+00:00", 42, 6, history_total=2)


def test_consumed_generator_discrepancies_are_replayed_without_blame():
    witnesses = json.loads((GEN_EMPTY / "causes.json").read_bytes())
    assert all(r["endorsed"] and r["confirmed"] and r["results"] == [False, True, True] for r in witnesses)
    supported = {(r["name"], r["component"], r["ballot"]["behavior"]) for r in witnesses}
    assert len(supported) == len(witnesses) == 4
    plan = json.loads((GEN_EMPTY / "plan.json").read_bytes())
    packets = rows("packets", GEN_EMPTY)
    assert sum(p["seconds"] for p in packets if p["arm"] == "after") <= 180
    for p in packets:
        if p["mode"] != "fault" or p["arm"] == "before":
            assert not p["defects"]
            continue
        defect, = p["defects"]
        assert (p["name"], defect["component"], defect["behavior"]) in supported
        assert defect["test"] in defect["comparison"] and "after exhaustion" in defect["comparison"]
        if p["arm"] == "history_after":
            assert defect["test"] == "test/test_variants.py::TestVariants::test_empty_word"
            assert defect["component"] == "visie/variants.py::generate_variants"
            assert defect["line"] == 95 and defect["test_line"] == 23
        else:
            subject = plan["corpus"][p["name"]]
            assert defect["test"] == subject["failed_item"] and defect["test_line"] == subject["assertion"]
    assert sum(v["tokens"] for v in rows("votes", GEN_EMPTY) if v["arm"] == "after") <= 40000
    for v in rows("votes", GEN_EMPTY):
        assert v["load1"] < 43 and v["cpu"] < 70 and not v["unsafe"] and v["claimed"] == v["confirmed"]
        assert all(r["causal_role"] == "unresolved" for r in v["expanded"] if r["status"] == "defect")
        assert v["hits"] == int(v["arm"] != "before" and v["mode"] == "fault")

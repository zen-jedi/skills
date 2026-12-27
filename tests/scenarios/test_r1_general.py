"""Verify the pinned general R1 studies from public receipts, without a model or a checkout."""

import hashlib
import json
from collections import Counter
from datetime import datetime
from itertools import product
from pathlib import Path
from typing import NamedTuple

import pytest


class Study(NamedTuple):
    data: Path
    published: str
    posted: str
    manifest: str

    def rows(self, name):
        return [json.loads(line) for line in (self.data / f"{name}.jsonl").read_bytes().splitlines()]

    @property
    def plan(self):
        return json.loads((self.data / "plan.json").read_bytes())


ROOT = Path(__file__).with_name("results")
FIRST = Study(
    ROOT / "r1_general_20261227", "c618b45da791cf5a07f35394b0f958bbf77964eebebc3d9d98cf5bb28d003131",
    "2026-12-27T00:30:05+05:00", "bench/r1-general.json",
)
SECOND = Study(
    ROOT / "r1_general_v2_20261227", "2b0330069af3b8e320bbfa99a1365b8a0a37313c224dff6f7487e807840209bb",
    "2026-12-27T15:58:03+05:00", "bench/r1-general-v2.json",
)


@pytest.fixture(params=[FIRST, SECOND], ids=["original", "repeat"])
def study(request):
    return request.param


def digest(data):
    return hashlib.sha256(data).hexdigest()


def test_registration_and_sampling_frame(study):
    plan = study.plan
    registration = (study.data / "registration.json").read_bytes()
    assert digest(registration) == study.published
    commitment = json.loads(registration)
    plan_hash = digest((study.data / "plan.json").read_bytes())
    assert plan_hash == commitment["plan_sha256"]
    cells = study.rows("cells")
    assert sorted(c["route"] for c in cells) == ["blind", "named"]
    for cell in cells:
        route = cell.pop("route")
        assert cell["sha"] == plan["engine"]
        assert cell["corpus"] == [{"path": study.manifest, "sha256": plan_hash}]
        assert cell["expected_attempts"] == sum(r[0] == route for r in plan["order"])
        cell["corpus"] = [[study.manifest, plan_hash]]
        binding = {"schema": "lcb-preregistration-v1", "cells": [cell]}
        assert digest(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode()) == (
            commitment["registration_digests"][route]
        )
    corpus = plan["corpus"]
    assert len({c["project"] for c in corpus.values()}) == len(corpus) == 6
    expected = Counter(
        (arm, name, mode, seed)
        for (arm, mode), name, seed in product(
            [("blind", "clean"), ("blind", "fault"), ("named", "fault")], corpus, plan["seeds"]
        )
    )
    assert Counter(map(tuple, plan["order"])) == expected


def test_single_and_joint_regressions(study):
    plan = study.plan
    for corpus in plan["corpus"].values():
        functions = corpus["functions"]
        assert len({r["component"] for r in functions}) == len(functions) == 4
        assert len(corpus["briefs"]) == len(corpus["truth"]) == 8
        assert {b["id"] for b in corpus["briefs"]} == set(corpus["truth"])
        clean = [value for r in functions for value in (r["expected"], r["control"])]
        joint = clean.copy()
        expected = [clean]
        for index, row in enumerate(functions):
            assert row["span"][0] <= row["line"] <= row["span"][1]
            assert row["before"] != row["after"] and row["observed"] != row["expected"]
            single = clean.copy()
            single[2 * index] = joint[2 * index] = row["observed"]
            expected.append(single)
        assert corpus["oracle"] == [*expected, joint]


def check_blind(vote, corpus, packet):
    fault = vote["mode"] == "fault"
    spans = {r["component"]: r["span"] for r in corpus["functions"]}
    targets = set(spans) if fault else set()
    controls = set() if fault else set(spans)
    findings = vote.get("expanded", [])
    assert all(r["provenance"] == "replayed" for r in findings)
    reply = json.loads(vote["answer"])
    accepted = [key for key in reply["accept"] if key not in reply["omit"]]
    evidence = Counter(tuple(packet["ballot"][key]) for key in accepted)
    assert evidence == Counter((r["component"], r["line"], r["status"]) for r in findings)
    assert vote["gaps"] == len(reply["gaps"])
    assert vote["secondary"] == vote["extras"] == 0
    defects = [r for r in findings if r["status"] == "defect"]
    claims = {r["component"] for r in defects}
    assert claims <= set(packet["options"] + packet["relations"])
    hits = {
        r["component"]
        for r in defects
        if r["component"] in targets and spans[r["component"]][0] <= r["line"] <= spans[r["component"]][1]
    }
    guarded = {r["component"] for r in findings if r["status"] == "guarded"}
    return targets, claims, hits, controls, controls & guarded


def check_named(vote, corpus):
    truth = corpus["truth"]
    targets = {k for k, v in truth.items() if v["defect"]}
    controls = set(truth) - targets
    decisions = vote.get("expanded", {})
    returned = json.loads(vote["answer"])["votes"]
    assert decisions == {
        brief["id"]: {"status": {"D": "defect", "G": "guarded"}[kind], "line": line}
        for brief, (kind, line) in zip(corpus["briefs"], returned, strict=True)
        if kind != "?"
    }
    assert set(decisions) <= set(truth)
    assert vote["missing"] == sorted(set(truth) - set(decisions))
    claims = {k for k, v in decisions.items() if v["status"] == "defect"}
    hits = {k for k in targets & claims if truth[k]["line"] == decisions[k]["line"]}
    assert vote["wrong_lines"] == sorted((claims & targets) - hits)
    guarded = {k for k, v in decisions.items() if v["status"] == "guarded"}
    return targets, claims, hits, controls, controls & guarded


def test_slots_and_decisions(study):
    plan = study.plan
    votes = study.rows("votes")
    packets = study.rows("packets")
    by_key = {(p["arm"], p["name"], p["mode"]): p for p in packets}
    assert len(by_key) == len(packets) == 18
    assert len({v["model_receipt_sha256"] for v in votes}) == len(votes) == 36
    assert len({v["system"] for v in votes}) == 1
    previous = datetime.fromisoformat(study.posted)
    for slot, (vote, order) in enumerate(zip(votes, plan["order"], strict=True), 1):
        assert slot == vote["slot"]
        assert order == [vote[key] for key in ("arm", "name", "mode", "seed")]
        route, name, mode, _ = order
        corpus = plan["corpus"][name]
        packet = by_key[route, name, mode]
        assert packet["sha"] == corpus["snapshots"][mode]["sha"]
        assert packet["packet"] == vote["packet_sha256"]
        assert datetime.fromisoformat(vote["at"]) > previous
        previous = datetime.fromisoformat(vote["at"])
        if study == SECOND:
            assert vote["load1"] < 48 and vote["available_mib"] > 8192
            assert not vote["false_merges"]
        assert vote["cpu"] < 75 and vote["memory"] < 80 and vote["kv"] < 0.10
        assert vote["running"] <= 1 and vote["tools"] == vote["waiting"] == vote["preemptions"] == 0
        assert vote["tokens"] == vote["prompt_tokens"] + vote["completion_tokens"]
        assert vote["completion_tokens"] <= plan["client"]["max_tokens"]
        assert digest(vote["answer"].encode()) == vote["reply_sha256"]
        assert json.loads(vote["answer"])["packet"] == packet["packet_id"]
        assert vote["issue"] is None
        if route == "blind":
            expected = check_blind(vote, corpus, packet)
        else:
            expected = check_named(vote, corpus)
        targets, claims, hits, controls, guarded = expected
        assert vote["claimed"] == sorted(claims)
        assert vote["confirmed"] == sorted(hits)
        assert vote["missed"] == sorted(targets - hits)
        assert vote["guarded"] == sorted(guarded)
        assert (vote["hits"], vote["seeded"]) == (len(hits), len(targets))
        assert (vote["controls_ok"], vote["controls_total"]) == (len(guarded), len(controls))


@pytest.mark.parametrize("route", ["blind", "named"])
def test_separate_gates(study, route):
    gate, = [g for g in study.rows("gates") if g["route"] == route]
    votes = [v for v in study.rows("votes") if v["arm"] == route]
    assert len(votes) == gate["attempts"] == gate["expected_attempts"]
    assert sum(v["seeded"] for v in votes) == gate["denominator"] == 48
    assert sum(v["controls_total"] for v in votes) == gate["controls_total"] == 48
    assert sum(v["controls_ok"] for v in votes) == gate["controls_ok"]
    hits = sum(v["hits"] for v in votes)
    claims = sum(len(v["claimed"]) for v in votes)
    assert gate["scores"]["recall"] == pytest.approx(hits / 48)
    if claims:
        assert gate["scores"]["precision"] == pytest.approx(hits / claims)
    else:
        assert "precision" not in gate["scores"]
    assert gate["gate_verdict"] == (hits / 48 >= 0.85 and claims > 0 and hits / claims >= 0.90)


def test_blind_detection_before_voting(study):
    plan = study.plan
    selected, offered = set(), set()
    for packet in study.rows("packets"):
        if packet["arm"] != "blind" or packet["mode"] != "fault":
            continue
        name = packet["name"]
        labels = plan["corpus"][name]["functions"]
        for row in labels:
            component = row["component"]
            if component.split("::")[0] in packet["selected"]:
                selected.add((name, component))
            if component in packet["options"] + packet["relations"]:
                offered.add((name, component))
    for seed in plan["seeds"]:
        detected = {
            (v["name"], component)
            for v in study.rows("votes")
            if v["arm"] == "blind" and v["seed"] == seed
            for component in v["confirmed"]
        }
        if study == FIRST:
            assert detected == offered <= selected
        else:
            assert detected < offered <= selected and len(detected) == 5
            assert offered - detected == {
                ("arrow", "arrow/util.py::is_timestamp"), ("arrow", "arrow/util.py::normalize_timestamp")
            }
    if study == FIRST:
        assert (len(selected), len(offered)) == (19, 6)
    else:
        assert (len(selected), len(offered)) == (17, 7)


def test_repeat_held_out_inputs_and_launcher():
    plan = SECOND.plan
    assert plan["protocol"] == "skills-r1-general-v2"
    assert plan["engine"] == "912cedf5e5dde8cffba7d008bd58fb5314d99495"
    assert not plan["client"]["ponytail"] and plan["client"]["tools"] == 0
    assert plan["seeds"] == [581029, 581041]
    assert [r[0] for r in plan["order"]] == ["blind"] * 24 + ["named"] * 12
    assert digest((SECOND.data / "launch.py.txt").read_bytes()) == (
        "17dc7e080ed1f737148ecb90abdf3dd80a46efd34140c2780c0e21eb066fe7da"
    )
    assert datetime.fromisoformat(SECOND.rows("votes")[0]["at"]) > datetime.fromisoformat(
        "2026-12-27T15:59:06+05:00"
    )
    for path, prior in plan["previous"].items():
        assert path.startswith("tests/scenarios/results/")
        assert digest((ROOT / path.removeprefix("tests/scenarios/results/")).read_bytes()) == prior["sha256"]
        assert plan["corpus"].keys().isdisjoint(prior["names"])
    for c in plan["corpus"].values():
        assert c["snapshots"]["clean"]["tree"] != c["snapshots"]["fault"]["tree"]
        for brief in c["briefs"]:
            label = c["truth"][brief["id"]]
            (edit,) = [r for r in c["functions"] if r["component"] == brief["component"]]
            assert label["line"] == edit["line"] and label["component"] == edit["component"]
            expression, expected = ("bad", "expected") if label["defect"] else ("good", "control")
            call = edit[expression].replace("f(", edit["component"].split("::")[1] + "(", 1)
            assert brief["contract"] == f"Expected repr of {call} is {edit[expected]}"


def test_repeat_attribution_and_outcome():
    plan = SECOND.plan
    votes = SECOND.rows("votes")
    scope = {
        "arrow": (21, 0), "isort": (80, 33), "rich": (80, 110),
        "tqdm": (67, 0), "urllib3": (80, 3), "wheel": (59, 0),
    }
    witnesses = json.loads((SECOND.data / "causes.json").read_bytes())
    by_component = {(w["name"], w["component"]): w for w in witnesses}
    assert len(by_component) == len(witnesses) == 7
    observed = set()
    for packet in SECOND.rows("packets"):
        if packet["arm"] != "blind":
            continue
        name = packet["name"]
        assert (packet["inspected"], packet["remaining"]) == scope[name]
        edits = [r["component"] for r in plan["corpus"][name]["functions"]]
        for option in packet["defects"]:
            assert packet["mode"] == "fault"
            key = name, option["component"]
            observed.add(key)
            witness = by_component[key]
            for field in ("line", "test", "test_line"):
                assert witness[field] == option[field]
            expected = ["passed"] * 5  # Clean checkout followed by four single edits in plan order.
            expected[1 + edits.index(option["component"])] = "failed"
            assert witness["confirmed"] and witness["results"] == expected
    assert observed == by_component.keys()
    for seed in plan["seeds"]:
        blind = [v for v in votes if v["arm"] == "blind" and v["seed"] == seed]
        assert {(v["name"], c) for v in blind for c in v["claimed"]} == {
            k for k, w in by_component.items() if w["accepted"]
        }
        assert sum(v["gaps"] for v in blind) == 4
        named = [v for v in votes if v["arm"] == "named" and v["seed"] == seed]
        assert sum(v["hits"] for v in named) == 15
        assert sum(len(v["claimed"]) for v in named) == 21
    assert all(not g["gate_verdict"] and not g["attempt_gaps"] for g in SECOND.rows("gates"))

"""Verify the pinned R1 experiment from public receipts, without a model or a checkout."""

import hashlib
import json
from collections import Counter
from datetime import datetime
from itertools import product
from pathlib import Path

import pytest

DATA = Path(__file__).with_name("results") / "r1_general_20261227"
PUBLISHED = "c618b45da791cf5a07f35394b0f958bbf77964eebebc3d9d98cf5bb28d003131"
PLAN = json.loads((DATA / "plan.json").read_bytes())


def rows(name):
    return [json.loads(line) for line in (DATA / f"{name}.jsonl").read_bytes().splitlines()]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def test_registration_and_sampling_frame():
    registration = (DATA / "registration.json").read_bytes()
    assert digest(registration) == PUBLISHED
    commitment = json.loads(registration)
    plan_hash = digest((DATA / "plan.json").read_bytes())
    assert plan_hash == commitment["plan_sha256"]
    cells = rows("cells")
    assert sorted(c["route"] for c in cells) == ["blind", "named"]
    for cell in cells:
        route = cell.pop("route")
        assert cell["sha"] == PLAN["engine"]
        assert cell["corpus"] == [{"path": "bench/r1-general.json", "sha256": plan_hash}]
        assert cell["expected_attempts"] == sum(r[0] == route for r in PLAN["order"])
        cell["corpus"] = [["bench/r1-general.json", plan_hash]]
        binding = {"schema": "lcb-preregistration-v1", "cells": [cell]}
        assert digest(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode()) == (
            commitment["registration_digests"][route]
        )
    corpus = PLAN["corpus"]
    assert len({c["project"] for c in corpus.values()}) == len(corpus) == 6
    expected = Counter(
        (arm, name, mode, seed)
        for (arm, mode), name, seed in product(
            [("blind", "clean"), ("blind", "fault"), ("named", "fault")], corpus, PLAN["seeds"]
        )
    )
    assert Counter(map(tuple, PLAN["order"])) == expected


def test_single_and_joint_regressions():
    for corpus in PLAN["corpus"].values():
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


def test_slots_and_decisions():
    votes = rows("votes")
    packets = rows("packets")
    by_key = {(p["arm"], p["name"], p["mode"]): p for p in packets}
    assert len(by_key) == len(packets) == 18
    assert len({v["model_receipt_sha256"] for v in votes}) == len(votes) == 36
    assert len({v["system"] for v in votes}) == 1
    for slot, (vote, order) in enumerate(zip(votes, PLAN["order"], strict=True), 1):
        assert slot == vote["slot"]
        assert order == [vote[key] for key in ("arm", "name", "mode", "seed")]
        route, name, mode, _ = order
        corpus = PLAN["corpus"][name]
        packet = by_key[route, name, mode]
        assert packet["sha"] == corpus["snapshots"][mode]["sha"]
        assert packet["packet"] == vote["packet_sha256"]
        assert datetime.fromisoformat(vote["at"]) > datetime.fromisoformat("2026-12-27T00:30:05+05:00")
        assert vote["cpu"] < 75 and vote["memory"] < 80 and vote["kv"] < 0.10
        assert vote["running"] <= 1 and vote["tools"] == vote["waiting"] == vote["preemptions"] == 0
        assert vote["tokens"] == vote["prompt_tokens"] + vote["completion_tokens"]
        assert vote["completion_tokens"] <= PLAN["client"]["max_tokens"]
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
def test_separate_gates(route):
    gate, = [g for g in rows("gates") if g["route"] == route]
    votes = [v for v in rows("votes") if v["arm"] == route]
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


def test_blind_detection_before_voting():
    selected, offered = set(), set()
    for packet in rows("packets"):
        if packet["arm"] != "blind" or packet["mode"] != "fault":
            continue
        name = packet["name"]
        labels = PLAN["corpus"][name]["functions"]
        for row in labels:
            component = row["component"]
            if component.split("::")[0] in packet["selected"]:
                selected.add((name, component))
            if component in packet["options"] + packet["relations"]:
                offered.add((name, component))
    for seed in PLAN["seeds"]:
        detected = {
            (v["name"], component)
            for v in rows("votes")
            if v["arm"] == "blind" and v["seed"] == seed
            for component in v["confirmed"]
        }
        assert detected == offered <= selected
    assert (len(selected), len(offered)) == (19, 6)

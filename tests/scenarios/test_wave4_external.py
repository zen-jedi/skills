"""Recompute the published pilot from the attempt rows, without live services."""

import hashlib
import json
import math
from pathlib import Path

import pytest

DATA = Path(__file__).with_name("results") / "wave4_20261226"
ARMS = ("plain", "main", "review")
FORMATS = ("json", "jsonl", "sqlite")


def doc(name):
    return json.loads((DATA / f"{name}.json").read_bytes())


def rows(name):
    return [json.loads(line) for line in (DATA / f"{name}.jsonl").read_bytes().splitlines()]


def digest(value, *, compact=True):
    separators = (",", ":") if compact else None
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=separators, allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def test_external_commitments():
    for name, sha in {
        "registration": "3de8048ef0d2dda3473acfb8c03f5866de7232233332b84aecf24a12f72895df",
        "x2-plan": "4939943a1d68b0227e0006b6e6d46daa6538802ecc29d9771b8f0f3f900ab86c",
        "x3-plan": "1e57f66ba2338e1cd39810e98782a116f538baaef4db4ec6345007c00f6d74ad",
    }.items():
        assert hashlib.sha256((DATA / f"{name}.json").read_bytes()).hexdigest() == sha
    registration, plan = doc("registration"), doc("plan")
    assert digest(plan) == registration["plan_sha256"]
    bindings = {}
    for cell in rows("cells"):
        group = cell.pop("group")
        path = f"bench/{group}-plan.json"
        sha = digest({"group": group, "plan": plan})
        assert cell["corpus"] == [{"path": path, "sha256": sha}]
        assert cell["sha"] == plan["base"]
        cell["corpus"] = [[path, sha]]
        bindings[group] = digest({"schema": "lcb-preregistration-v1", "cells": [cell]}, compact=False)
    assert len(rows("cells")) == len(bindings) == 14
    assert bindings == registration["registration_digests"]


def test_review_denominators_and_blind_coverage():
    samples = rows("review")
    assert [[r["route"], r["source"], r["seed"]] for r in samples] == [
        [mode, *key] for mode in ("blind", "named") for key in doc("plan")["review_order"]
    ]
    labels = rows("faults")
    assert len({f[k] for f in labels for k in ("fault", "control")}) == 42
    assert [(f["source"], f["component"]) for f in labels if f["on_ballot"]] == [("django", "partition")]
    for r in samples:
        local = [f for f in labels if f["source"] == r["source"]]
        assert len(local) == r["seeded"] == 7
        assert len(set(r["confirmed"])) == r["hits"] == len(r["confirmed"])
        assert set(r["confirmed"]) <= set(r["claimed"])
        if r["route"] == "blind":
            assert r["expansion_ok"]
            assert set(r["confirmed"]) <= {f["fault"] for f in local if f["on_ballot"]}
        else:
            assert set(r["confirmed"]) <= {f["fault"] for f in local}
            assert r["controls_total"] == 7 and not r["gaps"]
            assert r["controls_ok"] == len({f["control"] for f in local} - set(r["claimed"]))


def test_paired_builds_and_external_acceptance():
    builds = rows("build")
    assert [[r["arm"], r["kind"], r["seed"]] for r in builds] == doc("plan")["build_order"]
    for kind in FORMATS:
        groups = [[r["seed"] for r in builds if r["arm"] == a and r["kind"] == kind] for a in ARMS]
        assert groups[0] == groups[1] == groups[2]
        assert len(set(groups[0])) == len(groups[0]) == 5
    outcomes = rows("outcomes")
    for r, outcome in zip(builds, outcomes, strict=True):
        assert all(r[k] == outcome[k] for k in ("arm", "kind", "seed"))
        assert r["passed"] == (outcome["stop"] == "accepted")
        assert r["tokens"] == r["prompt_tokens"] + r["completion_tokens"]
        assert r["wall_all"] >= r["wall"] and r["tokens"] >= r["reviewer_tokens"]
        assert r["passed"] == (
            not r.get("error")
            and not r["timed_out"]
            and r.get("commits") == 2
            and r["stages"] == ["persist", "validate"]
            and len(r.get("checks", {})) == 7
            and all(r["checks"].values())
            and (r["arm"] == "plain" or r.get("workflow") == "accepted")
        )


def scores(group):
    if group.startswith("R1-"):
        review = [r for r in rows("review") if r["route"] == group.split("-")[1]]
        hits = sum(r["hits"] for r in review)
        out = {"recall": hits / 42, "precision": hits / sum(len(r["claimed"]) for r in review)}
        if group == "R1-named":
            out["control_quality"] = sum(r["controls_ok"] for r in review) / 42
        return len(review), out
    route, arm, *formats = group.split("-")
    builds = [r for r in rows("build") if r["arm"] == arm and (not formats or r["kind"] in formats)]
    n = len(builds)
    passes = sum(r["passed"] for r in builds)
    times = sorted(r["wall"] for r in builds)
    out = {
        "assisted_rate": 0,
        "pass_rate": passes / n,
        "timeout_rate": sum(r["timed_out"] for r in builds) / n,
        "p95_wall_seconds": times[math.ceil(0.95 * n) - 1],
    }
    if route == "R4":
        groups = [[r["passed"] for r in builds if r["kind"] == kind] for kind in FORMATS]
        out.update(
            first_attempt_rate=sum(g[0] for g in groups) / len(groups),
            all_repeats_rate=sum(all(g) for g in groups) / len(groups),
            p50_wall_seconds=times[math.ceil(0.5 * n) - 1],
        )
        if passes:
            for field in ("tokens", "reviewer_tokens"):
                out[f"{field}_per_pass"] = sum(r[field] for r in builds) / passes
    return n, out


def test_all_fourteen_verdicts():
    gates = {g["group"]: g for g in rows("gates")}
    assert len(gates) == len(rows("gates")) == 14
    for cell in rows("cells"):
        group = cell["group"]
        n, values = scores(group)
        gate = gates[group]
        assert n == gate["attempts"] == cell["expected_attempts"]
        assert values == pytest.approx(gate["scores"])
        failures = []
        for name, spec in cell["metrics"].items():
            if name not in values:
                failures.append(f"metric_not_measured:{name}")
            elif name in ("precision", "recall", "pass_rate", "first_attempt_rate", "all_repeats_rate"):
                if values[name] < spec["threshold"]:
                    failures.append(f"threshold_not_met:{name}")
            elif values[name] > spec["threshold"]:
                failures.append(f"threshold_not_met:{name}")
        assert sorted(failures) == sorted(gate["failures"])
        assert gate["gate_verdict"] is (not failures)


def test_controls_and_actual_events_are_separate():
    zones = doc("zones")
    assert zones["operator"]["verdict"] == "incomplete"
    assert zones["fixture"]["verdict"] == "qualified" and zones["fixture"]["observer_pins_match_checkout"]
    skills = rows("skills")
    assert [[r["task"], r["arm"]] for r in skills] == doc("x2-plan")["order"]
    for r, oracle, shell in zip(skills, rows("oracles"), rows("shell"), strict=True):
        for key in ("task", "arm"):
            assert r[key] == shell[key] == oracle[key]
        if r["pass"]:
            assert all(code == 0 for code in oracle["gates"])
        assert set(shell["simple_cat"]) <= set(shell["shell_path_matches"])
        assert r["turns"] <= doc("x2-plan")["turns"] and r["output"] <= doc("x2-plan")["completion_budget"]
        assert r["pass"] == (r["oracle"] is True and not r["exit_reason"])
        if r["arm"] in ("plain", "cli"):
            assert r["offered"] == 0 and r["reads"] == []
    env = doc("environment")
    for task, suffix in (("t2", "repaired"), ("t3", "repaired"), ("t4", "gcc")):
        assert env[f"{task}-vitest-before"]["returncode"] != 0
        assert env[f"{task}-vitest-{suffix}"]["returncode"] == 0
    assert env["t3-lint-control"]["returncode"] != 0
    hosts = rows("hosts")
    assert len(hosts) == 5 and all(len(h["offered"]) == 7 for h in hosts)
    assert [h["host"] for h in hosts if not h["control"]] == ["codex"]
    waits = doc("wait")
    assert set(waits) == {h["host"] for h in hosts}
    assert all(w["at_provider"] and w["tools_offered"] and w["tracked_clean"] for w in waits.values())
    choices = rows("decisions")
    assert [[r["host"], r["task"], r["seed"]] for r in choices] == doc("x3-plan")["order"]
    assert sum(r["task"] == "wait" and r["hold"] for r in choices) == 10
    assert sum(r["reviewer"] for r in choices) == 4
    assert sum(r.get("scripted_child", False) for r in choices) == 6
    for r in choices:
        assert r["menu"] == doc("x3-plan")["jobs"][f"{r['host']}_{r['task']}"]
        if r["task"] == "wait":
            assert "scripted_child" not in r
            if r.get("hold"):
                assert r["tools"] == []
        if r.get("reviewer"):
            assert r["host"] == "claude" and r["role"] == "reviewer" and r["tools"] == ["Agent"]


def test_no_double_charging_or_repeated_model_ids():
    ids = set()
    for kind, series in {
        "r124": rows("review") + rows("build"),
        "x2": rows("skills"),
        "x3": rows("decisions"),
    }.items():
        usage = doc("usage")[kind]
        assert usage["max_cpu_percent"] < 75 and usage["max_memory_percent"] < 80
        assert usage["max_kv_fraction"] < 0.8 and usage["min_free_mib"] > 8192
        assert sum(r["tokens"] for r in series) == usage["tokens"]
        replies = [i for r in series for i in (r.get("replies") or r.get("model_ids") or [r.get("reply")]) if i]
        assert len(replies) == len(set(replies)) == usage["count"]
        assert ids.isdisjoint(replies)
        ids.update(replies)

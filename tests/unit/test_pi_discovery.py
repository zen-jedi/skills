"""Offline controls for the isolated Pi discovery baseline, with no model calls."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scenarios"))


@pytest.fixture
def example():
    import score_pi_discovery as pi

    plan = pi.profile("a" * 40)
    rows = []
    for n, (case, (_, prompt, expected)) in enumerate(pi.corpus().items()):
        reads = []
        if expected:
            reads.append({"path": f"/skills/{expected}/SKILL.md", "sha256": plan["skills"][expected], "ok": True})
        rows.append({
            "id": case, "prompt_sha256": pi.digest((prompt + plan["suffix"]).encode()),
            "models": [plan["model"]], "pi_models": [plan["model"]], "exit": 0, "ended": True, "stop": "stop",
            "requests": [pi.digest(str(n).encode())], "reads": reads, "wall_seconds": 2.0, "tokens": 10,
        })
    return pi, plan, rows


def test_scope_and_cross_routing_controls(example):
    pi, plan, rows = example
    scores = pi.score(plan, rows)
    assert {k: (v["positive_total"], v["negative_total"]) for k, v in scores.items()} == {
        "tasks": (22, 4), "yaml": (24, 11),
    }
    assert all(v["qualified"] and v["exact_single_skill_match"] == 1 for v in scores.values())
    assert pi.corpus()["tg-neg-3"][2] == "lcb-greenfield-build"


@pytest.mark.parametrize("defect", ["empty", "duplicate", "dropped", "prompt", "receipt", "model", "skill"])
def test_reject_mismatched_inputs_and_reused_receipts(example, defect):
    pi, plan, rows = example
    if defect == "empty":
        rows.clear()
    elif defect == "duplicate":
        rows[-1] = rows[0]
    elif defect == "dropped":
        rows.pop()
    elif defect == "prompt":
        rows[0]["prompt_sha256"] = "f" * 64
    elif defect == "receipt":
        rows[1]["requests"] = rows[0]["requests"]
    elif defect == "model":
        plan["model"] = "another"
    else:
        plan["skills"]["lcb-spec-plan"] = "f" * 64
    with pytest.raises(ValueError):
        pi.score(plan, rows)


@pytest.mark.parametrize("change", [{"exit": 1}, {"stop": "error"}, {"ended": False}])
def test_transport_errors_do_not_become_true_negatives(example, change):
    pi, plan, rows = example
    next(r for r in rows if r["id"] == "d17").update(change)
    scores = pi.score(plan, rows)
    assert not scores["tasks"]["qualified"] and scores["tasks"]["negative_false_trigger_rate"] is None
    assert scores["tasks"]["invalid_count"] == 1 and scores["yaml"]["qualified"]


def test_unverified_identity_and_modified_skill_content_never_qualify(example):
    pi, plan, rows = example
    next(r for r in rows if r["id"] == "d01")["models"] = ["different"]
    scores = pi.score(plan, rows)
    assert scores["tasks"]["qualification_issues"] == ["model_unverified"]
    other = copy.deepcopy(rows)
    next(r for r in other if r["id"] == "d21")["reads"][0]["sha256"] = "0" * 64
    with pytest.raises(ValueError):
        pi.score(plan, other)


@pytest.mark.parametrize("change", [
    {"exit": False}, {"tokens": True}, {"requests": {"0" * 64: 1}}, {"wall_seconds": 106},
    {"reads": [{"path": "/skills/lcb-spec-plan/SKILL.md", "sha256": "a" * 64}]},
    {"reads": [{"path": "/skills/lcb-spec-plan/SKILL.md", "ok": None, "sha256": "a" * 64}]},
])
def test_malformed_receipts_cannot_qualify_a_negative(example, change):
    pi, plan, rows = example
    next(r for r in rows if r["id"] == "d17").update(change)
    with pytest.raises(ValueError):
        pi.score(plan, rows)


def test_cli_checks_measurements_and_revision_before_scoring(example, tmp_path, monkeypatch, capsys):
    import json

    pi, plan, rows = example
    raw = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
    path = tmp_path / "observations.jsonl"
    path.write_bytes(raw)
    manifest = {"profile": plan, "observations_sha256": pi.digest(raw)}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    argv = ["replay", str(tmp_path), "--revision", plan["rev"]]
    monkeypatch.setattr(sys, "argv", argv)
    assert pi.main() == 0
    assert [json.loads(line)["corpus"] for line in capsys.readouterr().out.splitlines()] == ["tasks", "yaml"]
    argv[-1] = "b" * 40
    assert pi.main() == 2
    argv[-1] = plan["rev"]
    path.write_bytes(raw + b"\n")
    assert pi.main() == 2
    path.write_bytes(b"")
    assert pi.main() == 2

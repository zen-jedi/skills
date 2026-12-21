"""One expectation change must fail the right step, without reclassifying signing or runner failures."""

import copy
import json
import subprocess
import sys

import claim_sensitivity as control
import pytest
from p9_helpers import MATH, commit, new_repo, owner_context, packed_installation

__all__ = ["owner_context", "packed_installation"]


def test_one_signed_expectation_changes_only_its_verdict(p9_owner, tmp_path):
    repo = new_repo(tmp_path / "app")
    (repo / "app.py").write_text(MATH)
    sha = commit(repo)
    spec = control.contract()
    baseline = control.observe(p9_owner, repo, sha, control.sign(p9_owner, spec))
    assert baseline["outcome"] == "matched"

    step = spec["claims"][1]["positive"][0]
    step["value"] = 12
    p9_owner.write(spec)
    assert p9_owner.cli(repo, "check", rc=3)["code"] == "approval_invalid"
    with pytest.raises(ValueError, match="snapshot"):
        control.observe(p9_owner, repo, sha, p9_owner.path.read_bytes())

    trial = control.observe(p9_owner, repo, sha, control.sign(p9_owner, spec))
    assert trial["commit"] == sha and trial["spec_id"] != baseline["spec_id"]
    assert trial["mismatches"] == [["product", "positive", 1]]
    expected = copy.deepcopy(baseline["checks"])
    expected[1]["passed"] = expected[1]["positive"][0]["passed"] = False
    assert trial["checks"] == expected
    assert trial["checks"][1]["positive"][0]["observed"]["value"] == -12

    step["value"] = -12
    step["argv"][1] = "-03"
    same = control.observe(p9_owner, repo, sha, control.sign(p9_owner, spec))
    assert same["spec_id"] != baseline["spec_id"]
    assert same["checks"] == baseline["checks"] and same["outcome"] == "matched"


def test_missing_or_changed_observations_cannot_count_as_detections():
    spec = control.contract()
    raw = json.dumps(spec).encode()
    rows = []
    for claim in spec["claims"]:
        row = {"id": claim["id"], "passed": True}
        for case in ("positive", "counterexample"):
            row[case] = [
                {"passed": True, "observed": {k: v for k, v in step.items() if k != "argv"}} for step in claim[case]
            ]
        rows.append(row)
    green = {"commit": "tip", "checks": rows, "status": "green"}
    assert control.check_evidence(raw, "tip", 0, green) == []
    bad = copy.deepcopy(green)
    bad["checks"][0]["positive"][0]["observed"]["value"] = True  # JSON true differs from 1.
    for broken in (
        bad,
        {},
        dict(green, commit="old"),
        dict(green, checks=[]),
        dict(green, checks=rows[::-1]),
        dict(green, checks=[rows[0], rows[0]]),
        dict(green, status="red"),
    ):
        with pytest.raises(ValueError):
            control.check_evidence(raw, "tip", 0, broken)
    with pytest.raises(ValueError):
        control.check_evidence(raw, "tip", 3, {"code": "approval_invalid"})


@pytest.mark.parametrize("reason,outcome", [("timeout", "timeout"), ("observer_pin_mismatch", "infrastructure_error")])
def test_incomplete_replay_is_never_a_behavior_mismatch(tmp_path, monkeypatch, reason, outcome):
    from types import SimpleNamespace

    raw = json.dumps(control.contract()).encode()
    owner = SimpleNamespace(path=tmp_path / "input.json", bin=tmp_path / "controller")
    owner.path.write_bytes(raw)
    data = json.dumps({"status": "infrastructure_error", "reason": reason, "checks": []})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([sys.executable], 5, data))
    result = control.observe(owner, tmp_path, "tip", raw)
    assert result["outcome"] == outcome and "mismatches" not in result


def test_only_complete_paired_arms_contribute_to_the_cpu_comparison():
    observed = {
        "two_answers": {"constant": [2], "sign": [1]},
        "zero_control": {"constant": [2, 3], "sign": [1], "zero": [3]},
        "negative_control": {"constant": [2, 3, 4], "sign": [1, 4], "zero": [3], "negative_multiplier": [4]},
    }
    arms = {
        arm: {
            name: {
                "spec_id": arm,
                "commit": name,
                "child_cpu_seconds": 0.5,
                "outcome": "mismatch" if name in steps else "matched",
                "mismatches": [["product", "positive", i] for i in steps.get(name, [])],
            }
            for name in control.VARIANTS
        }
        for arm, steps in observed.items()
    }
    result = control.summarize(arms)
    assert result["two_answers"]["surviving_faults"] == ["negative_multiplier", "zero"]
    assert result["zero_control"]["new_detections_per_replay_cpu_second"] == pytest.approx(1 / 3)
    assert result["negative_control"]["new_detections"] == ["negative_multiplier"]
    for change in (
        {"commit": "different"},
        {"spec_id": "wrong"},
        {"outcome": "timeout"},
        {"mismatches": []},
        {"child_cpu_seconds": -0.1},
        {"child_cpu_seconds": True},
    ):
        broken = copy.deepcopy(arms)
        broken["zero_control"]["zero"].update(change)
        with pytest.raises(ValueError):
            control.summarize(broken)
    del arms["negative_control"]["original"]
    with pytest.raises(ValueError):
        control.summarize(arms)

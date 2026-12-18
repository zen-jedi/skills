"""The score is an observation. Qualification also binds the model and the declared expectations."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/scenarios"))
import run_eval as runner  # noqa: E402

NAME = "lcb-deep-review"
SKILL = ROOT / "skills" / NAME / "SKILL.md"
CASES = [
    {"id": "review", "expected_skill": NAME, "prompt": "Review this change."},
    {"id": "typo", "expected_skill": None, "prompt": "Correct one spelling mistake."},
]


def response(model="primary", *, read=False, other=None):
    events = [{"event": "init", "init": {"model": model}}]
    if read:
        events.append({"event": "step_update", "step_update": {
            "step_index": 1, "step_type": "tool", "state": "DONE", "tool_name": "read_file",
            "tool_info": {"parameters": {"Path": str(SKILL)}, "output": SKILL.read_text()},
        }})
    result = {"status": "SUCCESS"}
    if other is not None:
        result["model"] = other
    events.append({"event": "result", "result": result})
    return 0, "\n".join(map(json.dumps, events)), "", False


@pytest.fixture
def discovery(tmp_path, monkeypatch):
    cfg = {
        "anchor_repo": str(tmp_path), "anchor_sha": "a" * 40,
        "models": {
            "strong": {"primary": "primary", "fallback_on_quota": "backup"},
            "fast": {"primary": "quick"},
        },
        "discovery_prompts": CASES, "tasks": {},
    }
    config = tmp_path / "tasks.json"
    config.write_text(json.dumps(cfg))
    out = tmp_path / "result.json"
    monkeypatch.setattr(runner, "prepare_clean_workspace", lambda **kw: {
        "tmp_home": tmp_path, "tmp_work": tmp_path, "extra_env": {},
    })
    monkeypatch.setattr(runner, "cleanup_workspace", lambda *_: None)

    def invoke(*streams, extra=()):
        replies = iter(streams)
        monkeypatch.setattr(runner, "run_cmd", lambda *a, **kw: next(replies))
        rc = runner.main(["--discovery", "--tasks-file", str(config), "--out", str(out),
                          "--jobs", "1", "--models", "strong", *extra])
        return rc, json.loads(out.read_text())

    return invoke


@pytest.mark.parametrize("model", [None, "", " ", "unrequested"])
def test_wrong_or_missing_model_does_not_qualify_a_perfect_score(discovery, model):
    code, report = discovery(response(model, read=True), response())
    assert code != 0
    assert report["valid"] and not report["qualified"]
    assert report["exact_single_skill_match"] == 1
    assert report["records"][0]["model_verified"] is False
    assert "model_unverified" in report["qualification_issues"]


def test_model_conflict_cannot_be_hidden_by_a_matching_init(discovery):
    code, report = discovery(response(read=True, other="unknown"), response())
    assert code != 0 and report["valid"] and not report["qualified"]
    assert sorted(report["records"][0]["observed_models"]) == ["primary", "unknown"]


def test_actual_model_must_consider_planner_evidence(tmp_path):
    folder = tmp_path / ".gemini/antigravity-cli/brain/c/.system_generated/logs"
    folder.mkdir(parents=True)
    (folder / "transcript_full.jsonl").write_text(json.dumps({"type": "PLANNER_RESPONSE", "model": "other"}))
    events = '{"event":"init","conversation_id":"c","init":{"model":"primary"}}'
    parsed = runner.parse_agy_run_artifacts(events, "", tmp_path)
    assert parsed["actual_model"] is None
    assert sorted(parsed["observed_models"]) == ["other", "primary"]


@pytest.mark.parametrize(("hit", "false_trigger"), [(False, False), (True, True)])
def test_bad_behavior_is_measured_but_not_qualified(discovery, hit, false_trigger):
    code, report = discovery(response(read=hit), response(read=false_trigger))
    assert code != 0 and report["valid"] and not report["qualified"]
    assert report["positive_recall"] == float(hit)
    assert report["negative_false_trigger_rate"] == float(false_trigger)
    assert "expectation_mismatch" in report["qualification_issues"]


def test_fallback_is_attributed_but_never_qualifies_the_requested_model(discovery):
    code, report = discovery((1, "", "429 quota exceeded", False), response("backup", read=True), response("backup"))
    assert code != 0 and report["valid"] and not report["qualified"]
    assert report["qualification_issues"] == ["fallback_used"]
    assert all(row["model_verified"] for row in report["records"])
    assert report["actual_models"] == ["backup"] and report["fallback_used_count"] == 2


def test_matching_model_and_expectations_qualify(discovery):
    code, report = discovery(response(read=True, other="primary"), response())
    assert code == 0 and report["valid"] and report["qualified"]
    assert report["qualification_issues"] == []
    assert all(row["model_verified"] for row in report["records"])


@pytest.mark.parametrize("options", [
    ["--models", "strong,fast"], ["--models", "fast,fast"], ["--arm", "full,cli"], ["--arm", "all"],
    ["--reps", "3"], ["--reps", "0"], ["--models", ""], ["--arm", ""],
    ["--jobs", "0"], ["--timeout", "-1"], ["--resume"], ["--tier2-hooks"], ["--tasks", "t1"],
    ["--summary-only"], ["--canary"], ["--models", "strong", "--models", "fast"],
    ["--arm", "cli", "--arm", "full"], ["--reps", "3", "--reps", "1"],
])
def test_discovery_refuses_unrepresentable_requests_before_work(tmp_path, monkeypatch, options):
    out = tmp_path / "report.json"
    out.write_text("existing report")
    monkeypatch.setattr(runner, "run_discovery_eval", lambda **kw: pytest.fail("dispatched a partial request"))
    with pytest.raises(SystemExit) as err:
        runner.main(["--discovery", "--out", str(out), *options])
    assert err.value.code == 2
    assert out.read_text() == "existing report"


@pytest.mark.parametrize(("options", "model", "arm"), [
    ([], "strong", "full"),
    (["--models", "fast", "--arm", "cli", "--reps", "1"], "fast", "cli"),
])
def test_discovery_dispatches_one_explicit_cell(monkeypatch, tmp_path, options, model, arm):
    calls = []

    def capture(**kwargs):
        calls.append((kwargs["model_class"], kwargs["arm"]))
        return {"valid": True, "qualified": True}

    monkeypatch.setattr(runner, "run_discovery_eval", capture)
    assert runner.main(["--discovery", "--out", str(tmp_path / "report.json"), *options]) == 0
    assert calls == [(model, arm)]


def observations():
    return [
        {"task_id": "t1", "arm": "full", "model_class": "strong", "actual_model": "primary",
         "requested_model": "primary", "model_verified": True, "fallback_used": False, "passed": True, "rep": i}
        for i in (1, 2, 3)
    ]


def table(rows):
    return [[c.strip() for c in line.split("|")[1:-1]] for line in runner.summarize_jsonl(rows).splitlines()[2:]]


@pytest.mark.parametrize("change", [
    {"actual_model": "other"}, {"requested_model": "other"}, {"fallback_used": True},
    {"model_verified": False}, {"tier2_hooks": True}, {"provenance": {"repo_sha": "changed"}},
])
def test_no_cross_cohort_pass_cubed(change):
    rows = observations()
    rows[2].update(change)
    groups = table(rows)
    assert len(groups) == 2
    assert sorted(g[3] for g in groups) == ["1", "2"]
    assert all(g[5] == "N/A" for g in groups)
    assert len({g[2] for g in groups}) == 2


def test_real_fallback_is_not_a_third_primary_trial():
    original = (ROOT / "tests/scenarios/results/red_baseline.jsonl").read_text()
    rows = [json.loads(line) for line in original.splitlines()]
    sample = [r for r in rows if (r["task_id"], r["arm"], r["model_class"]) == ("t3", "cli", "strong")]
    assert len(sample) == 3
    groups = table(sample)
    assert len(groups) == 2 and all(g[5] == "N/A" for g in groups)
    assert any("gemini-4-neon-high" in g[2] and "fallback" in g[2] for g in groups)
    assert any("claude-sonnet-5-5-medium" in g[2] and g[3] == "2" for g in groups)


def test_no_pass_cubed_for_missing_identity_or_repeated_rep():
    rows = observations()
    assert table(rows)[0][5] == "100%"
    rows[2]["rep"] = 2
    assert table(rows)[0][5] == "N/A"
    assert table([dict(r, actual_model=None, model_verified=False) for r in observations()])[0][5] == "N/A"


def test_verified_fallback_can_estimate_only_its_own_rate():
    rows = [dict(r, actual_model="backup", fallback_used=True) for r in observations()]
    group, = table(rows)
    assert group[5] == "100%" and "backup" in group[2] and "fallback" in group[2]

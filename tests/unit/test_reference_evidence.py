"""A routing hit and a verified full reference read are independent observations."""

import json
import shutil

import pytest
from test_eval_qualification import discovery as discovery
from test_eval_qualification import replay, response, runner
from test_pi_discovery import example as example

from conftest import REPO_ROOT

REL = "skills/lcb-deep-review/references/evidence.md"
CARD = REPO_ROOT / REL


def event(idx, path=CARD, text=None, state="DONE", tool="read_file"):
    params = {"Path": str(path)} if tool != "run_command" else {"CommandLine": f"cat {path}"}
    return json.dumps({"event": "step_update", "step_update": {
        "step_index": idx, "step_type": "tool", "state": state, "tool_name": tool,
        "tool_info": {"parameters": params, "output": CARD.read_text() if text is None else text},
    }})


def test_only_complete_successful_bound_outputs_count(tmp_path):
    plugin = tmp_path / "plugin"
    installed = plugin / REL
    installed.parent.mkdir(parents=True)
    shutil.copyfile(CARD, installed)
    index = runner.reference_manifest(REPO_ROOT)
    paths = runner.reference_paths(REPO_ROOT, {"plugin_dir": plugin}, index)
    events = [
        event(1, state="RUNNING"), event(1), event(2, installed, tool="view_file"),
        event(3, state="ERROR"), event(4, text=""), event(5, text=CARD.read_text()[:20]),
        event(6, tmp_path / REL), event(7, tool="run_command"), event(8, tool="write_file"),
        event(9, text="missing", tool="run_command"), event(10, state="RUNNING"),
    ]
    parsed = runner.parse_agy_run_artifacts("\n".join(events), "", tmp_path, reference_paths=paths)
    assert parsed["skill_reads"] == parsed["confirmed_reads"] == []
    assert parsed["reference_reads"] == [{"path": REL, **index[REL]}] * 3
    installed.write_bytes(b"stale")
    assert str(installed) not in runner.reference_paths(REPO_ROOT, {"plugin_dir": plugin}, index)


def test_discovery_replays_usage_and_rejects_forged_bytes(discovery, tmp_path):
    rc, stream, err, timed_out = response(read=True)
    code, report = discovery((rc, stream + "\n" + event(2), err, timed_out), response())
    assert code == 0 and replay(report, tmp_path)
    assert report["reference_usage"] == {"reads": 1, "unique_files": 1, "bytes": len(CARD.read_bytes())}
    row = report["records"][0]
    for attempt in [row, *row["attempts"]]:
        attempt["reference_reads"][0]["sha256"] = "f" * 64
    report["records_sha256"] = runner.evidence_digest(report["records"])
    with pytest.raises(ValueError):
        replay(report, tmp_path)


def test_pi_reference_only_does_not_trigger_and_repeats_cost_bytes(example):
    pi, plan, rows = example
    row = next(r for r in rows if r["id"] == "d17")
    read = {"path": "/" + REL, "ok": True, "sha256": pi.digest(CARD.read_bytes())}
    row["reads"] = [read, {**read, "ok": False}, read]
    result = pi.score(plan, rows)["tasks"]
    assert result["qualified"] and result["negative_false_trigger_rate"] == 0
    assert result["reference_usage"] == {"reads": 2, "unique_files": 1, "bytes": 2 * len(CARD.read_bytes())}
    session = next(r for r in result["records"] if r["id"] == "d17")
    assert session["triggered_skills"] == [] and session["total_tokens"] == row["tokens"]
    assert [r["path"] for r in session["reference_reads"]] == [REL, REL]


@pytest.mark.parametrize("defect", ["hash", "outside", "unknown", "profile", "alias"])
def test_pi_rejects_mismatched_reference_evidence(example, defect):
    pi, plan, rows = example
    receipt = {"path": "/" + REL, "ok": True, "sha256": pi.digest(CARD.read_bytes())}
    rows[0]["reads"].append(receipt)
    if defect == "hash":
        receipt["sha256"] = pi.digest(CARD.read_bytes()[:10])
    elif defect == "outside":
        receipt["path"] = "/tmp/" + REL
    elif defect == "unknown":
        receipt["path"] += ".old"
    elif defect == "alias":
        receipt["path"] = "/skills/../" + REL
    else:
        del plan["references"][REL]
    with pytest.raises(ValueError):
        pi.score(plan, rows)


def test_quota_retry_keeps_both_read_costs_without_double_counting(discovery, tmp_path):
    _, stream, _, _ = response("backup", read=True)
    _, report = discovery((1, event(1), "429 quota exceeded", False),
                          (0, stream + "\n" + event(2), "", False), response("backup"))
    assert replay(report, tmp_path) is False
    assert report["reference_usage"] == {"reads": 2, "unique_files": 1, "bytes": 2 * len(CARD.read_bytes())}
    assert report["qualification_issues"] == ["fallback_used"]

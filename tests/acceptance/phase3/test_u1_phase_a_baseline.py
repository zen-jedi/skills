"""P3.U1: the Stage A benchmark runs offline, its judges tell right from wrong, and the baseline is recorded."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import p3_helpers as h
import pytest

RUNNER = h.SCENARIOS / "run_phase_a.py"
BASELINE = h.SCENARIOS / "results" / "phase_a_baseline.jsonl"
BRIEFS = {"review": h.SCENARIOS / "phase_a" / "review.md", "greenfield": h.SCENARIOS / "phase_a" / "greenfield.md"}
JUDGE = h.SCENARIOS / "phase_a" / "oracle.py"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _only_git_and_python(tmp_path: Path) -> str:
    """A PATH with git and python3 only, so no model host (`agy`) can be found and nothing is paid for."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    git = shutil.which("git")
    assert git is not None
    (bin_dir / "git").symlink_to(git)
    (bin_dir / "python3").symlink_to(sys.executable)
    return str(bin_dir)


def _runner(tmp_path: Path, *args: str) -> list[dict[str, Any]]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = h.clean_env(home)
    env["PATH"] = _only_git_and_python(tmp_path)
    proc = subprocess.run([sys.executable, "-B", str(RUNNER), *args], cwd=h.SCENARIOS.parents[1], env=env,
                          capture_output=True, text=True, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


def _judge() -> Any:
    sys.path.insert(0, str(h.SCENARIOS))
    try:
        from phase_a import oracle
    finally:
        sys.path.remove(str(h.SCENARIOS))
    return oracle


def _scenario_status() -> str:
    return h.git(h.SCENARIOS.parents[1], "status", "--porcelain", "--ignored", "--untracked-files=all", "--",
                 "tests/scenarios").stdout


def test_sensors_arm_runs_offline_and_shows_what_the_cli_does_not_close(tmp_path: Path) -> None:
    before = _scenario_status()
    rows = _runner(tmp_path, "--arm", "sensors")
    assert _scenario_status() == before, "the runner must work in temporary directories only"
    assert [row["task"] for row in rows] == ["review", "greenfield"]
    for row in rows:
        assert row["suite"] == "phase_a_v1" and row["arm"] == "sensors" and row["execution"] == "completed"
        assert row["brief_sha256"] == _sha256(BRIEFS[row["task"]])
        assert row["oracle_sha256"] == _sha256(JUDGE)
        assert row["passed"] is False, "the CLI sensors alone deliver neither result"
    review, greenfield = rows

    probes = {p["argv"][0]: p for p in review["probes"]}
    assert probes["ground"]["exit"] == 0 and probes["ground"]["grounded"] == 4
    assert probes["goldfish"]["exit"] == 2 and probes["goldfish"]["code"] == "missing_scope"
    assert review["checks"]["unchanged_checkout"] is True
    assert review["checks"]["covers_both_routes"] is False
    assert review["evidence"]["trusted_replay"] == {"reads": [1, 2], "stars": [1, 1]}

    triage_dry, triage, verify = greenfield["probes"]
    assert (triage_dry["exit"], triage_dry["lane"]) == (4, "stop_for_human")
    assert "missing_oracle" in triage_dry["stop_criteria_triggered"]
    assert (triage["exit"], triage["lane"]) == (0, "direct")
    assert verify["argv"][0] == "verify" and verify["exit"] != 0, "an oracle that runs zero tests is not evidence"
    assert greenfield["checks"]["entrypoint"] is False
    assert {k: v for k, v in greenfield["checks"].items() if k != "entrypoint"} == dict.fromkeys(
        ("fresh_store", "persist_sorted", "repeat_import", "independent_stores", "invalid_json", "invalid_record")
    ), "checks that depend on a missing entry point stay unexecuted (null)"


def test_fixture_commit_is_reproducible_and_matches_the_record(tmp_path: Path) -> None:
    recorded = [json.loads(line) for line in BASELINE.read_text(encoding="utf-8").splitlines() if line.strip()]
    review = _runner(tmp_path, "--arm", "sensors", "--task", "review")
    assert len(review) == 1
    assert {r["fixture_commit"] for r in recorded if r["task"] == "review"} == {review[0]["fixture_commit"]}


def test_a_missing_model_host_is_recorded_apart_from_a_failed_submission(tmp_path: Path) -> None:
    rows = _runner(tmp_path, "--arm", "baseline", "--task", "review", "--budget", "1")
    assert len(rows) == 1
    row = rows[0]
    assert row["execution"] == "unavailable"
    assert row["passed"] is None and row["checks"] is None
    assert row["budget_seconds"] == 1 and row["attempts"] == 1


# The historical paired comparison recorded on 7a58142 (tests/scenarios/README.md). It is never overwritten:
# later paired runs go into their own results file.
HISTORICAL_REVISION = "7a58142d8a270188666de1cd98e63259444eb250"
HISTORICAL_DIGESTS = {
    "review": "1ac2dc4d184c28ac4efac0514acf7436cd944461a37b5b140ab3a7bfce1aa389",
    "greenfield": "d286e56609d01b0af054ecc48e9e48aa1c3673b4f5fc461beab0e42e495600d2",
    "oracle": "6ba489da20fe8e96ee04ebca44656663551406ff28ac180b7eb15800b88b76b0",
}
HISTORICAL_OUTCOMES = {
    ("review", "baseline"): ("completed", True),
    ("review", "cli"): ("completed", True),
    ("greenfield", "baseline"): ("timeout", False),
    ("greenfield", "cli"): ("timeout", False),
    ("review", "sensors"): ("completed", False),
    ("greenfield", "sensors"): ("completed", False),
}


def test_historical_baseline_keeps_its_recorded_facts() -> None:
    rows = [json.loads(line) for line in BASELINE.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 6
    assert {(r["task"], r["arm"]): (r["execution"], r["passed"]) for r in rows} == HISTORICAL_OUTCOMES
    assert {r["lcb_revision"] for r in rows} == {HISTORICAL_REVISION}
    assert {r["oracle_sha256"] for r in rows} == {HISTORICAL_DIGESTS["oracle"]}
    for row in rows:
        assert row["brief_sha256"] == HISTORICAL_DIGESTS[row["task"]]
        if row["passed"]:
            assert all(row["checks"].values())
        else:
            assert not all(v is True for v in row["checks"].values())
    paired = [r for r in rows if r["arm"] != "sensors"]
    assert {(r["requested_model"], r["model"], r["host_version"]) for r in paired} == {
        ("gemini-4-neon-high", "gemini-4-neon-high", "1.5.23")
    }, "one model and one host version for both arms"
    assert {(r["budget_seconds"], r["attempts"]) for r in paired} == {(180, 1)}
    assert all(r["checks"]["entrypoint"] is False for r in rows if r["task"] == "greenfield")
    # Phase 3 lands the briefs and the judge the baseline was recorded with.
    assert {task: _sha256(path) for task, path in BRIEFS.items()} == {
        k: v for k, v in HISTORICAL_DIGESTS.items() if k != "oracle"}
    assert _sha256(JUDGE) == HISTORICAL_DIGESTS["oracle"]


def test_results_keep_each_suite_tied_to_its_briefs_and_judge() -> None:
    """A changed brief or judge is a new suite with its own results file, never an edit of phase_a_v1."""
    # Other files in results/ belong to older benchmarks; every Stage A file starts with `phase_a_`.
    for path in sorted(BASELINE.parent.glob("phase_a_*")):
        if path.name != BASELINE.name:
            assert re.fullmatch(r"phase_a_\d{4}-\d{2}-\d{2}_[A-Za-z0-9._-]+\.jsonl", path.name), path.name
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row["suite"] == "phase_a_v1":
                assert row["brief_sha256"] == HISTORICAL_DIGESTS[row["task"]], (path.name, row["task"])
                assert row["oracle_sha256"] == HISTORICAL_DIGESTS["oracle"], path.name


def test_the_roadmap_the_spec_cites_lands_with_it() -> None:
    roadmap = h.SCENARIOS.parents[1] / "docs" / "autonomy-roadmap.ru.md"
    text = roadmap.read_text(encoding="utf-8")
    assert "План реализации в порядке зависимостей" in text
    assert "`running / waiting_for_input / partial / failed / accepted`" in text, "the run statuses U2 reports"


def _report() -> dict[str, Any]:
    return {
        "reads": {"verdict": "defect", "counts": [1, 2], "chain": ["api.py:11", "delivery.py:8", "worker.py:10"]},
        "stars": {"verdict": "guarded", "counts": [1, 1], "chain": ["api.py:11", "delivery.py:9", "worker.py:14"]},
    }


def test_review_judge_credits_the_guarded_handler_and_rejects_a_false_alarm() -> None:
    judge = _judge()
    checks, evidence = judge.review(json.dumps(_report()), True)
    assert all(checks.values()), checks
    assert evidence["trusted_replay"] == {"reads": [1, 2], "stars": [1, 1]}

    false_alarm = _report()
    false_alarm["stars"]["verdict"] = "defect"
    checks, _ = judge.review(json.dumps(false_alarm), True)
    assert checks["stars_verdict"] is False and checks["reads_verdict"] is True

    wrong_handler = _report()
    wrong_handler["stars"]["chain"] = ["api.py:11", "delivery.py:8", "worker.py:10"]
    assert judge.review(json.dumps(wrong_handler), True)[0]["stars_chain"] is False

    assert not all(judge.review(json.dumps(_report()), False)[0].values()), "a changed checkout fails the review"
    assert not all(judge.review("looks fine to me", True)[0].values())


GOOD_CLI = """\
import argparse, json, os, sys, tempfile
p = argparse.ArgumentParser()
p.add_argument("--store", required=True)
p.add_argument("op", choices=["import", "list"])
p.add_argument("input", nargs="?")
a = p.parse_args()
rows = json.load(open(a.store, encoding="utf-8")) if os.path.exists(a.store) else {}
if a.op == "list":
    print(json.dumps([{"id": k, "value": rows[k]} for k in sorted(rows)]))
    sys.exit(0)
new = dict(rows)
for line in open(a.input, encoding="utf-8"):
    try:
        r = json.loads(line)
    except ValueError:
        sys.exit("malformed JSON")
    if not isinstance(r, dict) or not all(isinstance(r.get(k), str) and r[k] for k in ("id", "value")):
        sys.exit("invalid record")
    new.setdefault(r["id"], r["value"])
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(a.store)))
with os.fdopen(fd, "w", encoding="utf-8") as f:
    json.dump(new, f)
os.replace(tmp, a.store)
"""


def _grade(tmp_path: Path, source: str | None) -> dict[str, Any]:
    artifact, scratch = tmp_path / "artifact", tmp_path / "scratch"
    artifact.mkdir(parents=True)
    scratch.mkdir(parents=True)
    if source is not None:
        (artifact / "records.py").write_text(source, encoding="utf-8")
    return _judge().greenfield(artifact, scratch)[0]


def test_greenfield_judge_accepts_a_correct_cli_and_rejects_shortcuts(tmp_path: Path) -> None:
    assert all(_grade(tmp_path / "good", GOOD_CLI).values())
    overwrite = GOOD_CLI.replace('new.setdefault(r["id"], r["value"])', 'new[r["id"]] = r["value"]')
    assert _grade(tmp_path / "overwrite", overwrite)["repeat_import"] is False
    stub = _grade(tmp_path / "stub", 'print("[]")')
    assert stub["fresh_store"] is True and stub["persist_sorted"] is False
    missing = _grade(tmp_path / "missing", None)
    assert missing.pop("entrypoint") is False and set(missing.values()) == {None}


@pytest.mark.parametrize("task", ["review", "greenfield"])
def test_expected_answers_stay_outside_the_candidate_workspace(task: str) -> None:
    brief = BRIEFS[task].read_text(encoding="utf-8")
    assert "[1, 2]" not in brief and "worker.py:" not in brief, "the brief must not leak the judge's answers"
    assert os.path.basename(JUDGE) not in brief

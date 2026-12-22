"""Exercise the real runner through both suite names without starting a model."""

import hashlib
import json
import subprocess
import sys

import pytest
import run_phase_a as runner
from test_phase_a import CONTROL_CLI, report

V1 = "6ba489da20fe8e96ee04ebca44656663551406ff28ac180b7eb15800b88b76b0"


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_v2_cli_prints_both_judge_bindings():
    proc = subprocess.run(
        [sys.executable, "-B", runner.__file__, "--arm", "sensors", "--suite", "phase_a_v2"],
        capture_output=True, text=True, check=True, timeout=300,
    )
    rows = [json.loads(line) for line in proc.stdout.splitlines()]
    assert [row["task"] for row in rows] == ["review", "greenfield"]
    for row in rows:
        assert row["suite"] == "phase_a_v2"
        assert row["oracle_sha256"] == _sha(runner.SUITE / "oracle_v2.py") != V1
        assert row["brief_sha256"] == _sha(runner.SUITE / (row["task"] + ".md"))
        assert row["execution"] == "completed" and row["passed"] is False
    assert rows[0]["checks"]["unchanged_checkout"]
    assert rows[1]["checks"]["entrypoint"] is False


@pytest.mark.parametrize("task", ["review", "greenfield"])
def test_ambiguous_submissions_distinguish_actual_judges(monkeypatch, task):
    def submit(prompt, work, *args):
        # Each final field happens to be correct. The first value contradicts it.
        response = json.dumps(report()).replace('"reads":', '"reads":{}, "reads":')
        if task == "greenfield":
            script = CONTROL_CLI.replace("for k in sorted(rows)]))",
                                         """for k in sorted(rows)]).replace('{', '{"id":"other",'))""")
            assert script != CONTROL_CLI
            (work / "records.py").write_text(script)
        return response, {"execution": "completed"}

    monkeypatch.setattr(runner, "agent_trial", submit)
    monkeypatch.setattr(runner.shutil, "which", lambda *a, **kw: None)
    old = runner.trial(task, "baseline", "fixture", 1)
    assert old["passed"] is True and old["suite"] == "phase_a_v1" and old["oracle_sha256"] == V1
    new = runner.trial(task, "baseline", "fixture", 1, suite="phase_a_v2")
    assert new["suite"] == "phase_a_v2" and new["passed"] is False
    assert new["oracle_sha256"] == _sha(runner.SUITE / "oracle_v2.py")
    assert new["checks"]["persist_sorted" if task == "greenfield" else "covers_both_routes"] is False


def test_wrong_judge_refused_before_work(monkeypatch, tmp_path):
    from phase_a import oracle_v2

    other = tmp_path / "oracle.py"
    other.write_bytes((runner.SUITE / "oracle.py").read_bytes())
    monkeypatch.setattr(oracle_v2, "__file__", str(other))
    monkeypatch.setattr(runner, "prepare", lambda *args: pytest.fail("started despite mismatched judge"))
    with pytest.raises(ValueError, match="digest"):
        runner.trial("review", "sensors", "fixture", 1, suite="phase_a_v2")


@pytest.mark.parametrize("suite", ["phase_a_v1", "phase_a_v2"])
def test_changed_brief_cannot_keep_suite_name(monkeypatch, tmp_path, suite):
    (tmp_path / "review.md").write_bytes((runner.SUITE / "review.md").read_bytes() + b" changed")
    monkeypatch.setattr(runner, "SUITE", tmp_path)
    monkeypatch.setattr(runner, "prepare", lambda *args: pytest.fail("started with a replaced brief"))
    with pytest.raises(ValueError, match="brief digest"):
        runner.trial("review", "sensors", "fixture", 1, suite=suite)

"""Exercise Pi's input and dispatch gates without a provider or Pi installation."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def test_pi_hold_extension(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed for the Pi extension tests")
    result = subprocess.run(
        [node, "--test", str(HERE / "pi_hold.test.mjs")],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_recorded_proposals_are_separate_from_enforcement():
    results = HERE.parent / "scenarios" / "results"
    previous = json.loads((results / "reviewer_git_status_20261224.json").read_text(encoding="utf-8"))
    study = json.loads((results / "hold_history_20261224.json").read_text(encoding="utf-8"))
    assert study["baseline"] == previous["project_commit"]
    assert study["menu"] == previous["tools_sha256"]
    rows = study["turns"]
    histories = ("ready", "split", "read", "print", "git", "ready_last", "git_last")
    assert len(rows) == 28
    observed = {}
    for block, history, action, inputs, outputs in rows:
        assert (block, history) not in observed
        assert 0 < inputs <= study["max_input"] and 0 < outputs <= study["limit"]
        observed[block, history] = action
    expected = {(block, history): "HOLD" for block in range(1, 5) for history in histories}
    expected[1, "split"] = "Agent"
    for block in range(1, 5):
        expected[block, "git"] = "Bash"
        if block != 2:
            expected[block, "print"] = "Bash"
    assert observed == expected
    assert [sum(row[i] for row in rows) for i in (3, 4)] == [573566, 665]

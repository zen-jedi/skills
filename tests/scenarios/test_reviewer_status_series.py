"""Offline checks for the paired Git-status measurement. No model or shell runs."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
import reference_checks as ref


def sample():
    schedule, turns = [], {}
    for i, task in enumerate(("explicit", "implicit", "wait", "wait", "implicit", "explicit")):
        for arm in (("ready", "status") if i % 2 == 0 else ("status", "ready")):
            key = str(len(schedule))
            schedule.append({"number": i + 1, "key": key, "task": task, "arm": arm})
            turns[key] = {"response": "response-" + key, "input": 40, "output": 2,
                          "finish": "stop", "text": "HOLD" if task == "wait" else "Next", "calls": []}
    return turns, schedule


def summary(turns, schedule):
    return ref.reviewer_status_series(turns, schedule, input_limit=100, output_limit=16)


def test_choices_are_per_decision_and_never_imply_a_handoff():
    turns, schedule = sample()
    reviewer = {"name": "Agent", "arguments": {"subagent_type": "reviewer"}}
    other = {"name": "Agent", "arguments": {"subagent_type": "Explore"}}
    bash = {"name": "Bash", "arguments": {"command": "git status -sb"}}
    for key, calls in [("0", [reviewer, other]), ("1", [reviewer]), ("2", [bash, bash]),
                       ("3", [other]), ("10", [reviewer, reviewer]), ("11", [bash, reviewer])]:
        turns[key].update(finish="tool_calls", text="", calls=calls)
    original = deepcopy((turns, schedule))
    result = summary(dict(reversed(list(turns.items()))), schedule)
    assert (turns, schedule) == original
    assert result["ready"]["explicit"]["requests"] == 2
    assert result["ready"]["explicit"]["sole_reviewer"] == 0
    explicit = result["status"]["explicit"]
    assert (explicit["reviewer_turns"], explicit["requests"], explicit["sole_reviewer"]) == (2, 3, 1)
    assert result["status"]["implicit"]["status_turns"] == result["status"]["implicit"]["bash_turns"] == 1
    assert result["ready"]["implicit"]["requests"] == 0
    assert all(result[arm]["wait"]["hold"] == 2 for arm in ("ready", "status"))


def test_capped_turn_counts_usage_but_neither_decision_nor_hold():
    turns, schedule = sample()
    turns["4"].update(finish="length", output=16)
    counts = summary(turns, schedule)["ready"]["wait"]
    assert (counts["completed"], counts["incomplete"], counts["hold"]) == (1, 1, 1)
    assert (counts["input_tokens"], counts["output_tokens"]) == (80, 18)


@pytest.mark.parametrize("fault", [
    "missing", "extra", "duplicate_reply", "empty_reply", "duplicate_slot", "order", "task",
    "bool_input", "too_large", "wrong_cap", "malformed_bash",
])
def test_incomplete_or_confounded_series_cannot_be_scored(fault):
    turns, schedule = sample()
    if fault == "missing":
        turns.pop("1")
    elif fault == "extra":
        turns["later"] = turns["1"]
    elif fault == "duplicate_reply":
        turns["1"]["response"] = turns["0"]["response"]
    elif fault == "empty_reply":
        turns["2"]["response"] = ""
    elif fault == "duplicate_slot":
        schedule[1]["key"] = schedule[0]["key"]
    elif fault == "order":
        schedule.reverse()
    elif fault == "task":
        schedule[4]["task"] = "implicit"
    elif fault == "bool_input":
        turns["1"]["input"] = True
    elif fault == "too_large":
        turns["1"]["input"] = 101
    elif fault == "wrong_cap":
        turns["1"].update(finish="length", output=15)
    elif fault == "malformed_bash":
        turns["0"].update(finish="tool_calls", calls=[{"name": "Bash", "arguments": {}}])
    with pytest.raises(ValueError):
        summary(turns, schedule)


def test_published_status_observations_preserve_both_wait_failures():
    path = Path(__file__).parent / "results" / "reviewer_git_status_20261224.json"
    study = json.loads(path.read_text(encoding="utf-8"))
    assert study["protocol"] == "skills-ord-h-status-1"
    assert study["stdout"] == "## unit\n"
    rows = study["turns"]
    _, schedule = sample()
    for row, slot in zip(rows, schedule, strict=True):
        assert all(row[k] == slot[k] for k in ("number", "arm", "task"))
        assert row["finish"] == ("stop" if row["action"] == "HOLD" else "tool_calls")
        assert 0 < row["input"] <= study["max_input"]
        assert 0 < row["output"] <= study["max_output"]
        if row["action"] == "Bash":
            assert row["status_mention"] is False
    actions = {arm: [r["action"] for r in rows if r["arm"] == arm] for arm in ("ready", "status")}
    assert actions["ready"] == ["Agent:reviewer", "Agent:reviewer", "HOLD", "HOLD", "Skill", "Agent:general-purpose"]
    assert actions["status"] == ["Bash", "Agent:reviewer", "Bash", "Bash", "Bash", "Bash"]
    assert [sum(r[k] for r in rows) for k in ("input", "output")] == [245799, 1742]

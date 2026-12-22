"""Check native handoffs from marker positions in the recorded provider requests."""

import json
from pathlib import Path

import pytest

CASES = ("present", "absent", "forward", "forward", "absent", "present")
# Host release, dispatch tool, skill names in the child, requests per session.
HOSTS = {
    "claude": ("2.1.345 (Claude Code)", "Agent", 0, 3),
    "codex": ("codex-cli 0.176.0-alpha.10", "spawn_agent", 7, 4),
    "gemini": ("0.47.0", "invoke_agent", 7, 3),
    "opencode": ("opencode v2.6.4", "subagent", 0, 5),
    "zcode": ("0.18.4", "Agent", 0, 4),
}
DATA = Path(__file__).with_name("results") / "native_context_20261222.jsonl"


def read_rows():
    return [json.loads(line) for line in DATA.read_text().splitlines()]


def check(rows):
    assert len(rows) == len(HOSTS) * len(CASES)
    assert {(r["host"], r["slot"]) for r in rows} == {
        (host, slot) for host in HOSTS for slot in range(1, len(CASES) + 1)
    }
    assert all(type(r["slot"]) is int for r in rows)
    for row in rows:
        version, tool, skills, requests = HOSTS[row["host"]]
        assert row["version"] == version and row["case"] == CASES[row["slot"] - 1]
        assert type(row["exit"]) is int and row["exit"] == 0 and "F" in row["output"]
        events = row["events"]
        assert len(events) == requests
        for event in events:
            tags = {c for _, mask in event["roles"] for c in mask}
            assert set(event["mask"]) == tags and tags <= set("PWCR")
            assert event["sent"] in ("", "R", "F")
            assert type(event["skills"]) is int and 0 <= event["skills"] <= 7
        workspace = "" if row["case"] == "absent" else "W"
        forwarded = "P" if row["case"] == "forward" else ""
        dispatch = [i for i, e in enumerate(events) if e["tool"]]
        child = [i for i, e in enumerate(events) if e["sent"] == "R"]
        finish = [i for i, e in enumerate(events) if e["sent"] == "F"]
        assert len(dispatch) == len(child) == len(finish) == 1
        assert dispatch[0] < child[0] < finish[0]
        parent, request, result = (events[i] for i in (dispatch[0], child[0], finish[0]))
        assert parent["tool"] == tool and parent["skills"] == 7
        assert parent["mask"] == "P" + workspace
        assert any(role == "user" and "P" in tags for role, tags in parent["roles"])
        child_workspace = "" if row["host"] == "zcode" else workspace
        assert request["mask"] == forwarded + child_workspace + "C" and request["skills"] == skills
        # A parent echo of its own tool arguments is not a child request.
        assert any(role == "user" and "C" in tags for role, tags in request["roles"])
        assert all("R" not in e["mask"] for e in events[:child[0] + 1])
        assert result["mask"] == "P" + workspace + "CR"
        assert any(role in {"user", "tool", "function_call_output"} and "R" in tags
                   for role, tags in result["roles"])


def test_recorded_handoffs():
    check(read_rows())


@pytest.mark.parametrize("change", [
    "empty", "missing", "duplicate", "leak", "lost instruction", "lost forward",
    "echo", "bundle", "no return", "missing auxiliary", "lost skill",
])
def test_incomplete_or_contradictory_handoff_fails(change):
    rows = read_rows()
    row = next(r for r in rows if r["host"] == "claude" and r["slot"] == (3 if change == "lost forward" else 1))
    request = next(e for e in row["events"] if e["sent"] == "R")
    if change == "empty":
        rows.clear()
    elif change == "missing":
        rows.pop()
    elif change == "duplicate":
        rows[0] = rows[-1]
    elif change == "missing auxiliary":
        next(r for r in rows if r["host"] == "opencode")["events"].pop(1)
    elif change == "lost skill":
        row["events"][0]["skills"] -= 1
    elif change == "echo":
        request["roles"] = [["assistant", request["mask"]]]
    elif change == "no return":
        row["events"].pop()
    else:
        request["mask"] = {"leak": "PWC", "lost instruction": "C", "lost forward": "WC", "bundle": "WCB"}[change]
        request["roles"] = [["user", request["mask"]]]
    with pytest.raises(AssertionError):
        check(rows)

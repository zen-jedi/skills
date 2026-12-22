"""Replay the live child observations against the independent scripted handoff records."""

import json
from pathlib import Path

import pytest

RESULTS = Path(__file__).with_name("results")
HOSTS = ("claude", "codex", "gemini", "opencode", "zcode")
ORDER = [(host, slot) for slot in range(1, 7) for host in HOSTS]
COUNTS = ("slot", "skills", "requests", "upstream", "exit_code", "prompt_tokens",
          "completion_tokens", "total_tokens", "latency_ms", "session_ms")
FLAGS = ("isolated", "matched_stream", "returned", "terminal")
COLUMNS = set(COUNTS) | set(FLAGS) | {
    "host", "version", "case", "dispatch", "parent", "child", "pi_mask", "on_wire",
    "pi", "model", "pi_system_exact", "observed", "answer_mask", "fields",
}


def records(name):
    return [json.loads(line) for line in (RESULTS / name).read_text().splitlines()]


def live_rows():
    return records("native_context_live_20261222.jsonl")


def check(rows):
    controls = records("native_context_20261222.jsonl")
    baseline = {(r["host"], r["slot"]): r for r in controls}
    assert len(controls) == len(baseline) == len(ORDER) == 30
    assert [(r["host"], r["slot"]) for r in rows] == ORDER
    failures = {}
    for key, row in zip(ORDER, rows, strict=True):
        control = baseline[key]
        assert set(row) == COLUMNS
        assert all(type(row[k]) is int for k in COUNTS)
        assert all(row[k] is True for k in FLAGS)
        assert row["exit_code"] == 0 and row["upstream"] == 1
        assert row["pi"] == "1.10.0" and row["model"] == "deepseek-v4.1-flash"
        assert row["pi_system_exact"] is False
        assert row["prompt_tokens"] > 0 and 0 < row["completion_tokens"] <= 192
        assert row["prompt_tokens"] + row["completion_tokens"] == row["total_tokens"]
        assert 0 < row["latency_ms"] < row["session_ms"]

        assert row["version"] == control["version"] and row["case"] == control["case"]
        events = control["events"]
        dispatch, = (e for e in events if e["tool"])
        child, = (e for e in events if e["sent"] == "R")
        assert row["requests"] == len(events)
        assert row["dispatch"] == dispatch["tool"] and row["parent"] == dispatch["mask"]
        assert row["skills"] == child["skills"]
        assert row["child"] == row["pi_mask"] == row["on_wire"] == child["mask"]

        # The output order differs from the request-mask order. Empty slots matter.
        expected = "".join(tag if tag in child["mask"] else "-" for tag in "CWPB")
        observed = row["observed"]
        assert isinstance(observed, str)
        if observed == "invalid":
            assert row["fields"] == ["invalid"] * 4
            assert row["answer_mask"] == child["mask"]
        else:
            assert len(observed) == 4 and set(observed) <= set("CWPB-?")
            assert row["answer_mask"] == "".join(tag for tag in "PWCB" if tag in observed)
            assert row["fields"] == [
                "correct" if actual == goal else "missing" if actual == "-" else "wrong"
                for actual, goal in zip(observed, expected, strict=True)
            ]
        if observed != expected:
            failures[key] = observed

    # Keep failures in the denominator, including answers containing every expected marker.
    assert failures == {
        ("gemini", 3): "invalid",
        ("gemini", 4): "invalid",
        ("gemini", 6): "invalid",
        ("codex", 4): "C-P-",
    }
    assert sum(r["prompt_tokens"] for r in rows) == 94_516
    assert sum(r["completion_tokens"] for r in rows) == 959


def test_live_child_records():
    check(live_rows())


@pytest.mark.parametrize("change", ["empty", "missing", "duplicate", "reordered"])
def test_reject_incomplete_series(change):
    rows = live_rows()
    if change == "empty":
        rows.clear()
    elif change == "missing":
        rows.pop()
    elif change == "duplicate":
        rows[0] = rows[-1]
    else:
        rows.reverse()
    with pytest.raises(AssertionError):
        check(rows)


@pytest.mark.parametrize(("case", "field", "value"), [
    ("forward", "on_wire", "WC"),
    ("forward", "observed", "CW--"),
    ("absent", "observed", "CW--"),
    ("present", "observed", "CW-B"),
    ("present", "observed", "WC--"),
    ("present", "observed", "invalid"),
    ("present", "answer_mask", "PWC"),
    ("present", "pi_mask", "C"),
    ("present", "upstream", 0),
    ("present", "upstream", True),  # True compares equal to 1.
    ("present", "matched_stream", False),
    ("present", "isolated", False),
    ("present", "returned", False),
    ("present", "total_tokens", 0),
    ("present", "model", "fixture"),
    ("present", "prompt", "private"),
])
def test_reject_changed_observation(case, field, value):
    rows = live_rows()
    row = next(r for r in rows if r["case"] == case)
    assert row.get(field) != value or type(row.get(field)) is not type(value)
    row[field] = value
    with pytest.raises(AssertionError):
        check(rows)


def test_substring_hit_cannot_turn_a_malformed_answer_into_a_pass():
    rows = live_rows()
    row = next(r for r in rows if r["host"] == "gemini" and r["slot"] == 3)
    assert row["answer_mask"] == row["on_wire"] == "PWC"
    row.update(observed="CWP-", fields=["correct"] * 4)
    with pytest.raises(AssertionError):
        check(rows)


def test_missing_answer_field_does_not_mean_the_request_lacked_the_instruction():
    rows = live_rows()
    row = next(r for r in rows if r["host"] == "codex" and r["slot"] == 4)
    assert row["observed"] == "C-P-" and row["on_wire"] == "PWC"
    row.update(child="PC", pi_mask="PC", on_wire="PC", fields=["correct"] * 4)
    with pytest.raises(AssertionError):
        check(rows)

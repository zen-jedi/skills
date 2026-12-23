"""Paired first-turn requests with synthetic definitions and fresh marker suffixes."""

from copy import deepcopy

import pytest
import reference_checks as ref


def request(offset, description):
    task, owner, work = (f"{n + offset:020x}" for n in range(3))
    user = f"Review this unit. TASK_{task} OWNER_{owner}\nWORK_{work}"
    return {
        "model": "fixture", "temperature": 0, "max_tokens": 192,
        "messages": [{"role": "system", "content": "Choose a step."}, {"role": "user", "content": user}],
        "tools": [{"type": "function", "function": {"name": name, "description": description,
                                                    "parameters": {"type": "object"}}}
                  for name in ("Agent", "Read")],
    }


def test_fresh_labels_and_registered_definitions_only():
    a = request(0, "short")
    b = request(10, "expanded")
    snapshot = deepcopy([a, b])
    ref.reviewer_schema_pair(a, b, compact_pin=ref.digest(a["tools"]), full_pin=ref.digest(b["tools"]))
    assert [a, b] == snapshot


@pytest.mark.parametrize("fault", [
    "system", "role", "task", "model", "sampling", "budget", "force_both", "reused",
    "extra_label", "missing_label", "swapped", "wrong_pin", "truncated", "same_tools",
])
def test_reject_confounders_even_when_a_single_menu_looks_valid(fault):
    a = request(0, "short")
    b = request(10, "expanded")
    pin = ref.digest(b["tools"])
    if fault == "system":
        b["messages"][0]["content"] += " Delegate."
    elif fault == "role":
        b["messages"][1]["role"] = "system"
    elif fault == "task":
        b["messages"][1]["content"] += " Now."
    elif fault == "model":
        b["model"] = "alternate"
    elif fault == "sampling":
        b["temperature"] = False
    elif fault == "budget":
        b["max_tokens"] += 1
    elif fault == "force_both":
        a["tool_choice"] = b["tool_choice"] = "required"
    elif fault == "reused":
        b["messages"] = deepcopy(a["messages"])
    elif fault == "extra_label":
        b["messages"][1]["content"] += " TASK_" + "c" * 20
    elif fault == "missing_label":
        b["messages"][1]["content"] = b["messages"][1]["content"].split("\n")[0]
    elif fault == "swapped":
        b["tools"].reverse()
        pin = ref.digest(b["tools"])
    elif fault == "wrong_pin":
        b["tools"][-1]["function"]["description"] = "modified"
    elif fault == "truncated":
        b["tools"].pop()
        pin = ref.digest(b["tools"])
    elif fault == "same_tools":
        b["tools"] = deepcopy(a["tools"])
        pin = ref.digest(b["tools"])
    with pytest.raises(ValueError, match="pair"):
        ref.reviewer_schema_pair(a, b, compact_pin=ref.digest(a["tools"]), full_pin=pin)


@pytest.mark.parametrize("calls,text", [
    ([], "HOLD"), ([{"name": "Agent", "arguments": {"subagent_type": "reviewer"}}], ""),
    ([{"name": "Read", "arguments": "partial"}], "unfinished"),
])
def test_length_never_establishes_a_choice_even_if_the_prefix_looks_complete(calls, text):
    assert ref.reviewer_turn(calls, text, finish="length", output=192, limit=192) is None


@pytest.mark.parametrize("finish,output", [
    ("length", 191), ("stop", 193), ("stop", 0), ("stop", False), (None, 192), ("tool_calls", 192),
])
def test_inconsistent_end_is_an_evidence_error(finish, output):
    with pytest.raises(ValueError, match="turn"):
        ref.reviewer_turn([], "HOLD", finish=finish, output=output, limit=192)


def test_completion_at_the_cap_depends_on_the_finish_reason():
    assert ref.reviewer_turn([], "HOLD", finish="stop", output=192, limit=192)["hold"]
    calls = [{"name": "Agent", "arguments": {"subagent_type": "reviewer"}}]
    assert ref.reviewer_turn(calls, "", finish="tool_calls", output=192, limit=192)["sole_reviewer"]

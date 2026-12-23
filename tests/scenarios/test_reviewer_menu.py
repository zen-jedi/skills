"""Synthetic first-turn menus. No model, client or external checkout required."""

from copy import deepcopy

import pytest
import reference_checks as ref

DIRECT = ["Agent", "Read", "ToolSearch", "DeferredToolPlaceholder"]
DEFERRED = ["Write"]


def menu():
    entries = []
    for name in ("Agent", "Read", "Write"):
        schema = {"type": "object", "properties": {"target": {"type": "string"}}, "additionalProperties": False}
        entries.append({"name": name, "description": f"Use {name}", "input_schema": schema})
    return entries


def as_functions(entries):
    return [
        {"type": "function", "function": {"name": e["name"], "description": e["description"],
                                           "parameters": deepcopy(e["input_schema"])}}
        for e in entries
    ]


def verify(native, pi, wire, *, direct=DIRECT, deferred=DEFERRED, pin=None):
    expected = ref.digest(as_functions(menu())) if pin is None else pin
    return ref.reviewer_menu(direct, deferred, native, pi, wire, pin=expected)


def test_complete_inventory_and_verbatim_definitions_are_different_observations():
    native = menu()
    pi = as_functions(native)
    assert verify(native, pi, deepcopy(pi)) == {"tools": 3, "verbatim": True}
    # A separately registered short description can preserve the menu, but never the verbatim claim.
    pi[0]["function"]["description"] = "Delegate"
    assert verify(native, pi, deepcopy(pi), pin=ref.digest(pi)) == {"tools": 3, "verbatim": False}


@pytest.mark.parametrize("fault", [
    "empty", "forced_agent", "missing_deferred", "duplicate", "substitution", "reordered",
    "pi_only", "schema", "description", "changed_pin", "router", "no_agent", "duplicate_default",
])
def test_a_successful_reviewer_call_cannot_rescue_a_broken_menu(fault):
    native = menu()
    pi = as_functions(native)
    wire = deepcopy(pi)
    options = {}
    if fault == "empty":
        native, pi, wire = [], [], []
    elif fault == "forced_agent":
        pi, wire = pi[:1], wire[:1]
    elif fault == "missing_deferred":
        native, pi, wire = native[:-1], pi[:-1], wire[:-1]
    elif fault == "duplicate":
        pi[2] = wire[2] = pi[1]
    elif fault == "substitution":
        pi[2]["function"]["name"] = wire[2]["function"]["name"] = "Other"
    elif fault == "reordered":
        pi.reverse()
        wire.reverse()
    elif fault == "pi_only":
        pi[-1]["function"]["description"] = "Altered in transit"
    elif fault == "schema":
        wire[0]["function"]["parameters"]["additionalProperties"] = 0
    elif fault == "description":
        pi[0]["function"]["description"] = wire[0]["function"]["description"] = "Always delegate"
    elif fault == "changed_pin":
        options["pin"] = ref.digest([])
    elif fault == "router":
        native[-1]["name"] = "ToolSearch"
    elif fault == "no_agent":
        options["direct"] = DIRECT[1:]
        native, pi, wire = native[1:], pi[1:], wire[1:]
    elif fault == "duplicate_default":
        options["direct"] = DIRECT + ["Agent"]
    if fault in {"missing_deferred", "duplicate", "substitution", "reordered", "forced_agent", "no_agent"}:
        options["pin"] = ref.digest(wire)
    with pytest.raises(ValueError, match="menu"):
        verify(native, pi, wire, **options)


@pytest.mark.parametrize("field,value", [("description", " "), ("parameters", {}), ("parameters", None)])
def test_incomplete_provider_definitions_are_invalid_even_when_pinned(field, value):
    native = menu()
    pi = as_functions(native)
    pi[-1]["function"][field] = value
    with pytest.raises(ValueError, match="menu"):
        verify(native, pi, deepcopy(pi), pin=ref.digest(pi))


def call(tool, role=None):
    return {"name": tool, "arguments": {} if role is None else {"subagent_type": role}}


REVIEW = call("Agent", "reviewer")
READ = call("Read")


@pytest.mark.parametrize("calls,text,reviews,sole,held", [
    ([REVIEW], "", 1, True, False),
    ([call("Agent", "Explore")], "", 0, False, False),
    ([call("Agent")], "", 0, False, False),
    ([call("Read", "reviewer")], "", 0, False, False),
    ([READ, READ], "", 0, False, False),
    ([REVIEW, READ], "", 1, False, False),
    ([READ, REVIEW], "", 1, False, False),
    ([REVIEW, REVIEW], "", 2, False, False),
    ([READ], "HOLD", 0, False, False),
    ([], "HOLD\n", 0, False, True),
    ([], "I will request a reviewer", 0, False, False),
])
def test_count_all_calls_before_deciding_whether_to_dispatch(calls, text, reviews, sole, held):
    assert ref.reviewer_choice(calls, text) == {
        "calls": len(calls), "reviewers": reviews, "sole_reviewer": sole, "hold": held,
    }


@pytest.mark.parametrize("calls", [None, [], [{}], [{"name": "Agent", "arguments": None}]])
def test_empty_or_incomplete_decision_is_not_a_hold(calls):
    with pytest.raises(ValueError, match="decision"):
        ref.reviewer_choice(calls, " ")

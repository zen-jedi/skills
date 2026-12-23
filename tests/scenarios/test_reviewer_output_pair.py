"""The output allowance changes, while both requests must use the same pinned definitions."""

from copy import deepcopy

import pytest
import reference_checks as ref


def request(limit, start):
    labels = " ".join(f"{key}_{n:020x}" for n, key in enumerate(("TASK", "OWNER", "WORK"), start))
    return {
        "messages": [{"role": "system", "content": "Choose a step."},
                     {"role": "user", "content": f"Review this unit. {labels}"}],
        "model": "fixture", "temperature": 0, "max_tokens": limit,
        "tools": [{"type": "function", "function": {"name": name, "description": f"Use {name}",
                                                    "parameters": {"type": "object"}}}
                  for name in ("Agent", "Read")],
    }


def check(a, b, pin):
    ref.reviewer_output_pair(a, b, pin=pin, before=192, after=768)


def test_only_output_allowance_and_fresh_labels_change():
    a, b = request(192, 1), request(768, 4)
    original = deepcopy([a, b])
    check(a, b, ref.digest(a["tools"]))
    assert [a, b] == original


@pytest.mark.parametrize("fault", [
    "prior", "unchanged", "higher", "float", "missing", "role", "task", "reuse", "model", "sampling",
    "menu", "description", "schema", "both_modified", "forced",
])
def test_reject_unmatched_output_pair(fault):
    a, b = request(192, 1), request(768, 4)
    pin = ref.digest(a["tools"])
    if fault == "prior":
        a["max_tokens"] = 193
    elif fault == "unchanged":
        b["max_tokens"] = 192
    elif fault == "higher":
        b["max_tokens"] = 769
    elif fault == "float":
        b["max_tokens"] = 768.0
    elif fault == "missing":
        del b["max_tokens"]
    elif fault == "role":
        b["messages"][0]["content"] += " Prefer Agent."
    elif fault == "task":
        b["messages"][1]["content"] += " Now."
    elif fault == "reuse":
        b["messages"] = deepcopy(a["messages"])
    elif fault == "model":
        b["model"] = "other"
    elif fault == "sampling":
        b["temperature"] = False
    elif fault == "menu":
        b["tools"].reverse()
    elif fault == "description":
        b["tools"][0]["function"]["description"] = "Delegate"
    elif fault == "schema":
        b["tools"][0]["function"]["parameters"]["required"] = ["role"]
    elif fault == "both_modified":
        a["tools"].pop()
        b["tools"].pop()
    elif fault == "forced":
        a["tool_choice"] = b["tool_choice"] = "required"
    with pytest.raises(ValueError, match="pair"):
        check(a, b, pin)

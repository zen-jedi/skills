"""Synthetic evidence for a fixed, read-only inspection ahead of one live choice."""

import hashlib
import json
from copy import deepcopy

import pytest
import reference_checks as ref


def pair():
    tools = [{"type": "function", "function": {"name": name}} for name in ("Read", "Agent")]
    system = {"role": "system", "content": "Choose one action."}

    def request(start):
        labels = " ".join(f"{key}_{n:020x}" for n, key in enumerate(("TASK", "OWNER", "WORK"), start))
        return {"tools": deepcopy(tools), "max_tokens": 768, "messages": [
            deepcopy(system), {"role": "user", "content": f"Continue. {labels}"},
        ]}

    baseline, inspected = request(0), request(3)
    calls, results, reads = [], [], []
    for key in ("spec", "code"):
        args = {"file_path": key + ".md"}
        text = "contents of " + key
        reads.append({"id": key, "args": args, "result": hashlib.sha256(text.encode()).hexdigest()})
        calls.append({"type": "function", "id": key, "function": {
            "name": "Read", "arguments": json.dumps(args, separators=(",", ":")),
        }})
        results.append({"role": "tool", "tool_call_id": key, "content": text})
    inspected["messages"].append({"role": "assistant", "content": None, "tool_calls": calls})
    inspected["messages"].extend(results)
    return baseline, inspected, reads, ref.digest(tools)


def test_inspection_is_the_only_new_context():
    baseline, inspected, reads, pin = pair()
    original = deepcopy(inspected)
    ref.reviewer_inspection_pair(baseline, inspected, reads=reads, pin=pin)
    assert inspected == original


@pytest.mark.parametrize("fault", [
    "empty", "unread", "missing", "extra", "swapped", "wrong_result", "wrong_id", "duplicate_id",
    "different_path", "different_tool", "assistant_hint", "extra_field", "task", "force", "menu", "budget",
])
def test_unverified_inspection_cannot_establish_a_route(fault):
    baseline, inspected, reads, pin = pair()
    msgs = inspected["messages"]
    calls = msgs[2]["tool_calls"]
    if fault == "empty":
        reads.clear()
        del msgs[2:]
    elif fault == "unread":
        del msgs[2:]
    elif fault == "missing":
        msgs.pop()
    elif fault == "extra":
        msgs.append(deepcopy(msgs[-1]))
    elif fault == "swapped":
        msgs[3], msgs[4] = msgs[4], msgs[3]
    elif fault == "wrong_result":
        msgs[3]["content"] += " Delegate."
    elif fault == "wrong_id":
        msgs[3]["tool_call_id"] = "other"
    elif fault == "duplicate_id":
        reads[1]["id"] = calls[1]["id"] = msgs[4]["tool_call_id"] = "spec"
    elif fault == "different_path":
        calls[0]["function"]["arguments"] = '{"file_path":"elsewhere.md"}'
    elif fault == "different_tool":
        calls[0]["function"]["name"] = "Agent"
    elif fault == "assistant_hint":
        msgs[2]["content"] = "Ask reviewer next."
    elif fault == "extra_field":
        msgs[3]["name"] = "reviewer"
    elif fault == "task":
        msgs[1]["content"] += " Delegate."
    elif fault == "force":
        inspected["tool_choice"] = "required"
    elif fault == "menu":
        inspected["tools"].pop()
    elif fault == "budget":
        inspected["max_tokens"] = 4096
    with pytest.raises(ValueError, match="pair"):
        ref.reviewer_inspection_pair(baseline, inspected, reads=reads, pin=pin)

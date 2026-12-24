"""Compare the decision after inspection with the same decision offered a prepared diff."""

import hashlib
import json
from copy import deepcopy

import pytest
import reference_checks as ref

PATCH = (b"commit " + b"a" * 40 + b"\nAuthor: Example\nDate: Today\n\n    feat(unit): example\n\n"
         b"diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n")


def pair():
    def request(start):
        labels = " ".join(f"{key}_{n:020x}" for n, key in enumerate(("TASK", "OWNER", "WORK"), start))
        return {"tools": [{"function": {"name": "Read"}}], "max_tokens": 768, "messages": [
            {"role": "system", "content": "Choose a step."},
            {"role": "user", "content": f"Continue. {labels}"},
            {"role": "assistant", "content": None, "tool_calls": []},
        ]}

    before, after = request(0), request(3)
    reads = []
    for key, args, text in [
        ("spec", {"file_path": "spec.md"}, "Unit spec"),
        ("patch", {"file_path": ".review/unit.diff", "offset": 5, "limit": 1}, "    feat(unit): example\n"),
    ]:
        reads.append({"id": key, "args": args, "result": hashlib.sha256(text.encode()).hexdigest()})
        for req in ([before, after] if key == "spec" else [after]):
            req["messages"][2]["tool_calls"].append({"id": key, "type": "function", "function": {
                "name": "Read", "arguments": json.dumps(args, sort_keys=True, separators=(",", ":")),
            }})
            req["messages"].append({"role": "tool", "tool_call_id": key, "content": text})
    reads[-1]["source"] = hashlib.sha256(PATCH).hexdigest()
    return before, after, reads, ref.digest(before["tools"])


def test_diff_subject_is_the_only_added_read():
    args = pair()
    original = deepcopy(args)
    before, after, reads, pin = args
    ref.reviewer_ready_diff_pair(before, after, reads=reads, pin=pin, patch=PATCH)
    assert args == original


@pytest.mark.parametrize("fault", [
    "empty", "subject_only", "unseen_body", "wrong_subject", "path", "range",
    "missing", "baseline_diff", "baseline_changed", "prior_changed", "swapped", "duplicate",
    "extra_hint", "task", "budget", "forced", "menu",
])
def test_unmatched_diff_evidence_is_rejected(fault):
    before, after, reads, pin = pair()
    msgs = after["messages"]
    patch = PATCH
    if fault == "empty":
        patch = b""
    elif fault == "subject_only":
        patch = PATCH.split(b"diff --git")[0]
        reads[-1]["source"] = hashlib.sha256(patch).hexdigest()
    elif fault == "unseen_body":
        patch = PATCH.replace(b"+new", b"+bad")
    elif fault == "wrong_subject":
        msgs[-1]["content"] = "Review now."
        reads[-1]["result"] = hashlib.sha256(b"Review now.").hexdigest()
    elif fault in ("path", "range"):
        args = reads[-1]["args"]
        args.update({"file_path": "old.diff"} if fault == "path" else {"offset": 1})
        msgs[2]["tool_calls"][-1]["function"]["arguments"] = json.dumps(args, sort_keys=True, separators=(",", ":"))
    elif fault == "missing":
        msgs.pop()
    elif fault == "baseline_diff":
        before["messages"][2:] = deepcopy(msgs[2:])
    elif fault == "baseline_changed":
        before["messages"][3]["content"] += " altered"
    elif fault == "prior_changed":
        msgs[3]["content"] += " altered"
    elif fault == "swapped":
        msgs[3], msgs[4] = msgs[4], msgs[3]
    elif fault == "duplicate":
        reads[-1]["id"] = msgs[2]["tool_calls"][-1]["id"] = msgs[-1]["tool_call_id"] = "spec"
    elif fault == "extra_hint":
        msgs[2]["content"] = "Now delegate."
    elif fault == "task":
        msgs[1]["content"] += " Review now."
    elif fault == "budget":
        after["max_tokens"] += 1
    elif fault == "forced":
        after["tool_choice"] = "required"
    elif fault == "menu":
        after["tools"].clear()
    with pytest.raises(ValueError, match="pair"):
        ref.reviewer_ready_diff_pair(before, after, reads=reads, pin=pin, patch=patch)


COMMAND = "git status --short --branch --untracked-files=all"
STATUS = b"## unit\n"


def status_pair():
    left, ready, reads, _ = pair()
    left["messages"][2:] = deepcopy(ready["messages"][2:])
    for request in (left, ready):
        request["tools"].extend({"function": {"name": tool}} for tool in ("Bash", "Agent"))
    ready["messages"].extend([
        {"role": "assistant", "content": None, "tool_calls": [
            {"type": "function", "id": "status", "function": {
                "name": "Bash", "arguments": json.dumps({"command": COMMAND}, separators=(",", ":")),
            }},
        ]},
        {"role": "tool", "tool_call_id": "status", "content": STATUS.decode()},
    ])
    return left, ready, {"reads": reads, "patch": PATCH, "pin": ref.digest(left["tools"]),
                        "status": STATUS, "call_id": "status"}


def test_paired_status_is_the_only_change_and_inputs_are_not_modified():
    args = status_pair()
    old = deepcopy(args)
    ref.reviewer_status_pair(args[0], args[1], **args[2])
    assert args == old


@pytest.mark.parametrize("fault", [
    "same_history", "missing", "extra", "reordered", "unknown_result", "wrong_id", "reused_id",
    "wrong_command", "extra_arg", "mixed", "extra_text", "different_patch", "changed_read", "both_reads",
    "empty_status", "invalid_encoding", "extra_field", "wrong_task", "same_labels", "other_menu", "forced", "budget", "sampling",
])
def test_rejects_unmatched_status_pairs(fault):
    baseline, observed, options = status_pair()
    messages = observed["messages"]
    assistant, result = messages[-2:]
    call = assistant["tool_calls"][0]
    if fault == "same_history":
        baseline["messages"].extend(deepcopy(messages[-2:]))
    elif fault == "missing":
        messages.pop()
    elif fault == "extra":
        messages.append(deepcopy(result))
    elif fault == "reordered":
        messages[-2:] = [result, assistant]
    elif fault == "unknown_result":
        result["content"] = "## unit\n M README.md\n"
    elif fault == "wrong_id":
        result["tool_call_id"] = "other"
    elif fault == "reused_id":
        options["call_id"] = call["id"] = result["tool_call_id"] = "patch"
    elif fault == "wrong_command":
        call["function"]["arguments"] = '{"command":"git status"}'
    elif fault == "extra_arg":
        call["function"]["arguments"] = json.dumps({"command": COMMAND, "note": "delegate"})
    elif fault == "mixed":
        assistant["tool_calls"].append(deepcopy(call))
    elif fault == "extra_text":
        assistant["content"] = "Please delegate."
    elif fault == "different_patch":
        options["patch"] = PATCH.replace(b"+new", b"+bad")
    elif fault == "changed_read":
        messages[3]["content"] += " altered"
    elif fault == "both_reads":
        baseline["messages"][3]["content"] = messages[3]["content"] = "same alteration"
    elif fault == "empty_status":
        options["status"] = b""
        result["content"] = ""
    elif fault == "invalid_encoding":
        options["status"] = b"## \xff\n"
    elif fault == "extra_field":
        result["extra"] = "hint"
    elif fault == "wrong_task":
        messages[1]["content"] += " extra"
    elif fault == "same_labels":
        messages[1] = baseline["messages"][1]
    elif fault == "other_menu":
        observed["tools"].pop()
    elif fault == "forced":
        observed["tool_choice"] = "auto"
    elif fault == "budget":
        observed["max_tokens"] += 1
    elif fault == "sampling":
        observed["temperature"] = 1
    with pytest.raises(ValueError, match="pair"):
        ref.reviewer_status_pair(baseline, observed, **options)

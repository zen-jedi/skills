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

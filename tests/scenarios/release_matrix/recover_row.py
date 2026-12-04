"""Recover the recorded ENOSPC cell from host and journal evidence without driving a wave."""

import json
import time

from matrix import PACKAGE, D, assess, cli, metering, remote, require, save


def recover():
    out = D / "work/build-jsonl-809-candidate"
    if (out / "result.json").exists():
        raise FileExistsError("Recovered result already exists")
    repo = out / "project"
    row = json.loads((out / "scheduled.json").read_text())
    workflow = require(cli(PACKAGE, repo, "run", "status"))
    save(out / "workflow.json", workflow)
    row["workflow_verdict"] = workflow["status"]
    row["completed"] = list(workflow["run"]["completed"])
    row["usage"] = metering(repo)
    observed_end = max(m["time"]["completed"] for s in row["usage"] for m in s["steps"])
    row["workflow_seconds"] = round(observed_end / 1000 - (out / "scheduled.json").stat().st_mtime, 3)
    row["workflow_timing_lower_bound"] = True
    row["failure"] = "runner_storage: ENOSPC writing result.tmp; recovered from final session and destination journal"
    for s in row["usage"]:
        history = remote("/" + s["session"] + "/message?limit=100&order=asc")["data"]
        assistant = [m for m in history if m["type"] == "assistant"]
        text = "\n".join(p["text"] for p in assistant[-1].get("content", []) if p["type"] == "text")
        if text:
            (out / "persist.txt").write_text(text)
    check = time.monotonic()
    observed = assess(repo, row["task"], row["seed"], "validate")
    save(out / "independent.json", observed)
    row["checks"] = observed["checks"]
    row["false_accept"] = workflow["status"] == "accepted" and not all(observed["checks"].values())
    row["assessment_seconds"] = round(time.monotonic() - check, 3)
    save(out / "result.json", row)


if __name__ == "__main__":
    recover()

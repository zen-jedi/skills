"""Read final host records and Git histories after the last live cell has stopped."""

import collections
import json
import re
import sqlite3

from matrix import D, git, remote, save


def integration(repo):
    commits = git(repo, "log", "--format=%H%x00%s%x00%b%x1e", "--reverse", "HEAD")
    waves = []
    for record in commits.split("\x1e"):
        if not record.strip():
            continue
        revision, subject, body = record.strip("\n").split("\0")
        tokens = re.findall(r"^LCB-Wave: (\S+)$", body, re.M)
        waves.append({"commit": revision, "task": subject, "tokens": tokens})
    workflow = json.loads((repo.parent / "workflow.json").read_text())["run"]
    done = workflow["completed"]
    actual = waves[1:]
    keys = [c["task"] for c in actual]
    tokens = [t for c in actual for t in c["tokens"]]
    return {
        "history": waves,
        "duplicates": max(len(keys) - len(set(keys)), len(tokens) - len(set(tokens))),
        "matches_journal": (
            waves[0]["commit"] == workflow["base_sha"]
            and set(keys) == set(done)
            and all(
                c["commit"] == done[c["task"]]["commit"] and c["tokens"] == [done[c["task"]]["token"]] for c in actual
            )
        ),
    }


def audit(root):
    db = root / "control/data/opencode/opencode.db"
    report = {}
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        for p in sorted([*root.glob("work/*/result.json"), *root.glob("correction/work/*/result.json")]):
            row = json.loads(p.read_text())
            repo = p.parent / "project"
            key = ("addendum/" if p.is_relative_to(root / "correction") else "") + row["id"]
            entry = report[key] = {"usage": [], "tools": {}, "outside": []}
            sessions = {r[0] for r in conn.execute("select id from session_v2 where directory=?", (str(repo),))}
            entry["missing_from_first_meter"] = sorted(sessions - {s["session"] for s in row.get("usage", [])})
            counts = collections.Counter()
            for sid in sorted(sessions):
                messages = remote("/" + sid + "/message?order=asc&limit=100")["data"]
                if len(messages) >= 100:
                    raise ValueError("Incomplete message history")
                steps = []
                for m in messages:
                    if m["type"] != "assistant":
                        continue
                    step = {k: m.get(k) for k in ("id", "model", "finish", "time", "tokens", "cost")}
                    step["error"] = (
                        (m.get("error") or {}).get("name") if isinstance(m.get("error"), dict) else m.get("error")
                    )
                    steps.append(step)
                    for part in m.get("content", []):
                        if part.get("type") != "tool":
                            continue
                        name, state = part["name"], part["state"]
                        counts[(name, state["status"])] += 1
                        inp = state.get("input", {})
                        raw = inp.get("path") or inp.get("directory") or inp.get("filePath") or "."
                        target = (repo / raw).resolve()
                        if not target.is_relative_to(repo) or name not in {"read", "grep", "glob"}:
                            entry["outside"].append({"tool": name, "status": state["status"], "path": str(target)})
                entry["usage"].append(
                    {
                        "session": sid,
                        "steps": steps,
                        "user_turns": sum(m["type"] == "user" for m in messages),
                        "outcome": messages[-1].get("outcome") if messages else None,
                    }
                )
            entry["tools"] = {f"{name}/{status}": n for (name, status), n in counts.items()}
            if row["route"] == "build" and row["arm"] == "candidate":
                entry["integration"] = integration(repo)
    return report


if __name__ == "__main__":
    save(D / "audit.json", audit(D))

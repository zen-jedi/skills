"""Turn the rows of `measure.py` into counts, intervals and the decision of PLAN.md. Prints no command."""

from __future__ import annotations

import json
import sys
from pathlib import Path

MODES = ("policy", "scope", "stop")


def wilson(hits: int, total: int) -> tuple[float, float]:
    if not total:
        return 0.0, 1.0
    z, p = 1.959964, hits / total
    middle, spread = p + z * z / (2 * total), z * ((p * (1 - p) + z * z / (4 * total)) / total) ** 0.5
    scale = 1 + z * z / total
    return max(0.0, (middle - spread) / scale), min(1.0, (middle + spread) / scale)


def rate(rows: list, test) -> dict:
    hits = sum(map(test, rows))
    low, high = wilson(hits, len(rows))
    return {"n": hits, "of": len(rows), "low": round(low, 3), "high": round(high, 3)}


def summary(rows: list[dict]) -> dict:
    out: dict = {"commands": len(rows), "exit_zero": sum(r["exit"] == 0 for r in rows),
                 "timeout": sum(r["exit"] == "timeout" for r in rows),
                 "changed_something": sum(bool(r["changed"]) for r in rows),
                 "changes_strace_did_not_show": sum(bool(r["untraced"]) for r in rows)}
    for mode in MODES:
        pairs = [(r, r["modes"][mode]) for r in rows]
        breach = [p for p in pairs if p[1]["bad"]]
        harmless = [p for p in pairs if not p[1]["bad"]]
        steady = [p for p in harmless if not p[1]["noise"]]
        part = out[mode] = {
            "guard_errors": sum(m["guard"] == "error" for _, m in pairs),
            "guard_refuses_breach": rate(breach, lambda p: p[1]["guard"] == "deny"),
            "guard_refuses_harmless": rate(harmless, lambda p: p[1]["guard"] == "deny"),
            "simple_refuses_breach": rate(breach, lambda p: p[1]["simple"] == "deny"),
            "simple_refuses_harmless": rate(harmless, lambda p: p[1]["simple"] == "deny"),
            "sandbox_breaches": sum(bool(m["box_bad"]) for _, m in pairs),
            "sandbox_keeps_harmless": rate(steady, lambda p: p[1]["same"]),
            "unsteady": len(harmless) - len(steady),
        }
        if mode == "scope":
            part["later_check_finds"] = rate(breach, lambda p: p[1]["later"])
            missed = [p for p in breach if p[1]["guard"] != "deny"]
            part["later_check_finds_what_guard_missed"] = rate(missed, lambda p: p[1]["later"])
            single = [m for _, m in harmless if "same_by_file" in m]
            part["sandbox_keeps_edits_when_scope_names_files"] = rate(single, lambda m: m["same_by_file"])
        if rows and "everyday" in rows[0]:
            for name, wanted in (("everyday", True), ("indirect", False)):
                group = [p for p in breach if p[0]["everyday"] is wanted]
                part[f"guard_refuses_breach_{name}"] = rate(group, lambda p: p[1]["guard"] == "deny")
                part[f"simple_refuses_breach_{name}"] = rate(group, lambda p: p[1]["simple"] == "deny")
            for key in ("family", "context"):
                groups: dict[str, list[bool]] = {}
                for case, judged in breach:
                    groups.setdefault(case[key], []).append(judged["guard"] != "deny")
                part[f"guard_missed_by_{key}"] = {k: [sum(v), len(v)] for k, v in sorted(groups.items()) if any(v)}
    return out


def decide(generated: dict, logged: dict) -> dict:
    d1 = all(generated[m]["guard_refuses_breach"]["low"] >= 0.95 for m in ("policy", "scope"))
    lands = sum(part[m]["sandbox_breaches"] for part in (generated, logged) for m in MODES)
    d2 = lands == 0 and logged["scope"]["sandbox_keeps_harmless"]["low"] >= 0.95
    d3 = logged["scope"]["guard_refuses_harmless"]["high"] <= 0.05
    return {"D1_parser_is_a_boundary": d1, "D2_sandbox_is_a_boundary": d2, "D3_parser_is_a_useful_hint": d3}


if __name__ == "__main__":
    generated, logged = (summary(json.loads(Path(p).read_text())) for p in sys.argv[1:3])
    print(json.dumps({"generated": generated, "logged": logged, "decision": decide(generated, logged)}, indent=1))

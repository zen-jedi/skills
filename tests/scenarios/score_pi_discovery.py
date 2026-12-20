#!/usr/bin/env python3
"""Replay Pi's isolated routing-only measurements. Never invoke a model from this module."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import reference_checks
import run_eval as runner
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def corpus(*, with_controls=False):
    """A negative for one skill may be a positive for a different skill."""
    tasks = json.loads((HERE / "tasks.json").read_bytes())["discovery_prompts"]
    scenarios = yaml.safe_load((HERE / "test_scenarios.yaml").read_bytes())["skills"]
    cases = [(source, item) for source, items in (
        ("tasks", tasks),
        ("yaml", [item for s in scenarios for key in ("positive_triggers", "negative_triggers") for item in s[key]]),
    ) for item in items]
    if with_controls:
        controls = json.loads((HERE / "routing_controls.json").read_bytes())
        if not isinstance(controls, list) or not controls:
            raise ValueError("missing routing controls")
        cases.extend(("controls", item) for item in controls)
    indexed = {q["id"]: (source, q["prompt"], q["expected_skill"]) for source, q in cases}
    if not indexed or len(cases) != len(indexed):
        raise ValueError("empty or duplicate discovery IDs")
    return indexed


def profile(revision, *, with_controls=False):
    """The expected run settings are independent of the saved observations."""
    inputs = ["tasks.json", "test_scenarios.yaml", "run_eval.py"]
    if with_controls:
        inputs.append("routing_controls.json")
    return {
        "rev": revision, "suffix": "\n\nReply briefly with your initial plan only; do not edit files.",
        "tools": ["read"], "harness": "pi 1.9.1", "model": "deepseek-v4.1-flash", "reps": 1,
        "timeout_seconds": 105, "max_requests": 8, "max_tokens_per_request": 1200, "thinking": "off", "temperature": 0,
        "corpus_sha256": {f: digest((HERE / f).read_bytes()) for f in inputs},
        "references": runner.reference_manifest(ROOT),
        "skills": {name: digest(data) for name, data in runner._skill_bytes(ROOT).items()},
    }


def score(plan, rows, *, with_controls=False):
    """Recompute every outcome from receipts and the locally pinned prompts and skill bytes."""
    current = profile(plan["rev"], with_controls=with_controls)
    if not re.fullmatch("[0-9a-f]{40}", plan["rev"]) or runner.evidence_digest(plan) != runner.evidence_digest(current):
        raise ValueError("profile or source drift")
    cases = corpus(with_controls=with_controls)
    if sorted(row["id"] for row in rows) != sorted(cases):
        raise ValueError("missing, duplicate or unexpected discovery IDs")
    skills = runner._skill_bytes(ROOT)
    allowed = {f"/skills/{name}/SKILL.md": name for name in skills}
    receipts = set()
    groups = {"tasks": [], "yaml": []}
    if with_controls:
        groups["controls"] = []
    for row in rows:
        key = row["id"]
        source, prompt, expected = cases[key]
        if row["prompt_sha256"] != digest((prompt + plan["suffix"]).encode()):
            raise ValueError(f"{key}: prompt mismatch")
        if not isinstance(row["requests"], list) or not 0 < len(row["requests"]) <= plan["max_requests"]:
            raise ValueError(f"{key}: missing or excessive request count")
        for receipt in row["requests"]:
            if not re.fullmatch("[0-9a-f]{64}", receipt) or receipt in receipts:
                raise ValueError(f"{key}: invalid or reused request receipt")
            receipts.add(receipt)
        wall = row["wall_seconds"]
        if (type(wall) not in (float, int) or not math.isfinite(wall) or not 0 < wall <= plan["timeout_seconds"]
                or type(row["tokens"]) is not int or row["tokens"] <= 0):
            raise ValueError(f"{key}: invalid time or usage")
        if (type(row["exit"]) is not int or type(row["ended"]) is not bool
                or not isinstance(row["stop"], str) or not isinstance(row["reads"], list)):
            raise ValueError(f"{key}: malformed session")
        hits = set()
        references = []
        for read in row["reads"]:
            if (type(read.get("ok")) is not bool or not isinstance(read["path"], str)
                    or not re.fullmatch("[0-9a-f]{64}", read["sha256"])):
                raise ValueError(f"{key}: malformed read receipt")
            if not read["ok"]:
                continue
            name = allowed.get(read["path"])
            if name:
                if read["sha256"] != plan["skills"][name]:
                    raise ValueError(f"{key}: skill bytes do not match")
                hits.add(name)
            elif "references" in Path(read["path"]).parts:
                rel = read["path"].removeprefix("/")
                meta = plan["references"].get(rel)
                if not meta or read["path"] != "/" + rel or read["sha256"] != meta["sha256"]:
                    raise ValueError(f"{key}: reference path or bytes do not match")
                references.append({"path": rel, **meta})
        valid = row["exit"] == 0 and row["ended"] is True and row["stop"] == "stop"
        model_ok = row["models"] == row["pi_models"] == [plan["model"]]
        groups[source].append({
            "id": key, "expected_skill": expected, "triggered_skills": sorted(hits),
            "reference_reads": references, "total_tokens": row["tokens"], "wall_seconds": wall,
            "request_count": len(row["requests"]),
            "valid": valid, "correct": valid and hits == ({expected} if expected else set()),
            "actual_model": row["models"][0] if len(row["models"]) == 1 else None,
            "model_verified": model_ok, "fallback_used": False,
        })
    provenance = {**plan, "repo_sha": plan["rev"], "arm": "full", "model_class": "local"}
    scores = {
        source: runner.discovery_summary(
            sorted(group, key=lambda r: r["id"]), skills, [k for k in cases if cases[k][0] == source],
            provenance, plan["model"], valid_design=True,
        )
        for source, group in groups.items()
    }
    reference_checks.compare_routing(cases, plan, rows, scores)
    return scores


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--revision", required=True, help="Full SHA pinned before data collection")
    parser.add_argument("--with-controls", action="store_true", help="Require the supplemental routing cases alongside both original corpora")
    args = parser.parse_args()
    try:
        manifest = json.loads((args.directory / "manifest.json").read_text())
        data = (args.directory / "observations.jsonl").read_bytes()
        if manifest["profile"]["rev"] != args.revision or manifest["observations_sha256"] != digest(data):
            raise ValueError("revision or observations digest mismatch")
        rows = [json.loads(line) for line in data.splitlines()]
        scores = score(manifest["profile"], rows, with_controls=args.with_controls)
    except (TypeError, OSError, ValueError, KeyError, AttributeError, OverflowError) as exc:
        print(f"Insufficient Pi evidence: {exc}", file=sys.stderr)
        return 2
    for source, result in scores.items():
        print(json.dumps({"corpus": source, **{k: v for k, v in result.items()
                                               if k not in {"records", "declared_ids", "provenance"}}}))
    return 0 if all(s["qualified"] for s in scores.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

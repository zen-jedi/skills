#!/usr/bin/env python3
"""Replay evidence against caller-selected inputs. Digests detect drift, not authorship."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import run_eval as runner


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def _check_attempt(attempt: dict[str, Any], model: str) -> None:
    observed = attempt["observed_models"]
    _require(isinstance(observed, list) and all(isinstance(m, str) and m.strip() for m in observed),
             "invalid model evidence")
    _require(sorted(set(observed)) == observed, "ambiguous model evidence")
    actual = observed[0] if len(observed) == 1 else None
    _require(attempt["model"] == model and attempt["actual_model"] == actual, "unexpected model")
    _require(attempt["model_verified"] is (actual == model), "wrong model verification")
    valid = (type(attempt["exit_code"]) is int and attempt["exit_code"] == 0 and attempt["timed_out"] is False
             and attempt["status"] == "SUCCESS" and attempt["quota_hit"] is False and attempt["stream_error"] is False)
    _require(attempt["valid"] is valid, "wrong transport status")


def _check_row(row: dict[str, Any], expected: str | None, models: dict[str, Any], skills: dict[str, bytes]) -> None:
    primary = models["primary"]
    fallback = models.get("fallback_on_quota")
    _require(row["expected_skill"] == expected and row["requested_model"] == primary, "unexpected label or request")
    attempts = row["attempts"]
    _require(isinstance(attempts, list) and len(attempts) in (1, 2), "missing or excessive attempts")
    if len(attempts) == 2:
        _check_attempt(attempts[0], primary)
        _require(attempts[0]["quota_hit"] is True and row["fallback_used"] is True, "unjustified retry")
    _require(type(row["fallback_used"]) is bool, "invalid route")
    model = fallback if row["fallback_used"] else primary
    _require(isinstance(model, str) and bool(model.strip()), "unconfigured model")
    last = attempts[-1]
    _check_attempt(last, model)
    _require(all(runner.evidence_digest(row[k]) == runner.evidence_digest(v) for k, v in last.items()),
             "row disagrees with final attempt")
    eligible = row["eligible_paths"]
    confirmed = last["confirmed_reads"]
    _require(isinstance(confirmed, list) and all(isinstance(path, str) for path in confirmed), "invalid reads")
    _require(set(eligible.values()) == set(skills), "incomplete pre-run path map")
    paths = {Path(raw): skill for raw, skill in eligible.items()}
    for path, skill in paths.items():
        _require(path.is_absolute() and ".." not in path.parts
                 and path.parts[-3:] == ("skills", skill, "SKILL.md"), "invalid read binding")
    _require(row["legacy_plugin"] in (None, "lcb"), "unexpected plugin")
    bindings = runner._discovery_bindings(confirmed, paths, legacy_plugin=row["legacy_plugin"])
    triggers = sorted(set(bindings.values()))
    _require(row["triggered_skills"] == triggers, "unsubstantiated skill selection")
    _require(row["correct"] is (last["valid"] and triggers == ([expected] if expected else [])), "wrong result")


def verify(
    report: dict[str, Any], *, repo: Path, config: dict[str, Any], arm: str, model_class: str, jobs: int, timeout: int,
) -> bool:
    """Raise ValueError on missing/inconsistent evidence, return the recomputed verdict otherwise."""
    try:
        cases = config["discovery_prompts"]
        models = config["models"][model_class]
        skills = runner._skill_bytes(repo)
        provenance = runner._evaluation_provenance(repo, config, skills, timeout, arm, model_class, jobs=jobs)
        _require(bool(provenance["repo_sha"]) and bool(skills), "missing checkout or skills")
        _require(report.get("provenance") == provenance, "historical, missing or mismatched provenance")
        labels = {case["id"]: case["expected_skill"] for case in cases}
        _require(bool(labels) and len(labels) == len(cases) and all(
            isinstance(c["id"], str) and c["id"].strip() and isinstance(c["prompt"], str) and c["prompt"].strip()
            and (c["expected_skill"] is None or c["expected_skill"] in skills) for c in cases
        ), "invalid corpus")
        rows = report["records"]
        _require([r["id"] for r in rows] == sorted(labels), "missing, duplicate or unexpected IDs")
        for row in rows:
            _check_row(row, labels[row["id"]], models, skills)
        rebuilt = runner.discovery_summary(rows, skills, list(labels), provenance, models["primary"], valid_design=True)
        _require(runner.evidence_digest(report) == runner.evidence_digest(rebuilt), "inconsistent report or digest")
        return rebuilt["qualified"]
    except (AttributeError, IndexError, KeyError, TypeError) as exc:
        raise ValueError(f"malformed discovery evidence: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--tasks-file", type=Path, default=runner._DEFAULT_TASKS_PATH)
    parser.add_argument("--lcb-repo", type=Path, default=runner._DEFAULT_LCB_REPO)
    parser.add_argument("--models", default="strong")
    parser.add_argument("--model-override")
    parser.add_argument("--arm", default="full", choices=["full", "cli", "baseline"])
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args(argv)
    try:
        config = runner.load_tasks_config(args.tasks_file)
        overrides = runner.parse_model_overrides(args.model_override, set(config["models"]))
        ok = verify(json.loads(args.report.read_text(encoding="utf-8")), repo=args.lcb_repo.resolve(),
                    config=runner.apply_model_overrides(config, overrides), arm=args.arm,
                    model_class=args.models, jobs=args.jobs, timeout=args.timeout)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Insufficient discovery evidence: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"verified": True, "qualified": ok}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

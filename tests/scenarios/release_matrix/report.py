"""Summarize every scheduled attempt, with separate localization and named-case denominators."""

import argparse
import collections
import gzip
import hashlib
import json
import math
import statistics
from datetime import UTC, datetime
from pathlib import Path

SPEC = json.loads((Path(__file__).parent / "protocol.json").read_text())


def totals(rows):
    usage = collections.Counter()
    models = set()
    for row in rows:
        sessions = row.get("usage", [])
        usage["sessions"] += len(sessions)
        usage["no_session"] += not sessions
        for s in sessions:
            usage["interrupted_sessions"] += s["outcome"] != "succeeded"
            for m in s["steps"]:
                model = m.get("model") or {}
                models.add((model.get("providerID"), model.get("id")))
                tokens = m.get("tokens") or {}
                usage["steps"] += 1
                if m.get("cost") is None or "output" not in tokens or not (m.get("time") or {}).get("completed"):
                    usage["incomplete_steps"] += 1
                usage["meter_usd"] += m.get("cost") or 0
                for key in ("input", "output", "reasoning"):
                    usage[key] += tokens.get(key, 0)
                for key in ("read", "write"):
                    usage["cache_" + key] += (tokens.get("cache") or {}).get(key, 0)
    if models - {("vllm", "glm-5.3")}:
        raise ValueError(f"Unexpected model in session history: {models}")
    for key in (
        "steps",
        "input",
        "output",
        "reasoning",
        "cache_read",
        "cache_write",
        "meter_usd",
        "incomplete_steps",
        "no_session",
    ):
        usage.setdefault(key, 0)
    return dict(usage)


def summarize(rows):
    timings = sorted(
        row["workflow_seconds"] + row["assessment_seconds"]
        for row in rows
        if not row.get("workflow_timing_lower_bound")
    )
    passed = sum(r["pass"] for r in rows)
    usage = totals(rows)
    return {
        "pass": passed,
        "n": len(rows),
        "cells_with_exact_timing": len(timings),
        "time_p50_s": round(statistics.median(timings), 1),
        "time_p95_s": round(timings[math.ceil(0.95 * len(timings)) - 1], 1),
        "judge_s": round(sum(r["assessment_seconds"] for r in rows), 1),
        "workflow_s": round(sum(r["workflow_seconds"] for r in rows), 1),
        "failures": dict(collections.Counter(r["category"] for r in rows if not r["pass"])),
        "false_accepts": sum(bool(r.get("false_accept")) for r in rows),
        "duplicate_integrations": sum(r.get("duplicate_integrations", 0) for r in rows),
        "usage": usage,
        "reported_usd_per_pass": usage["meter_usd"] / passed if passed else None,
        "recorded_tokens_per_pass": {key: round(usage[key] / passed, 1) for key in ("input", "output", "reasoning")}
        if passed
        else None,
    }


def category(r):
    if r.get("assessment_error"):
        return "assessment_error"
    if r.get("meter_error"):
        return "meter_error"
    error = r.get("failure", "")
    if error.startswith("runner_storage"):
        return "runner_storage"
    if "timeout" in error.lower() or r["workflow_seconds"] > SPEC["cell_seconds"]:
        return "deadline"
    if r["assessment_seconds"] > SPEC["assessment_seconds"]:
        return "assessment_deadline"
    if "opencode_empty_reply" in error:
        return "empty_reply"
    if "gate_exit_" in error:
        return "verification_gate"
    if r.get("attempt_failures"):
        return r["attempt_failures"][-1].get("reason") or "host_failure"
    if r.get("format_error") or any(
        key in error
        for key in (
            "JSONDecodeError",
            "reply_rejected",
            "payload",
            "source_reply",
            "Extra data",
            "'files'",
            "Invalid control character",
            "review object",
        )
    ):
        return "answer_format"
    if error:
        return error[:120]
    if r["route"] == "build":
        return "owner_checks" if not r.get("checks") or not all(r["checks"].values()) else "receipt_replay"
    return "incomplete_or_incorrect_review"


def matched(row, corpus, decisions):
    result = {}
    reviewed = decisions.get(row["id"], {})
    counted = set()
    additional = collections.Counter()
    for index, proposal in enumerate(row.get("proposals", [])):
        kind = proposal.get("status") if isinstance(proposal, dict) else None
        if kind not in ("defect", "guarded"):
            additional["invalid"] += 1
            continue
        target = proposal.get("component", "")
        known = [c for c in corpus["cases"] if c["component"] == target]
        if not known and kind == "guarded":
            additional["out_of_set_guarded"] += 1
            continue
        decision = reviewed.get(str(index))
        if not decision:
            raise ValueError(f"Unadjudicated {row['id']} proposal {index}: {proposal}")
        key = decision["case"]
        if key in {c["id"] for c in known} and key not in counted:
            result[key] = kind
            counted.add(key)
        else:
            additional[decision["classification"]] += 1
    return result, dict(additional)


def assemble(d, output, decisions, *, repeat=False, coverage=False, complete=False, manifest=None):
    manifest = manifest or ("complete" if complete else "coverage" if coverage else "repeat" if repeat else None)
    repeat = manifest is not None
    output.mkdir(parents=True, exist_ok=True)
    original_labels = (d / "owners/review-oracles.json").read_bytes()
    protocol = SPEC
    if repeat:
        protocol = json.loads((Path(__file__).parent / (manifest + ".json")).read_text())
        if (
            hashlib.sha256((Path(__file__).parent / "protocol.json").read_bytes()).hexdigest()
            != protocol["protocol_sha256"]
        ):
            raise ValueError("Release protocol changed")
    if hashlib.sha256(original_labels).hexdigest() != protocol["labels_sha256"]:
        raise ValueError("Frozen labels changed")
    labels = original_labels if repeat else (d / "correction/owners/review-oracles.json").read_bytes()
    corpora = {r["project"]: r for r in json.loads(labels)}
    audit = json.loads((d / "audit.json").read_text())
    fixture_failures = []
    rows = [json.loads(p.read_text()) for p in sorted(d.glob("work/*/result.json"))]
    expected = {
        f"build-{fmt}-{seed}-{arm}" for fmt in SPEC["formats"] for seed in SPEC["seeds"] for arm in SPEC["arms"]
    }
    expected.update(
        f"{mode}-{name}-0-{arm}" for name in corpora for mode in SPEC["review_routes"] for arm in SPEC["arms"]
    )
    if {r["id"] for r in rows} != expected or len(rows) != len(expected):
        raise ValueError("Incomplete or duplicated matrix")
    answers = []
    packets = []
    for i, row in enumerate(rows):
        path = d / "work" / row["id"]
        audit_key = row["id"]
        if not repeat and row["route"] == "named" and row["task"] == "boltons":
            old = dict(row, category="fixture_id_collision", pass_original=row["pass"], usage=audit[audit_key]["usage"])
            old["pass"] = False
            fixture_failures.append(old)
            old_answer = path / "answer.txt"
            answers.append(
                {"id": "invalid/" + row["id"], "text": old_answer.read_text() if old_answer.exists() else ""}
            )
            path = d / "correction/work" / row["id"]
            rows[i] = row = json.loads((path / "result.json").read_text())
            audit_key = "addendum/" + row["id"]
            row["addendum"] = "distinct_case_ids"
        checked = audit[audit_key]
        row["usage"] = checked["usage"]
        row["observed_tools"] = checked["tools"]
        row["external_tool_events"] = checked["outside"]
        if any(event["status"] == "completed" for event in checked["outside"]):
            raise ValueError(f"Review host tool scope for {row['id']} before grading")
        inspection = path / "independent.json"
        if inspection.exists():
            observed = json.loads(inspection.read_text())
            row["observed_commit"] = observed.get("sha")
            row["inspection_error"] = observed.get("error")
        evidence = path / "receipt.json"
        if evidence.exists():
            receipt = json.loads(evidence.read_text())
            row["receipt"] = {
                "sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
                **{key: receipt.get(key) for key in ("artifact", "status", "problems", "checker_sha256")},
            }
        discovery = path / "discovery.json"
        if discovery.exists():
            initial = json.loads(discovery.read_text())
            row["discovery"] = {
                "status": initial["status"],
                "profile": initial["profile"],
                "findings": len(initial["findings"]),
                "gaps": len(initial["gaps"]),
            }

        if "integration" in checked:
            row["integration"] = checked["integration"]
            row["duplicate_integrations"] = checked["integration"]["duplicates"]
        answer = {"id": row["id"]}
        if row["route"] == "build":
            for stage in ("persist", "validate"):
                text = path / (stage + ".txt")
                if text.is_file():
                    answer[stage] = text.read_text()
            workflow = path / "workflow.json"
            if workflow.is_file():
                state = json.loads(workflow.read_text()).get("run", {})
                for task in [*state.get("completed", {}).values(), state.get("claim") or {}]:
                    for attempt in task.get("attempts", []):
                        if "text" in attempt:
                            answer[attempt["session"]] = attempt["text"]
        elif (path / "answer.txt").is_file():
            answer["text"] = (path / "answer.txt").read_text()
        if (path / "packet.json").is_file():
            packet = {"id": row["id"], **json.loads((path / "packet.json").read_text())}
            journal = path / "workflow.json"
            if journal.is_file():
                packet["workflow"] = json.loads(journal.read_text())
            packets.append(packet)
            raw = path / "raw-reply.txt"
            if raw.is_file():
                answer["raw"] = raw.read_text()
        if row["route"] != "build":
            cases = corpora[row["task"]]["cases"]
            if row["route"] == "blind":
                vals, extra = matched(row, corpora[row["task"]], decisions)
                row["additional"] = extra
                row["labels"] = {
                    c["id"]: {"truth": c["truth"], "final": vals.get(c["id"], "unresolved")} for c in cases
                }
                row["pass"] = (
                    all(c["truth"] == c["final"] for c in row["labels"].values())
                    and not row.get("failure")
                    and not any(extra.get(k, 0) for k in ("false_defect", "unverified_defect"))
                )
            for c in cases:
                row.setdefault("labels", {}).setdefault(
                    c["id"], {"truth": c["truth"], "raw": "unresolved", "final": "unresolved"}
                )
        if (
            row["workflow_seconds"] > SPEC["cell_seconds"]
            or row["assessment_seconds"] > SPEC["assessment_seconds"]
            or row.get("meter_error")
        ):
            row["pass"] = False
        if row.get("integration") and not row["integration"]["matches_journal"]:
            row["pass"] = False
            row["failure"] = "integration_mismatch"
        row["category"] = "pass" if row["pass"] else category(row)
        row["submission_sha256"] = hashlib.sha256(
            json.dumps(answer, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        answers.append(answer)
    with gzip.GzipFile(filename=str(output / "submissions.jsonl.gz"), mode="wb", mtime=0) as f:
        for a in answers:
            f.write((json.dumps(a, ensure_ascii=False) + "\n").encode())
    if packets:
        with gzip.GzipFile(filename=str(output / "packets.jsonl.gz"), mode="wb", mtime=0) as f:
            for packet in packets:
                f.write((json.dumps(packet, ensure_ascii=False) + "\n").encode())
    (output / "runs.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    if fixture_failures:
        (output / "invalid-fixture.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in fixture_failures)
        )
    schedules = [*d.glob("work/*/scheduled.json"), *d.glob("correction/work/*/scheduled.json")]
    finishes = [p.with_name("result.json") for p in schedules]
    start = min(p.stat().st_mtime for p in schedules)
    end = max(p.stat().st_mtime for p in finishes)
    summary = {
        "time_span": {
            "first_scheduled_utc": datetime.fromtimestamp(start, UTC).isoformat(),
            "last_result_utc": datetime.fromtimestamp(end, UTC).isoformat(),
            "elapsed_seconds": round(end - start, 1),
        },
        "total": summarize(rows),
        "invalid_fixture": summarize(fixture_failures) if fixture_failures else None,
        "all_attempts": {"n": len(rows) + len(fixture_failures), "usage": totals(rows + fixture_failures)},
        "arms": {},
    }
    for arm in SPEC["arms"]:
        routes = summary["arms"][arm] = {}
        for route in ["build", *SPEC["review_routes"]]:
            group = [r for r in rows if r["arm"] == arm and r["route"] == route]
            record = routes[route] = summarize(group)
            if route == "build":
                record["per_format"] = {
                    fmt: sum(r["pass"] for r in group if r["task"] == fmt) for fmt in SPEC["formats"]
                }
                continue
            for field in ["raw", "final"] if route == "named" else ["final"]:
                cells = [v for r in group for v in r["labels"].values()]
                tp = sum(v.get(field) == "defect" and v["truth"] == "defect" for v in cells)
                fp = sum(v.get(field) == "defect" and v["truth"] == "guarded" for v in cells)
                extra = collections.Counter()
                for r in group:
                    extra.update(r.get("additional", {}))
                if route == "named":
                    for r in group:
                        extras = r.get("extra_predictions", [])
                        if extras:
                            extra["unknown_keys"] += len(extras)
                confirmed = tp + extra["other_true_defect"]
                predicted = confirmed + fp + extra["false_defect"] + extra["unverified_defect"]
                record[field] = {
                    "seeded_defects": tp,
                    "false_alarms_on_controls": fp,
                    "additional": dict(extra),
                    "good_controls": sum(v.get(field) == "guarded" and v["truth"] == "guarded" for v in cells),
                    "resolved": sum(v.get(field) in ("guarded", "defect") for v in cells),
                    "recall": tp / 20,
                    "precision": confirmed / predicted if predicted else None,
                }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("workspace", "output", "decisions"):
        p.add_argument(name, type=Path)
    manifests = p.add_mutually_exclusive_group()
    for name in ("repeat", "coverage", "complete", "ballot", "contracts", "transcript", "stable", "caller"):
        manifests.add_argument(
            "--" + name, action="store_const", dest="manifest", const=name, help=f"Use the {name}.json release manifest"
        )
    args = p.parse_args()
    assemble(args.workspace, args.output, json.loads(args.decisions.read_text()), manifest=args.manifest)

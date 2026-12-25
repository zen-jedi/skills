"""Bounded JSON summaries and lossless file output for review, ground and triage."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

from .git_ops import EXIT_CLI_ERROR, EXIT_OK, EXIT_POLICY_FAIL, LcbError, json_emit, json_text, recheck_git_dirs

SUMMARY_BYTES = 50_000
TOP_AREAS = 10
_BLOCK_CHARS = 64 * 1024


def add_compact_option(parser, requires="--ref"):
    parser.add_argument(
        "--compact",
        type=Path,
        metavar="FILE",
        help=f"With {requires}, save full JSON to a new file outside the checkout and print a short JSON summary",
    )


def _snapshot_summary(snapshot, full_json):
    areas = snapshot["areas"]
    reads = snapshot["blob_reads"]
    summary = {
        "format": "review-summary-v1",
        **{key: snapshot[key] for key in ("ok", "sha", "status", "budget", "inspected")},
        "full_json": full_json,
        "counts": {key: len(snapshot.get(key, ())) for key in (
            "packages", "areas", "edges", "remaining", "polyglot_pending", "shard_excluded"
        )},
        "blob_reads": len(reads) if isinstance(reads, list) else reads,
        "area_statuses": Counter(a["status"] for a in areas),
        "area_reasons": Counter(a["reason"] for a in areas if a["reason"]),
        "edge_kinds": Counter(e["kind"] for e in snapshot["edges"]),
        "top_areas": [
            {**{key: a[key] for key in ("path", "priority", "status", "reason")}, "consumers": len(a["consumers"])}
            for a in areas[:TOP_AREAS]
        ],
    }
    if plan := snapshot.get("shards"):
        summary["shards"] = {k: plan[k] for k in ("shard_count", "shard_size", "universe_digest", "coverage")}
        if selected := plan.get("selected"):
            summary["shards"]["selected"] = {k: selected[k] for k in ("shard_id", "index", "count", "coverage")}

    return summary


def _preview(items, limit=5):
    """Keep whole rows and make every omission visible, even for one very long path."""
    rows = items[:limit]
    while rows and len(json.dumps(rows, indent=2, ensure_ascii=True)) > 4096:
        rows.pop()
    return {"items": rows, "omitted": len(items) - len(rows)}


def ground_summary(report, full_json):
    footprint = report["assumption_footprint"]
    drift = report["diff_drift"]
    return {
        "format": "ground-summary-v1",
        "ok": report["ok"],
        "exit_code": EXIT_OK if report["ok"] else EXIT_POLICY_FAIL,
        "full_json": full_json,
        "review_sha": report.get("review_sha"),
        "assumption_footprint": {
            "counts": footprint["counts"],
            "total": footprint["total"],
            "scanned_files": len(footprint["scanned_files"]),
            "not_scanned": len(footprint["not_scanned"]),
            "not_scanned_reasons": Counter(row["reason"] for row in footprint["not_scanned"]),
            "examples": _preview(footprint["occurrences"]),
        },
        "counts": {k: len(report[k]) for k in ("citations", "links", "errors", "tsc_projects", "tsc_diagnostics")},
        "tsc_checked": report["tsc_checked"],
        "tsc_ok": report["tsc_ok"],
        "diff_drift": None if drift is None else {
            "base_sha": drift["base_sha"],
            "head_sha": drift["head_sha"],
            **{k: len(drift[k]) for k in (
                "changed_source_files", "linked_docs", "removed_or_renamed_symbols", "stale_mentions", "missing_files"
            )},
        },
        "error_kinds": Counter(row["kind"] for row in report["errors"]),
        "errors": _preview(report["errors"]),
    }


def triage_summary(report, full_json):
    scope = report["scope"]
    summary = {
        "format": "triage-summary-v1",
        **{k: report[k] for k in (
            "ok", "exit_code", "dry_run", "scope_path", "base_ref", "lane", "door_kind",
            "plan_required", "stop_criteria_triggered", "hotspot_percentile"
        )},
        "full_json": full_json,
        "created_at": scope["created_at"],
        "max_nontest_files": scope["max_nontest_files"],
        "wave_id": scope["wave_id"],
        "counts": {
            **{k: len(report[k]) for k in (
                "targets", "planned_targets", "packages", "temporal_coupling", "cross_package_imports",
                "impacted_nontest_files", "discovered_tests", "warnings"
            )},
            "allowed_paths": len(scope["allowed_paths"]),
            "locked_test_paths": len(scope["locked_test_paths"]),
        },
        "targets": _preview(report["targets"]),
        "warnings": _preview(report["warnings"]),
        "next_steps": _preview(report["next_steps"], limit=5 if "approval_request" in report else 1),
        "approved": "approval" in report,
    }
    if "approval_request" in report:
        summary["approval_request"] = report["approval_request"]
    return summary


def emit_snapshot(root, args, snapshot):
    emit_report(root, args, snapshot, _snapshot_summary)


def _write_full_json(stream, report, pretty):
    """Hash the bytes as written without building a second full-sized string or byte buffer."""
    def write(text):
        digest = hashlib.sha256()
        for start in range(0, len(text), _BLOCK_CHARS):
            block = text[start:start + _BLOCK_CHARS].encode("utf-8")
            stream.write(block)
            digest.update(block)
        stream.write(b"\n")
        digest.update(b"\n")
        return stream.tell(), digest.hexdigest()

    try:
        return write(json_text(report, pretty=pretty, ensure_ascii=False))
    except UnicodeEncodeError:
        # Match json_emit for a non-UTF-8 filename, even after earlier blocks were written.
        stream.seek(0)
        stream.truncate()
    return write(json_text(report, pretty=pretty, ensure_ascii=True))


def emit_report(root, args, report, summarize):
    """Publish the same result that would have gone to stdout, never replacing an existing file."""
    path = getattr(args, "compact", None)
    pretty = bool(getattr(args, "pretty", False))
    if path is None:
        json_emit(report, pretty=pretty)
        return
    try:
        target = path.parent.resolve(strict=True) / path.name
        if not path.name or path.name == ".." or target.is_relative_to(root) or os.path.lexists(target):
            raise LcbError(
                "--compact requires a new file outside the reviewed checkout",
                EXIT_CLI_ERROR,
                code="invalid_snapshot_output",
            )
        temp = tempfile.NamedTemporaryFile(mode="wb", dir=target.parent, delete=False)
        try:
            with temp:
                size, digest = _write_full_json(temp, report, pretty)
                temp.flush()
                os.fsync(temp.fileno())
            summary = summarize(report, {"path": str(target), "bytes": size, "sha256": digest})
            # Count the largest encoding before publication, including the final newline.
            while len(json.dumps(summary, indent=2, ensure_ascii=True)) + 1 > SUMMARY_BYTES:
                if not summary.get("top_areas"):
                    raise LcbError("Summary exceeds the byte limit", EXIT_CLI_ERROR, code="summary_too_large")
                summary["top_areas"].pop()
            recheck_git_dirs()
            os.link(temp.name, target)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    except (OSError, RuntimeError) as exc:
        raise LcbError(f"Cannot save JSON: {exc}", EXIT_CLI_ERROR, code="invalid_snapshot_output") from exc
    json_emit(summary, pretty=pretty)

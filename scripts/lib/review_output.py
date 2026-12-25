"""Bounded JSON summaries and lossless file output for review, ground and triage."""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections import Counter
from pathlib import Path

from .git_ops import EXIT_CLI_ERROR, EXIT_OK, EXIT_POLICY_FAIL, LcbError, json_emit, json_encoder, recheck_git_dirs

SUMMARY_BYTES = 50_000
TOP_AREAS = 10
_PREVIEW_BYTES = 4096
_BLOCK_BYTES = 64 * 1024
# Keep the list of live encoder fragments small, even for punctuation-heavy input.
_BATCH_CHARS = 2048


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


def _fits_pretty_json(value, limit):
    """Count the largest encoding one token at a time and stop as soon as it exceeds the limit."""
    for token in json_encoder(pretty=True, ensure_ascii=True).iterencode(value):
        limit -= len(token)
        if limit < 0:
            return False
    return True


def _preview_fits(rows):
    # In indented ASCII JSON a string list costs two bytes plus six per row
    # for punctuation and whitespace. A code point needs at most two Unicode escapes.
    budget = (_PREVIEW_BYTES - 2 - 6 * len(rows)) // 12
    for row in rows:
        if type(row) is not str or len(row) > budget:
            return _fits_pretty_json(rows, _PREVIEW_BYTES)
        budget -= len(row)
    return True


def _preview(items, limit=5):
    """Keep whole rows and make every omission visible, even for one very long path."""
    rows = items[:limit]
    while rows and not _preview_fits(rows):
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


def _json_blocks(report, pretty, ensure_ascii):
    """Encode small fragments together and split long strings into bounded UTF-8 writes."""
    encoder = json_encoder(pretty=pretty, ensure_ascii=ensure_ascii)
    parts = []
    used = 0
    for token in encoder.iterencode(report):
        used += len(token)
        if used > _BATCH_CHARS:
            if parts:
                yield "".join(parts).encode("utf-8")
                parts.clear()
            used = len(token)
            if used > _BATCH_CHARS:
                # One Unicode code point takes at most four UTF-8 bytes.
                chars = _BLOCK_BYTES // 4
                for start in range(0, used, chars):
                    yield token[start:start + chars].encode("utf-8")
                used = 0
                continue
        parts.append(token)
    if parts:
        yield "".join(parts).encode("utf-8")
    yield b"\n"


def _write_full_json(stream, report, pretty):
    """Hash exactly what is written, restarting both the file and digest on ASCII fallback."""
    def write(ensure_ascii):
        digest = hashlib.sha256()
        for block in _json_blocks(report, pretty, ensure_ascii):
            stream.write(block)
            digest.update(block)
        return stream.tell(), digest.hexdigest()

    try:
        return write(False)
    except UnicodeEncodeError:
        # Match json_emit for a non-UTF-8 filename, even after earlier blocks were written.
        stream.seek(0)
        stream.truncate()
    return write(True)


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
        # The writer already batches data. Avoid a second large platform-dependent buffer.
        temp = tempfile.NamedTemporaryFile(mode="wb", buffering=4096, dir=target.parent, delete=False)
        try:
            with temp:
                # Keep the named file's lifetime, but avoid forwarding each I/O call through its wrapper.
                stream = temp.file
                size, digest = _write_full_json(stream, report, pretty)
                stream.flush()
                os.fsync(stream.fileno())
            summary = summarize(report, {"path": str(target), "bytes": size, "sha256": digest})
            # Count the largest encoding before publication, including the final newline.
            while not _fits_pretty_json(summary, SUMMARY_BYTES - 1):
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

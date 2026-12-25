"""Present one pinned snapshot as the original map or a bounded summary and a full file."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

from .git_ops import EXIT_CLI_ERROR, LcbError, json_emit, recheck_git_dirs

SUMMARY_BYTES = 50_000
TOP_AREAS = 10


def add_compact_option(parser):
    parser.add_argument(
        "--compact",
        type=Path,
        metavar="FILE",
        help="With --ref, save the full snapshot to a new file outside the checkout and print a short JSON summary",
    )


def _summary(snapshot, full_json):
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

    # Pretty, ASCII-escaped JSON bounds both normal encodings, including the final newline.
    # Drop whole preview rows, never truncate paths or the authoritative snapshot.
    while len(json.dumps(summary, indent=2, ensure_ascii=True)) + 1 > SUMMARY_BYTES:
        if not summary["top_areas"]:
            raise LcbError("Snapshot summary exceeds the byte limit", EXIT_CLI_ERROR, code="summary_too_large")
        summary["top_areas"].pop()
    return summary


def emit_snapshot(root, args, snapshot):
    """Keep the default stdout contract. Publish a requested file once, without replacing any entry."""
    path = getattr(args, "compact", None)
    if path is None:
        json_emit(snapshot, pretty=args.pretty)
        return
    try:
        target = path.parent.resolve(strict=True) / path.name
        if not path.name or path.name == ".." or target.is_relative_to(root) or os.path.lexists(target):
            raise LcbError(
                "--compact requires a new file outside the reviewed checkout",
                EXIT_CLI_ERROR,
                code="invalid_snapshot_output",
            )
        temp = tempfile.NamedTemporaryFile(mode="w+", encoding="utf-8", newline="\n", dir=target.parent, delete=False)
        try:
            with temp:
                json_emit(snapshot, pretty=args.pretty, stream=temp)
                os.fsync(temp.fileno())
                size = temp.buffer.tell()
                temp.buffer.seek(0)
                digest = hashlib.file_digest(temp.buffer, "sha256").hexdigest()
            summary = _summary(snapshot, {"path": str(target), "bytes": size, "sha256": digest})
            recheck_git_dirs()
            os.link(temp.name, target)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    except (OSError, RuntimeError) as exc:
        raise LcbError(f"Cannot save snapshot: {exc}", EXIT_CLI_ERROR, code="invalid_snapshot_output") from exc
    json_emit(summary, pretty=args.pretty)

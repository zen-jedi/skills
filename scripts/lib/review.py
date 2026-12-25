"""Review CLI and deterministic sharding of the snapshot inventory."""

from __future__ import annotations

import hashlib
from collections import Counter

from . import conformance
from .git_ops import EXIT_CLI_ERROR, EXIT_INTERNAL, LcbError, repo_root
from .review_map import snapshot_map
from .review_output import add_compact_option, emit_snapshot

SHARD_UNION_PATH_LIMIT = 5000
"""Maximum number of paths echoed in the plan-level union listing; larger unions report
count and digest only, with `truncated: true`. Per-shard path lists are never truncated:
downstream replay of a single shard needs every path."""


def _digest_paths(paths):
    """Stable digest of an ordered path list (newline-joined; NUL cannot appear in a path)."""
    h = hashlib.sha256()
    for p in paths:
        h.update(p.encode("utf-8", "surrogatepass"))
        h.update(b"\n")
    return h.hexdigest()


def _coverage_class(area):
    """Classify one mapped area into the shard coverage sets.

    `inspected` files were actually read at this commit (the shard never advertises an
    uninspected file as reviewed); `deferred` files were analysable but skipped by the
    budget; `omitted` files are non-reviewable in this milestone (boundary status such as
    `no_source_analyzer`, `submodule`, `symlink`, `source_size_limit`, ...).
    """
    if area["status"] in {"mapped", "limited"}:
        return "inspected"
    if area["status"] == "deferred":
        return "deferred"
    return "omitted"


def review_shards(review_map, size):
    """Deterministic F2 shard plan over the review inventory of an already-built map.

    Membership is the ordered set of inventory paths of the pinned commit's map (the same
    inventory `review start --ref` declares). Sharding is a pure partition computed from
    that ordered list plus the map's per-path coverage classes; it reads no file bodies
    and changes nothing about which files are inspected. A dirty working tree or
    untracked files change nothing (the map is commit-pinned). Each shard is
    self-describing (pinned ref/sha, universe digest, index, path list) so a single shard
    can be selected and replayed downstream without rescanning unrelated file bodies.
    """
    if size is None:
        return None
    if size <= 0:
        raise LcbError("Shard size must be a positive integer", EXIT_CLI_ERROR, code="invalid_shard_size")
    areas = sorted(review_map["areas"], key=lambda a: a["path"])
    paths = [a["path"] for a in areas]
    coverage = {a["path"]: _coverage_class(a) for a in areas}
    universe_digest = _digest_paths(paths)
    chunks = [paths[i : i + size] for i in range(0, len(paths), size)] or [[]]
    shards = []
    for i, chunk in enumerate(chunks):
        counts = Counter(coverage[p] for p in chunk)
        shards.append(
            {
                "shard_id": f"{review_map['sha'][:12]}/{universe_digest[:12]}/{i:04d}",
                "index": i,
                "count": len(chunk),
                "digest": _digest_paths(chunk),
                "coverage": {kind: counts.get(kind, 0) for kind in ("inspected", "deferred", "omitted")},
                "paths": chunk,
            }
        )
    union_paths = [p for chunk in chunks for p in chunk]
    truncated = len(union_paths) > SHARD_UNION_PATH_LIMIT
    return {
        "sha": review_map["sha"],
        "shard_size": size,
        "file_count": len(paths),
        "universe_digest": universe_digest,
        "shard_count": len(shards),
        "shards": shards,
        "coverage": {
            kind: sum(1 for p in paths if coverage[p] == kind) for kind in ("inspected", "deferred", "omitted")
        },
        "budget": review_map["budget"],
        "budget_selected": [p for p in paths if coverage[p] == "inspected"],
        "budget_deferred": review_map["remaining"],
        "union": {
            "count": len(union_paths),
            "digest": _digest_paths(union_paths),
            "truncated": truncated,
            "paths": union_paths[:SHARD_UNION_PATH_LIMIT],
            **(
                {"truncated_note": f"{len(union_paths) - SHARD_UNION_PATH_LIMIT} paths omitted from this listing only"}
                if truncated
                else {}
            ),
        },
    }


def _shard_selection(plan, shard):
    """Resolve a `--shard` selector against a built shard plan.

    The selector is a nonnegative integer index into the plan's ordered shards
    (`shards[index].index == shard`); the full stable `shard_id`
    (`sha12/universe-digest12/index`) is also accepted so a worker can pin the exact
    shard it replays. Returns (selected shard dict, selected paths list). Raises
    LcbError for a missing index or an id that matches no shard.
    """
    shards = plan["shards"]
    selector = str(shard)
    for s in shards:
        if s["shard_id"] == selector:
            return s, list(s["paths"])
    if selector.isdigit():
        idx = int(selector)
        for s in shards:
            if s["index"] == idx:
                return s, list(s["paths"])
        raise LcbError(
            f"No shard {idx} in this plan (shard_count={len(shards)})",
            EXIT_CLI_ERROR,
            code="invalid_shard",
        )
    raise LcbError(
        f"Unrecognized shard selector {shard!r}: use a shard index (0..{len(shards) - 1}) "
        "or a full shard_id from the plan",
        EXIT_CLI_ERROR,
        code="invalid_shard",
    )


def _review(args):
    root = repo_root(args.repo)
    if args.shard is not None and args.shard_size is None:
        raise LcbError(
            "--shard requires --shard-size (select one shard of a plan)",
            EXIT_CLI_ERROR,
            code="invalid_shard",
        )
    if args.shard is None:
        payload = snapshot_map(root, args.ref, args.budget, polyglot=args.polyglot)
        shards = review_shards(payload, args.shard_size)
        if shards is not None:
            payload["shards"] = shards
        emit_snapshot(root, args, payload)
        return 0
    # Single-shard selection: enumerate the tree metadata once (no blob reads) to build
    # the plan, then read only the selected shard's blobs. A read counter proves the
    # bound: every blob fetch goes through it and only selected paths are fetched.
    reads = []
    inventory = snapshot_map(
        root, args.ref, budget=0, polyglot=False, shard_paths=set(), read_counter=reads.append
    )
    # budget=0 marks every analysable file deferred/budget_exhausted without reading it;
    # build the full plan from that pure inventory (path list and coverage classes only).
    inventory_plan = review_shards(inventory, args.shard_size)
    inventory_universe = inventory_plan["universe_digest"]
    selected, selected_paths = _shard_selection(inventory_plan, args.shard)
    selected_index = selected["index"]
    # Re-check the pinned ref resolved to the same commit before touching any blob.
    payload = snapshot_map(
        root,
        args.ref,
        args.budget,
        polyglot=args.polyglot,
        shard_paths=selected_paths,
        read_counter=reads.append,
    )
    if payload["sha"] != inventory["sha"]:
        raise LcbError("Ref moved between inventory and selection", EXIT_INTERNAL, code="ref_moved")
    # Re-plan against the real payload (coverage classes matter for the coverage sets).
    plan = review_shards(payload, args.shard_size)
    if plan["universe_digest"] != inventory_universe:
        raise LcbError("Shard universe changed between passes", EXIT_INTERNAL, code="shard_universe_changed")
    selected = plan["shards"][selected_index]
    selected_set = set(selected_paths)
    # Every blob actually read in this run went through the counter; the bound is proved,
    # not assumed: any read outside the selected shard is an internal error.
    for path in reads:
        if path not in selected_set:
            raise LcbError(f"Blob read outside selected shard: {path}", EXIT_INTERNAL, code="shard_read_overrun")
    payload["shards"] = plan
    payload["shards"]["selected"] = dict(selected)
    payload["blob_reads"] = sorted(set(reads))
    emit_snapshot(root, args, payload)
    return 0


def register_subparsers(subparsers):
    parser = subparsers.add_parser("review", help="Survey a committed snapshot")
    actions = parser.add_subparsers(dest="operation", required=True)
    from .discovery import register_discover
    from .findings import register_check
    from .release import register_report
    from .review_packet import register as register_packet

    register_packet(actions)
    register_discover(actions)
    register_check(actions)
    register_report(actions)
    # `conformance` is registered here so `scripts/lcb.py` keeps its canonical module loop
    # (AST subcommand discovery reads that literal); children/options live in conformance.py.
    conf_parser = subparsers.add_parser(
        "conformance",
        help="Record and qualify per-cell distribution conformance and preregistered measurement evidence",
    )
    conformance.register_subparsers(conf_parser)

    start = actions.add_parser("start", help="Map review areas and edges")
    add_compact_option(start)
    start.add_argument("--ref", required=True, help="Git revision to resolve once")
    start.add_argument("--budget", type=int, help="Maximum source files to inspect")
    start.add_argument(
        "--shard",
        metavar="SELECTOR",
        help=(
            "Analyze only one shard of the --shard-size plan. SELECTOR is the shard index "
            "(0..shard_count-1) or a full shard_id (sha12/universe-digest12/index) from a "
            "previous plan. Only that shard's file bodies are read; the rest of the inventory "
            "is enumerated from tree metadata and marked deferred (shard_selection). "
            "Requires --shard-size."
        ),
    )
    start.add_argument(
        "--shard-size",
        type=int,
        help="Deterministically partition the review file inventory into shards of N paths (opt-in; default unchanged)",
    )
    start.add_argument(
        "--polyglot",
        action="store_true",
        help="Also map C, Go, Rust, Java and SQL call edges (opt-in; default output is unchanged)",
    )
    start.set_defaults(func=_review)

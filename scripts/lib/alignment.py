"""Driver-agnostic, opt-in Statement Alignment packet builder and critic verdict verifier."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from . import project_spec, schema_check
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    LcbError,
    json_emit,
    read_argument_file,
    repo_root,
    run_git,
)

PACKET_SCHEMA_VERSION = "1.0"
REVIEW_LIMIT = 262144
SCHEMA = project_spec.INSTALL / "schemas/alignment_review.schema.json"
VERDICTS = (
    "aligned",
    "narrowed_domain",
    "vacuous_witness",
    "surrogate_risk",
    "missing_boundary",
    "unaligned",
)
ADVISORY_NOTE = (
    "advisory_prompts are non-exhaustive cues, not mechanical semantic completeness; "
    "evaluate every claim against source, assumptions, decisions, positive cases, and counterexamples."
)
_INT_TOKEN_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)$")
_UNIVERSAL_NUMERIC_RE = re.compile(r"\b(all|any|every|integers?|signed|negative|zero|arbitrary)\b", re.IGNORECASE)


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _domain_digest(prefix: bytes, value: Any) -> str:
    return hashlib.sha256(prefix + b"\0" + _canonical_bytes(value)).hexdigest()


def _load_review_schema() -> dict[str, Any]:
    try:
        raw = SCHEMA.read_bytes()
    except OSError as exc:
        raise LcbError(
            "Installed alignment review schema is unavailable",
            EXIT_MISSING_BINARY,
            code="infrastructure_error",
            details={"status": "infrastructure_error", "reason": "missing_checker:" + SCHEMA.name},
        ) from exc
    try:
        schema = schema_check.load_json(raw)
        schema_check.check_schema(schema)
    except (ValueError, RecursionError) as exc:
        raise LcbError(
            "Installed alignment review schema is invalid",
            EXIT_MISSING_BINARY,
            code="infrastructure_error",
            details={"status": "infrastructure_error", "reason": "invalid_alignment_schema"},
        ) from exc
    return schema


def _advisory_prompts(spec: dict[str, Any]) -> list[dict[str, str]]:
    """Deterministic, non-exhaustive advisory prompts for a fresh-context semantic critic."""
    prompts = project_spec.example_prompts(spec)
    for claim in spec["claims"]:
        cid = claim["id"]
        pos_ints = [
            int(arg)
            for step in claim["positive"]
            for arg in step["argv"]
            if _INT_TOKEN_RE.fullmatch(arg)
        ]
        if pos_ints and all(n > 0 for n in pos_ints) and _UNIVERSAL_NUMERIC_RE.search(claim["quote"]):
            prompts.append({
                "claim_id": cid,
                "kind": "domain_narrowing_cue",
                "prompt": (
                    "Advisory: quote uses universal or signed numeric wording while all positive-case numeric "
                    "arguments are strictly positive (> 0); check whether negative, zero, or boundary cases are missing."
                ),
            })
        if all(step["exit"] == 0 for step in claim["counterexample"]):
            prompts.append({
                "claim_id": cid,
                "kind": "non_vacuity_cue",
                "prompt": (
                    "Advisory: every counterexample step expects exit 0; verify the counterexample distinguishes "
                    "defective or constant implementations rather than acting as a vacuous witness."
                ),
            })
    return prompts


def _ref_context(root: Path, ref: str) -> dict[str, Any]:
    proc = run_git(root, ["rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"])
    if proc.returncode:
        raise LcbError("Cannot resolve alignment revision", EXIT_CLI_ERROR, code="invalid_release_ref")
    sha = proc.stdout.strip()
    tree = run_git(root, ["rev-parse", f"{sha}^{{tree}}"], check=True).stdout.strip()
    listed = run_git(root, ["ls-tree", "-r", "--name-only", "-z", sha], check=True).stdout
    files = sorted(path for path in listed.split("\0") if path)
    return {"commit": sha, "tree": tree, "files": files}


def _packet_core(
    spec: dict[str, Any],
    spec_id: str,
    ref_context: dict[str, Any] | None,
) -> dict[str, Any]:
    """Deterministic, advisory-free payload hashed into `packet_id`."""
    return {
        "schema_version": PACKET_SCHEMA_VERSION,
        "kind": "alignment_packet",
        "spec_id": spec_id,
        "profile": spec["profile"],
        "entrypoint": spec["entrypoint"],
        "source": spec["source"],
        "assumptions": list(spec["assumptions"]),
        "decisions": list(spec["decisions"]),
        "waves": list(spec["waves"]),
        "claims": list(spec["claims"]),
        "rubric": {
            "verdicts": list(VERDICTS),
            "epistemic_level": "critic_asserted",
        },
        "ref_context": ref_context,
    }


def build_packet(
    spec: dict[str, Any],
    spec_id: str,
    *,
    root: Path | None = None,
    ref: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic, conversation-free Statement Alignment packet bound to `spec_id`.

    `packet_id` hashes only `_packet_core` (excluding `advisory_prompts` and `rubric.advisory_note`)
    so advisory wording edits never invalidate stored critic reviews.
    """
    ref_context = _ref_context(root, ref) if (root is not None and ref is not None) else None
    core = _packet_core(spec, spec_id, ref_context)
    packet_id = _domain_digest(b"lcb-alignment-packet-v1", core)
    return {
        "packet_id": packet_id,
        **core,
        "advisory_prompts": _advisory_prompts(spec),
        "rubric": {
            **core["rubric"],
            "advisory_note": ADVISORY_NOTE,
        },
    }


def build_packet_from_file(spec_path: Path, *, repo: str | Path | None = None, ref: str | None = None) -> dict[str, Any]:
    """Validate `spec_path` structurally (without requiring owner approval) and build its alignment packet."""
    spec, request, _ = project_spec.read(spec_path, approved=False)
    _load_review_schema()
    root = repo_root(repo) if ref is not None else None
    return build_packet(spec, request["id"], root=root, ref=ref)


def _invalid_review(message: str) -> LcbError:
    return LcbError(message, EXIT_CLI_ERROR, code="invalid_alignment_review")


def verify_alignment(
    spec: dict[str, Any],
    spec_id: str,
    review_path: Path,
    *,
    root: Path | None = None,
    ref: str | None = None,
) -> dict[str, Any]:
    """Verify strict JSON, schema, exact `spec_id`/`packet_id` binding, 1-to-1 claim coverage, and all-aligned verdicts.

    Returns an honest `critic_asserted` verification record (recording `critic_identity` as asserted).
    """
    packet = build_packet(spec, spec_id, root=root, ref=ref)
    raw = read_argument_file(review_path, what="alignment review", code="invalid_alignment_review", limit=REVIEW_LIMIT)
    schema = _load_review_schema()
    try:
        review = schema_check.load_json(raw.encode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise _invalid_review("Invalid strict JSON alignment review") from exc
    failure = schema_check.first_failure(review, schema)
    if failure:
        raise _invalid_review(f"{failure[0]}: {failure[2]}")
    if not review["critic_identity"].strip():
        raise _invalid_review("critic_identity must not be blank")
    if "critic_model" in review and not review["critic_model"].strip():
        raise _invalid_review("critic_model must not be blank")
    for row in review["claims"]:
        if not row["rationale"].strip() or any(not item.strip() for item in row["missing_cases"]):
            raise _invalid_review("Claim rationale and missing_cases entries must not be blank")

    if review["spec_id"] != spec_id:
        raise LcbError(
            "Alignment review spec_id does not match the project specification",
            EXIT_POLICY_FAIL,
            code="spec_id_mismatch",
            details={"expected_spec_id": spec_id, "actual_spec_id": review["spec_id"]},
        )
    if review["packet_id"] != packet["packet_id"]:
        raise LcbError(
            "Alignment review packet_id does not match the deterministic alignment packet",
            EXIT_POLICY_FAIL,
            code="packet_id_mismatch",
            details={"expected_packet_id": packet["packet_id"], "actual_packet_id": review["packet_id"]},
        )

    expected_ids = [claim["id"] for claim in spec["claims"]]
    expected_set = set(expected_ids)
    seen: set[str] = set()
    duplicate: list[str] = []
    unknown: list[str] = []
    for row in review["claims"]:
        cid = row["claim_id"]
        if cid in seen:
            duplicate.append(cid)
        seen.add(cid)
        if cid not in expected_set:
            unknown.append(cid)
    missing = [cid for cid in expected_ids if cid not in seen]
    if missing or unknown or duplicate:
        raise LcbError(
            "Alignment review lacks exact 1-to-1 claim_id coverage",
            EXIT_POLICY_FAIL,
            code="incomplete_alignment",
            details={
                "spec_id": spec_id,
                "packet_id": packet["packet_id"],
                "missing_claims": missing,
                "unknown_claims": sorted(set(unknown)),
                "duplicate_claims": sorted(set(duplicate)),
            },
        )

    failed = [
        {
            "claim_id": row["claim_id"],
            "verdict": row["verdict"],
            "rationale": row["rationale"],
            "missing_cases": list(row["missing_cases"]),
        }
        for row in review["claims"]
        if row["verdict"] != "aligned"
    ]
    if failed:
        raise LcbError(
            "Statement alignment review reported non-aligned claims",
            EXIT_POLICY_FAIL,
            code="statement_alignment_failed",
            details={
                "spec_id": spec_id,
                "packet_id": packet["packet_id"],
                "critic_identity": review["critic_identity"],
                "critic_identity_provenance": "asserted",
                "epistemic_level": "critic_asserted",
                "failed_claims": failed,
            },
        )

    result: dict[str, Any] = {
        "ok": True,
        "status": "critic_asserted",
        "epistemic_level": "critic_asserted",
        "spec_id": spec_id,
        "packet_id": packet["packet_id"],
        "alignment_digest": _domain_digest(b"lcb-alignment-review-v1", review),
        "critic_identity": review["critic_identity"],
        "critic_identity_provenance": "asserted",
        "claims_verified": expected_ids,
    }
    if "critic_model" in review:
        result["critic_model"] = review["critic_model"]
    return result


def handle_align_pack(args: argparse.Namespace) -> int:
    packet = build_packet_from_file(args.spec, repo=args.repo, ref=getattr(args, "ref", None))
    json_emit(packet, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK


def handle_align_verify(args: argparse.Namespace) -> int:
    spec, request, _ = project_spec.read(args.spec, approved=False)
    ref = getattr(args, "ref", None)
    root = repo_root(args.repo) if ref is not None else None
    result = verify_alignment(spec, request["id"], args.review, root=root, ref=ref)
    json_emit(result, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK


def register(actions: Any) -> None:
    pack_cmd = actions.add_parser(
        "align-pack",
        help="Emit a deterministic, conversation-free Statement Alignment packet for a project spec",
    )
    pack_cmd.add_argument("--spec", type=Path, required=True)
    pack_cmd.add_argument("--ref", help="Optional committed revision whose tree metadata is bound into the packet")
    pack_cmd.set_defaults(func=handle_align_pack)

    verify_cmd = actions.add_parser(
        "align-verify",
        help="Verify a fresh-context critic Statement Alignment review against a project spec",
    )
    verify_cmd.add_argument("--spec", type=Path, required=True)
    verify_cmd.add_argument("--review", type=Path, required=True)
    verify_cmd.add_argument("--ref", help="Optional committed revision matching the align-pack invocation")
    verify_cmd.set_defaults(func=handle_align_verify)

"""P10.U7: Epistemic provenance on release receipts."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
SCHEMAS = ROOT / "schemas"

for _extra_path in (str(ROOT / "scripts"), str(ROOT / "tests/acceptance/phase9")):
    if _extra_path not in sys.path:
        sys.path.insert(0, _extra_path)

from p9_helpers import (  # noqa: E402
    MATH,
    commit,
    fixture_spec,
    git,
    invoke,
    owner_context,
    packed_installation,
)

__all__ = ["owner_context", "packed_installation"]


def _receipt_schema(root: Path = ROOT) -> dict:
    return json.loads((root / "schemas/release_receipt.schema.json").read_text(encoding="utf-8"))


def _setup_green_project(p9_owner, tmp_path: Path, *, spec: dict | None = None) -> tuple[dict, str, Path, str]:
    spec = fixture_spec("math") if spec is None else spec
    spec_id = p9_owner.sign(spec)
    repo = tmp_path / "app"
    p9_owner.cli(repo, "init", rc=3)
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "app.py").write_text(MATH, encoding="utf-8")
    sha = commit(repo, "Implement arithmetic CLI")
    return spec, spec_id, repo, sha


def _make_review(
    packet: dict,
    *,
    verdicts: dict[str, str] | None = None,
    critic_identity: str = "independent-reviewer-a",
    critic_model: str | None = "claude-opus-4",
    epistemic_level: str = "critic_asserted",
    spec_id: str | None = None,
    packet_id: str | None = None,
    omit_claims: set[str] | None = None,
) -> dict:
    verdicts = verdicts or {}
    omit_claims = omit_claims or set()
    rows = []
    for claim in packet["claims"]:
        cid = claim["id"]
        if cid in omit_claims:
            continue
        verdict = verdicts.get(cid, "aligned")
        rows.append(
            {
                "claim_id": cid,
                "verdict": verdict,
                "rationale": f"Evaluated claim {cid} against source and witnesses.",
                "missing_cases": [] if verdict == "aligned" else [f"missing boundary case for {cid}"],
            }
        )
    review = {
        "schema_version": "1.0",
        "packet_id": packet["packet_id"] if packet_id is None else packet_id,
        "spec_id": packet["spec_id"] if spec_id is None else spec_id,
        "critic_identity": critic_identity,
        "epistemic_level": epistemic_level,
        "claims": rows,
    }
    if critic_model is not None:
        review["critic_model"] = critic_model
    return review


# ---------------------------------------------------------------------------
# Part B: schemas/release_receipt.schema.json backwards compatibility & enum
# ---------------------------------------------------------------------------


def test_release_receipt_schema_accepts_legacy_and_enforces_epistemic_enum():
    schema = _receipt_schema()
    h64 = "a" * 64
    legacy = {
        "schema_version": "1.0",
        "route": "project",
        "artifact": {"commit": "b" * 40, "tree": "c" * 40},
        "inputs": {"profile": "cli-json-v1"},
        "checker_sha256": h64,
        "checker_files": {"release.py": h64},
        "observation": {"status": "green", "checks": []},
        "results": {"sum": {"requirement_sha256": h64, "evidence_sha256": h64, "outcome": "passed"}},
        "replay": ["project", "accept"],
        "problems": [],
        "status": "accepted",
    }
    # Legacy Phase 5-9 receipts without epistemic_level or alignment remain valid.
    jsonschema.validate(legacy, schema)

    for level in ("source_inspected_only", "mocked_unit", "clean_room_replayed", "human_verified"):
        jsonschema.validate({**legacy, "epistemic_level": level}, schema)

    alignment_meta = {
        "alignment_digest": h64,
        "packet_id": h64,
        "spec_id": h64,
        "critic_identity": "critic-1",
        "critic_identity_provenance": "asserted",
        "epistemic_level": "critic_asserted",
        "claims_verified": ["sum"],
    }
    jsonschema.validate({**legacy, "epistemic_level": "critic_asserted", "alignment": alignment_meta}, schema)

    # Owner Decision 6: "statement_aligned" is forbidden; receipt must use "critic_asserted".
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**legacy, "epistemic_level": "statement_aligned"}, schema)

    # critic_asserted without alignment metadata is invalid.
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**legacy, "epistemic_level": "critic_asserted"}, schema)

    # alignment cannot claim non-asserted provenance or smuggle extra properties.
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {
                **legacy,
                "epistemic_level": "critic_asserted",
                "alignment": {**alignment_meta, "critic_identity_provenance": "signed"},
            },
            schema,
        )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {
                **legacy,
                "epistemic_level": "critic_asserted",
                "alignment": {**alignment_meta, "unexpected": True},
            },
            schema,
        )


# ---------------------------------------------------------------------------
# Part C: project accept --spec epistemic_level & opt-in --alignment (D6/D7)
# ---------------------------------------------------------------------------


def test_project_accept_spec_defaults_to_clean_room_replayed_and_upgrades_to_critic_asserted(p9_owner, tmp_path):
    _, spec_id, repo, sha = _setup_green_project(p9_owner, tmp_path)
    schema = _receipt_schema(p9_owner.install)

    # 1. Default accept without --alignment -> clean_room_replayed.
    base_receipt = p9_owner.cli(repo, "accept")
    jsonschema.validate(base_receipt, schema)
    assert base_receipt["status"] == "accepted"
    assert base_receipt["epistemic_level"] == "clean_room_replayed"
    assert "alignment" not in base_receipt
    assert base_receipt["replay"] == ["project", "accept", "--spec", str(p9_owner.path), "--ref", sha]

    # Legacy receipt (missing epistemic_level) replays cleanly without spurious mismatch.
    legacy_path = tmp_path / "legacy-receipt.json"
    legacy_copy = {k: v for k, v in base_receipt.items() if k != "epistemic_level"}
    legacy_path.write_text(json.dumps(legacy_copy), encoding="utf-8")
    legacy_replay = p9_owner.cli(repo, "accept", "--ref", sha, "--receipt", legacy_path)
    assert legacy_replay["status"] == "accepted"
    assert legacy_replay["receipt_comparison"] == {"changed_results": [], "changed_inputs": []}

    # 2. Opt-in --alignment verified via U5 alignment.py -> critic_asserted (NOT statement_aligned).
    packet = p9_owner.cli(repo, "align-pack")
    review_path = tmp_path / "aligned-review.json"
    review_path.write_text(json.dumps(_make_review(packet)), encoding="utf-8")
    verified = p9_owner.cli(repo, "align-verify", "--review", review_path)

    aligned_receipt = p9_owner.cli(repo, "accept", "--alignment", review_path)
    jsonschema.validate(aligned_receipt, schema)
    assert aligned_receipt["status"] == "accepted"
    assert aligned_receipt["epistemic_level"] == "critic_asserted"
    assert aligned_receipt["epistemic_level"] != "statement_aligned"
    assert aligned_receipt["alignment"] == {
        "alignment_digest": verified["alignment_digest"],
        "packet_id": packet["packet_id"],
        "spec_id": spec_id,
        "critic_identity": "independent-reviewer-a",
        "critic_identity_provenance": "asserted",
        "critic_model": "claude-opus-4",
        "epistemic_level": "critic_asserted",
        "claims_verified": ["sum", "product"],
    }
    assert aligned_receipt["inputs"]["alignment_digest"] == verified["alignment_digest"]
    assert aligned_receipt["replay"] == [
        "project",
        "accept",
        "--spec",
        str(p9_owner.path),
        "--ref",
        sha,
        "--alignment",
        str(review_path.resolve()),
    ]

    # 3. Receipt replay with matching --alignment passes; dropping --alignment flags receipt_mismatch.
    aligned_receipt_path = tmp_path / "aligned-receipt.json"
    aligned_receipt_path.write_text(json.dumps(aligned_receipt), encoding="utf-8")
    replay_ok = p9_owner.cli(repo, "accept", "--ref", sha, "--alignment", review_path, "--receipt", aligned_receipt_path)
    assert replay_ok["status"] == "accepted"
    assert replay_ok["receipt_comparison"] == {"changed_results": [], "changed_inputs": []}

    downgraded = p9_owner.cli(repo, "accept", "--ref", sha, "--receipt", aligned_receipt_path, rc=3)
    assert downgraded["status"] == "partial" and "receipt_mismatch" in downgraded["problems"]
    assert {"epistemic_level", "alignment", "inputs"} <= set(downgraded["receipt_comparison"]["changed_inputs"])

    # 4. Ref-bound align-pack --ref HEAD matches HEAD, and refuses a different commit.
    ref_packet = p9_owner.cli(repo, "align-pack", "--ref", sha)
    ref_review = tmp_path / "ref-aligned.json"
    ref_review.write_text(json.dumps(_make_review(ref_packet)), encoding="utf-8")
    ref_receipt = p9_owner.cli(repo, "accept", "--ref", sha, "--alignment", ref_review)
    assert ref_receipt["status"] == "accepted" and ref_receipt["epistemic_level"] == "critic_asserted"

    (repo / "notes.txt").write_text("new commit\n", encoding="utf-8")
    new_sha = commit(repo, "Add note")
    stale_ref = p9_owner.cli(repo, "accept", "--ref", new_sha, "--alignment", ref_review, rc=3)
    assert stale_ref["status"] == "partial" and "packet_id_mismatch" in stale_ref["problems"]
    assert stale_ref["epistemic_level"] == "clean_room_replayed" and "alignment" not in stale_ref


@pytest.mark.parametrize(
    "case,expected_problem",
    [
        ("wrong_spec_id", "spec_id_mismatch"),
        ("wrong_packet_id", "packet_id_mismatch"),
        ("incomplete_claims", "incomplete_alignment"),
        ("non_aligned_verdict", "statement_alignment_failed"),
    ],
)
def test_project_accept_alignment_policy_refusals_fail_closed_partial(p9_owner, tmp_path, case, expected_problem):
    _, spec_id, repo, _ = _setup_green_project(p9_owner, tmp_path)
    packet = p9_owner.cli(repo, "align-pack")
    if case == "wrong_spec_id":
        other_hex = ("0" if spec_id[0] != "0" else "1") + spec_id[1:]
        review = _make_review(packet, spec_id=other_hex)
    elif case == "wrong_packet_id":
        pid = packet["packet_id"]
        other_pid = ("0" if pid[0] != "0" else "1") + pid[1:]
        review = _make_review(packet, packet_id=other_pid)
    elif case == "incomplete_claims":
        review = _make_review(packet, omit_claims={"product"})
    else:
        review = _make_review(packet, verdicts={"product": "narrowed_domain"})

    review_path = tmp_path / f"{case}.json"
    review_path.write_text(json.dumps(review), encoding="utf-8")
    report = p9_owner.cli(repo, "accept", "--alignment", review_path, rc=3)
    jsonschema.validate(report, _receipt_schema(p9_owner.install))
    assert report["status"] == "partial"
    assert expected_problem in report["problems"]
    assert report["epistemic_level"] == "clean_room_replayed"
    assert "alignment" not in report


@pytest.mark.parametrize(
    "case",
    [
        "malformed_json",
        "duplicate_key",
        "statement_aligned_level",
        "aligned_with_missing_cases",
        "extra_property",
        "symlink_review",
        "without_spec",
    ],
)
def test_project_accept_alignment_invalid_inputs_exit_2(p9_owner, tmp_path, case):
    _, _, repo, _ = _setup_green_project(p9_owner, tmp_path)
    packet = p9_owner.cli(repo, "align-pack")
    review_path = tmp_path / f"{case}.json"

    if case == "malformed_json":
        review_path.write_text("{not json", encoding="utf-8")
    elif case == "duplicate_key":
        valid_text = json.dumps(_make_review(packet))
        review_path.write_text(valid_text[:-1] + ',"spec_id":"' + packet["spec_id"] + '"}', encoding="utf-8")
    elif case == "statement_aligned_level":
        review_path.write_text(json.dumps(_make_review(packet, epistemic_level="statement_aligned")), encoding="utf-8")
    elif case == "aligned_with_missing_cases":
        review = _make_review(packet)
        review["claims"][0]["missing_cases"] = ["negative input edge case"]
        review_path.write_text(json.dumps(review), encoding="utf-8")
    elif case == "extra_property":
        review_path.write_text(json.dumps({**_make_review(packet), "extra": 1}), encoding="utf-8")
    elif case == "symlink_review":
        real = tmp_path / "real.json"
        real.write_text(json.dumps(_make_review(packet)), encoding="utf-8")
        review_path.symlink_to(real)
    else:
        review_path.write_text(json.dumps(_make_review(packet)), encoding="utf-8")
        out = invoke(p9_owner.bin, repo, "project", "accept", "--alignment", review_path, rc=2)
        assert out["code"] == "invalid_alignment_review"
        return

    out = p9_owner.cli(repo, "accept", "--alignment", review_path, rc=2)
    assert out["code"] == "invalid_alignment_review"


def test_project_accept_broken_code_never_upgrades_to_critic_asserted(p9_owner, tmp_path):
    _, _, repo, _ = _setup_green_project(p9_owner, tmp_path)
    packet = p9_owner.cli(repo, "align-pack")
    review_path = tmp_path / "aligned.json"
    review_path.write_text(json.dumps(_make_review(packet)), encoding="utf-8")
    (repo / "app.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
    commit(repo, "Break CLI")

    report = p9_owner.cli(repo, "accept", "--alignment", review_path, rc=3)
    jsonschema.validate(report, _receipt_schema(p9_owner.install))
    assert report["status"] == "partial"
    assert "behavior_mismatch" in report["problems"]
    assert report["epistemic_level"] == "clean_room_replayed"

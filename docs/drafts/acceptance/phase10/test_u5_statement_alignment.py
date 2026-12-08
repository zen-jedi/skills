"""P10.U5: Operationalize goldfish (scope-free, symlink-safe) and Statement Alignment."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
LCB = ROOT / "scripts/lcb.py"
SCHEMAS = ROOT / "schemas"
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _git(repo: Path, *args: object, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *map(str, args)],
        capture_output=True,
        text=True,
        check=check,
    )


def _new_repo(repo: Path, *, commit_initial: bool = True) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "Fixture")
    _git(repo, "config", "user.email", "fixture@example.invalid")
    if commit_initial:
        (repo / "src").mkdir()
        (repo / "src/app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
        (repo / "migrations").mkdir()
        (repo / "migrations/001.sql").write_text("create table t (id int);\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "Initial")
    return repo


def _invoke(repo: Path, *args: object, rc: int = 0, env: dict[str, str] | None = None) -> dict:
    proc_env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        proc_env.pop(key, None)
    if env:
        proc_env.update(env)
    proc = subprocess.run(
        [sys.executable, str(LCB), "--repo", str(repo), *map(str, args)],
        env=proc_env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == rc, (proc.args, proc.returncode, proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def _step(argv: list[str], value: object = None, exit_code: int = 0) -> dict:
    return {"argv": argv, "exit": exit_code, "expect": "empty" if value is None else "json", "value": value}


def _math_spec(*, narrowed: bool = False) -> dict:
    prod_step = _step(["product", "2", "4"], 8) if narrowed else _step(["product", "-3", "4"], -12)
    claims = [
        ("sum", "Add signed integers.", [_step(["sum", "-3", "4"], 1)], [_step(["sum", "0", "0"], 0)]),
        ("product", "Multiply all integers.", [prod_step], [_step(["unknown", "1", "2"], exit_code=2)]),
    ]
    return {
        "version": "2.0",
        "profile": "cli-json-v1",
        "entrypoint": "app.py",
        "approval_tag": "owner/cli",
        "source": " ".join(c[1] for c in claims),
        "decisions": [{"question": "Runtime?", "answer": "Python"}],
        "assumptions": ["Standard library only."],
        "waves": [
            {"id": "first", "paths": ["app.py"], "depends_on": []},
            {"id": "second", "paths": ["app.py"], "depends_on": ["first"]},
        ],
        "claims": [
            {"id": c[0], "quote": c[1], "wave": wave, "positive": c[2], "counterexample": c[3]}
            for c, wave in zip(claims, ("first", "second"), strict=True)
        ],
    }


def _write_spec(path: Path, spec: dict) -> str:
    raw = (json.dumps(spec, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return hashlib.sha256(b"lcb-project-spec-v2\0" + raw).hexdigest()


def _review_payload(
    packet: dict,
    verdicts: dict[str, tuple[str, str, list[str]]],
    *,
    identity: str = "external-critic-a",
    model: str | None = "independent-model",
) -> dict:
    doc: dict = {
        "schema_version": "1.0",
        "packet_id": packet["packet_id"],
        "spec_id": packet["spec_id"],
        "critic_identity": identity,
        "epistemic_level": "critic_asserted",
        "claims": [
            {"claim_id": cid, "verdict": verdict, "rationale": rationale, "missing_cases": missing}
            for cid, (verdict, rationale, missing) in verdicts.items()
        ],
    }
    if model is not None:
        doc["critic_model"] = model
    return doc


# --- L36, L34, L73: goldfish pack --no-scope / --spec & symlink-refusing write_state_file ---------------


def test_goldfish_pack_no_scope_succeeds_without_scope_and_validates(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path / "repo")
    secret = "LCB_U5_CANARY_SECRET_9912"
    (repo / "src/app.py").write_text("def run():\n    return 2\n", encoding="utf-8")

    # Plain `goldfish pack` still requires a scope.
    missing = _invoke(repo, "goldfish", "pack", rc=2)
    assert missing["code"] == "missing_scope"

    # `--no-scope` succeeds without `.lcb/scope.json`, writes schema-valid bundle, leaks no secrets.
    out = _invoke(repo, "goldfish", "pack", "--no-scope", env={"SECRET_TOKEN": secret, "LCB_CANARY": secret})
    assert out["ok"] is True and out["bundle_path"] == ".lcb/goldfish_bundle.json"
    bundle_path = repo / ".lcb/goldfish_bundle.json"
    text = bundle_path.read_text(encoding="utf-8")
    assert secret not in text
    bundle = json.loads(text)
    schema = json.loads((SCHEMAS / "goldfish_bundle.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(bundle, schema)
    assert bundle["scope"] == {}
    assert bundle["base_ref"] == _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert bundle["diff_paths"] == ["src/app.py"]

    # Works cleanly on an unborn repository too.
    unborn = _new_repo(tmp_path / "unborn", commit_initial=False)
    (unborn / "notes.txt").write_text("draft\n", encoding="utf-8")
    out_unborn = _invoke(unborn, "goldfish", "pack", "--no-scope")
    assert out_unborn["ok"] is True and out_unborn["head_sha"] is None and out_unborn["base_ref"] == "HEAD"
    jsonschema.validate(json.loads((unborn / ".lcb/goldfish_bundle.json").read_text(encoding="utf-8")), schema)

    # `--no-scope` cannot combine with `--ref`.
    conflict = _invoke(repo, "goldfish", "pack", "--no-scope", "--ref", "HEAD", rc=2)
    assert conflict["code"] == "cli_error"


def test_goldfish_pack_refuses_symlink_at_bundle_and_dir_without_prose_triage_hint(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path / "repo")
    protected = repo / "migrations/001.sql"
    before = protected.read_bytes()
    (repo / ".lcb").mkdir()
    bundle_link = repo / ".lcb/goldfish_bundle.json"
    bundle_link.symlink_to("../migrations/001.sql")

    # L34: symlink at `.lcb/goldfish_bundle.json` is refused (never replaced, never followed).
    refused = _invoke(repo, "goldfish", "pack", "--no-scope", rc=3)
    assert refused["code"] == "invalid_path" and "Next:" in refused["error"]
    assert "run triage again" not in refused["error"]
    assert bundle_link.is_symlink()
    assert protected.read_bytes() == before

    # L73: symlinked `.lcb` dir refuses cleanly without stale unbackticked prose "run triage again".
    bundle_link.unlink()
    (repo / ".lcb").rename(repo / "state")
    (repo / ".lcb").symlink_to("state")
    refused_dir = _invoke(repo, "goldfish", "pack", "--no-scope", rc=3)
    assert refused_dir["code"] == "invalid_path" and "Next:" in refused_dir["error"]
    assert "run triage again" not in refused_dir["error"]
    assert not (repo / "state/goldfish_bundle.json").exists()


def test_goldfish_pack_spec_emits_alignment_packet_without_scope(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path / "repo")
    spec_path = tmp_path / "spec.json"
    spec_id = _write_spec(spec_path, _math_spec())
    secret = "LCB_U5_SPEC_CANARY_4411"
    from_goldfish = _invoke(repo, "goldfish", "pack", "--spec", spec_path, env={"LCB_CANARY": secret})
    from_project = _invoke(repo, "project", "align-pack", "--spec", spec_path)
    assert from_goldfish == from_project
    assert from_goldfish["spec_id"] == spec_id
    assert secret not in json.dumps(from_goldfish)
    assert not (repo / ".lcb/goldfish_bundle.json").exists()


# --- Schema strictness & Statement Alignment packet / verifier ------------------------------------------


def test_alignment_review_schema_uses_strict_schema_check_vocabulary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from lib import schema_check

    schema_path = SCHEMAS / "alignment_review.schema.json"
    assert schema_path.is_file()
    schema = schema_check.read_schema(schema_path)
    assert schema["$id"] == "https://lcb.local/schemas/alignment_review.schema.json"
    assert schema["properties"]["epistemic_level"] == {"const": "critic_asserted"}
    jsonschema.Draft202012Validator.check_schema(schema)


def test_align_pack_packet_shape_determinism_and_ref_binding(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path / "repo")
    spec_path = tmp_path / "spec.json"
    spec_id = _write_spec(spec_path, _math_spec(narrowed=True))

    first = _invoke(repo, "project", "align-pack", "--spec", spec_path, env={"LCB_CANARY": "SECRET_ONE"})
    second = _invoke(repo, "project", "align-pack", "--spec", spec_path, env={"LCB_CANARY": "SECRET_TWO"})
    assert first == second
    assert "SECRET_ONE" not in json.dumps(first) and "SECRET_TWO" not in json.dumps(second)
    assert first["schema_version"] == "1.0" and first["kind"] == "alignment_packet"
    assert first["spec_id"] == spec_id and HEX64.fullmatch(first["packet_id"])
    assert first["rubric"]["epistemic_level"] == "critic_asserted"
    assert first["ref_context"] is None
    assert [c["id"] for c in first["claims"]] == ["sum", "product"]
    # Advisory prompts are well-structured non-exhaustive hints (test checks shape, not NL heuristic firing).
    assert isinstance(first["advisory_prompts"], list)
    for item in first["advisory_prompts"]:
        assert set(item) == {"claim_id", "kind", "prompt"} and all(isinstance(v, str) and v for v in item.values())

    # Optional `--ref` binds committed snapshot metadata into `packet_id`.
    with_ref = _invoke(repo, "project", "align-pack", "--spec", spec_path, "--ref", "HEAD")
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert with_ref["ref_context"]["commit"] == head
    assert "src/app.py" in with_ref["ref_context"]["files"]
    assert with_ref["packet_id"] != first["packet_id"]

    # Invalid ref fails with exit 2 `invalid_release_ref`.
    bad_ref = _invoke(repo, "project", "align-pack", "--spec", spec_path, "--ref", "does-not-exist", rc=2)
    assert bad_ref["code"] == "invalid_release_ref"

    # 1-byte edit to spec changes both `spec_id` and `packet_id`.
    spec_path.write_bytes(spec_path.read_bytes() + b" ")
    edited = _invoke(repo, "project", "align-pack", "--spec", spec_path)
    assert edited["spec_id"] != first["spec_id"] and edited["packet_id"] != first["packet_id"]


@pytest.mark.parametrize(
    "bad_verdict",
    ["narrowed_domain", "vacuous_witness", "surrogate_risk", "missing_boundary", "unaligned"],
)
def test_non_aligned_verdicts_fail_statement_alignment(tmp_path: Path, bad_verdict: str) -> None:
    repo = _new_repo(tmp_path / "repo")
    spec_path = tmp_path / "spec.json"
    _write_spec(spec_path, _math_spec(narrowed=True))
    packet = _invoke(repo, "project", "align-pack", "--spec", spec_path)
    review_path = tmp_path / "review.json"
    review = _review_payload(
        packet,
        {
            "sum": ("aligned", "Covers negative and zero integer sums.", []),
            "product": (bad_verdict, "Positive-only example narrows signed integer domain.", ["product -3 4 -> -12"]),
        },
    )
    review_path.write_text(json.dumps(review), encoding="utf-8")

    out = _invoke(repo, "project", "align-verify", "--spec", spec_path, "--review", review_path, rc=3)
    assert out["code"] == "statement_alignment_failed"
    failed = out["details"]["failed_claims"]
    assert len(failed) == 1 and failed[0]["claim_id"] == "product" and failed[0]["verdict"] == bad_verdict


def test_fixed_spec_with_aligned_critic_verifies_as_critic_asserted_and_detects_tampering(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path / "repo")
    spec_path = tmp_path / "spec.json"
    spec_id = _write_spec(spec_path, _math_spec(narrowed=False))
    packet = _invoke(repo, "project", "align-pack", "--spec", spec_path)
    review_path = tmp_path / "review.json"
    review = _review_payload(
        packet,
        {
            "sum": ("aligned", "Covers negative and zero signed sums.", []),
            "product": ("aligned", "Covers negative signed product and invalid-op counterexample.", []),
        },
        identity="reviewer-claude",
        model="claude-opus",
    )
    review_path.write_text(json.dumps(review), encoding="utf-8")

    verified = _invoke(repo, "project", "align-verify", "--spec", spec_path, "--review", review_path)
    assert verified["ok"] is True
    assert verified["status"] == "critic_asserted"
    assert verified["epistemic_level"] == "critic_asserted"
    assert verified["critic_identity"] == "reviewer-claude"
    assert verified["critic_identity_provenance"] == "asserted"
    assert verified["critic_model"] == "claude-opus"
    assert verified["spec_id"] == spec_id and verified["packet_id"] == packet["packet_id"]
    assert verified["claims_verified"] == ["sum", "product"]
    assert HEX64.fullmatch(verified["alignment_digest"])

    # Deterministic digest; editing rationale changes digest.
    verified2 = _invoke(repo, "project", "align-verify", "--spec", spec_path, "--review", review_path)
    assert verified2["alignment_digest"] == verified["alignment_digest"]

    # Ref-bound packet requires matching `--ref` on verify.
    ref_packet = _invoke(repo, "project", "align-pack", "--spec", spec_path, "--ref", "HEAD")
    ref_review = tmp_path / "ref_review.json"
    ref_review.write_text(
        json.dumps(_review_payload(ref_packet, {"sum": ("aligned", "ok", []), "product": ("aligned", "ok", [])})),
        encoding="utf-8",
    )
    wrong_ref = _invoke(repo, "project", "align-verify", "--spec", spec_path, "--review", ref_review, rc=3)
    assert wrong_ref["code"] == "packet_id_mismatch"
    ok_ref = _invoke(repo, "project", "align-verify", "--spec", spec_path, "--ref", "HEAD", "--review", ref_review)
    assert ok_ref["epistemic_level"] == "critic_asserted"

    # 1-byte edit to `project_spec.json` invalidates the prior review with exit 3 `spec_id_mismatch`.
    original_bytes = spec_path.read_bytes()
    spec_path.write_bytes(original_bytes + b" ")
    stale = _invoke(repo, "project", "align-verify", "--spec", spec_path, "--review", review_path, rc=3)
    assert stale["code"] == "spec_id_mismatch"

    # Restore spec, flip 1 hex char in `packet_id` -> exit 3 `packet_id_mismatch`.
    spec_path.write_bytes(original_bytes)
    bad_pkt = dict(review, packet_id=("0" if review["packet_id"][0] != "0" else "1") + review["packet_id"][1:])
    bad_pkt_path = tmp_path / "bad_pkt.json"
    bad_pkt_path.write_text(json.dumps(bad_pkt), encoding="utf-8")
    pkt_mismatch = _invoke(repo, "project", "align-verify", "--spec", spec_path, "--review", bad_pkt_path, rc=3)
    assert pkt_mismatch["code"] == "packet_id_mismatch"


@pytest.mark.parametrize("defect", ["omitted_claim", "unknown_claim", "duplicate_claim"])
def test_incomplete_unknown_or_duplicate_claim_coverage_exits_3(tmp_path: Path, defect: str) -> None:
    repo = _new_repo(tmp_path / "repo")
    spec_path = tmp_path / "spec.json"
    _write_spec(spec_path, _math_spec())
    packet = _invoke(repo, "project", "align-pack", "--spec", spec_path)
    rows = [
        {"claim_id": "sum", "verdict": "aligned", "rationale": "ok", "missing_cases": []},
        {"claim_id": "product", "verdict": "aligned", "rationale": "ok", "missing_cases": []},
    ]
    if defect == "omitted_claim":
        rows = rows[:1]
    elif defect == "unknown_claim":
        rows.append({"claim_id": "extra_claim", "verdict": "aligned", "rationale": "ok", "missing_cases": []})
    else:
        rows.append({"claim_id": "sum", "verdict": "aligned", "rationale": "dup", "missing_cases": []})
    review = {
        "schema_version": "1.0",
        "packet_id": packet["packet_id"],
        "spec_id": packet["spec_id"],
        "critic_identity": "critic-1",
        "epistemic_level": "critic_asserted",
        "claims": rows,
    }
    review_path = tmp_path / "review.json"
    review_path.write_text(json.dumps(review), encoding="utf-8")
    out = _invoke(repo, "project", "align-verify", "--spec", spec_path, "--review", review_path, rc=3)
    assert out["code"] == "incomplete_alignment"
    if defect == "omitted_claim":
        assert out["details"]["missing_claims"] == ["product"]
    elif defect == "unknown_claim":
        assert out["details"]["unknown_claims"] == ["extra_claim"]
    else:
        assert out["details"]["duplicate_claims"] == ["sum"]


@pytest.mark.parametrize(
    "bad",
    [
        "malformed_json",
        "extra_top_key",
        "extra_claim_key",
        "duplicate_key",
        "wrong_epistemic_level",
        "unknown_verdict",
        "blank_identity",
        "blank_rationale",
        "symlink_review",
        "utf8_bom",
    ],
)
def test_malformed_or_schema_invalid_review_exits_2(tmp_path: Path, bad: str) -> None:
    repo = _new_repo(tmp_path / "repo")
    spec_path = tmp_path / "spec.json"
    _write_spec(spec_path, _math_spec())
    packet = _invoke(repo, "project", "align-pack", "--spec", spec_path)
    review = _review_payload(packet, {"sum": ("aligned", "ok", []), "product": ("aligned", "ok", [])})
    review_path = tmp_path / "review.json"

    if bad == "malformed_json":
        review_path.write_text("{broken\n", encoding="utf-8")
    elif bad == "extra_top_key":
        review["unexpected"] = True
        review_path.write_text(json.dumps(review), encoding="utf-8")
    elif bad == "extra_claim_key":
        review["claims"][0]["extra"] = 1
        review_path.write_text(json.dumps(review), encoding="utf-8")
    elif bad == "duplicate_key":
        review_path.write_text('{"schema_version":"1.0",' + json.dumps(review)[1:], encoding="utf-8")
    elif bad == "wrong_epistemic_level":
        review["epistemic_level"] = "statement_aligned"
        review_path.write_text(json.dumps(review), encoding="utf-8")
    elif bad == "unknown_verdict":
        review["claims"][0]["verdict"] = "maybe"
        review_path.write_text(json.dumps(review), encoding="utf-8")
    elif bad == "blank_identity":
        review["critic_identity"] = "   "
        review_path.write_text(json.dumps(review), encoding="utf-8")
    elif bad == "blank_rationale":
        review["claims"][0]["rationale"] = "\t\n "
        review_path.write_text(json.dumps(review), encoding="utf-8")
    elif bad == "symlink_review":
        real = tmp_path / "real_review.json"
        real.write_text(json.dumps(review), encoding="utf-8")
        review_path.symlink_to(real)
    else:
        review_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(review).encode("utf-8"))

    out = _invoke(repo, "project", "align-verify", "--spec", spec_path, "--review", review_path, rc=2)
    assert out["code"] == "invalid_alignment_review"

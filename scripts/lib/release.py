"""Final owner-side judgments for a pinned review, with replayable evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import secrets
import tempfile
from pathlib import Path

from . import findings, project
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_POLICY_FAIL,
    LcbError,
    json_emit,
    repo_root,
    run_git,
)

LIB = Path(__file__).resolve().parent
FORMAT = "1.0"
EPISTEMIC_SOURCE_ONLY = "source_inspected_only"
EPISTEMIC_CLEAN_ROOM = "clean_room_replayed"
EPISTEMIC_CRITIC_ASSERTED = "critic_asserted"
_ALIGNMENT_FIELDS = (
    "alignment_digest",
    "packet_id",
    "spec_id",
    "critic_identity",
    "critic_identity_provenance",
    "epistemic_level",
    "claims_verified",
    "critic_model",
)


def _replayed(observation):
    # Only a run that reached the contract cases in the clean room observed them; a missing entrypoint, failed
    # build, changed contract or runner failure observed nothing about the claims.
    return isinstance(observation, dict) and observation.get("status") in ("green", "red")


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _resolve(root, ref):
    proc = run_git(root, ["rev-parse", "--verify", "--end-of-options", ref + "^{commit}"])
    if proc.returncode:
        raise LcbError("Cannot resolve release revision", EXIT_CLI_ERROR, code="invalid_release_ref")
    return proc.stdout.strip()


def _previous(path):
    if path is None:
        return None
    try:
        receipt = findings.decode_review_json(path.read_text(encoding="utf-8"))
        if not isinstance(receipt.get("results"), dict):
            raise ValueError("expected a release receipt with results")
        return receipt
    except (OSError, ValueError, RecursionError) as exc:
        raise LcbError(f"Invalid release receipt: {exc}", EXIT_POLICY_FAIL, code="invalid_release_receipt") from exc


def _comparison(current, previous):
    old, new = previous["results"], current["results"]
    changed = sorted(
        k for k in old.keys() | new.keys() if k not in old or k not in new or not findings._equal(old[k], new[k])
    )
    keys = (
        "schema_version",
        "route",
        "artifact",
        "inputs",
        "checker_sha256",
        "checker_files",
        "observation",
        "coverage",
        "storage_observation",
        "alignment",
    )
    different = [k for k in keys if not findings._equal(previous.get(k), current.get(k))]
    if "epistemic_level" in previous and not findings._equal(
        previous.get("epistemic_level"), current.get("epistemic_level")
    ):
        different.append("epistemic_level")
    if previous.get("status") != "accepted" or previous.get("problems") != []:
        different.append("verdict")
    return {"changed_results": changed, "changed_inputs": different}


def _base(root, sha, *, route="review", checker_files=None, checker_digests=None):
    tree = run_git(root, ["rev-parse", sha + "^{tree}"], check=True).stdout.strip()
    if checker_digests is not None:
        files = dict(checker_digests)
    else:
        checker_files = checker_files or [
            LIB / name for name in ("release.py", "review.py", "review_map.py", "findings.py", "triage.py", "git_ops.py")
        ]
        files = {path.name: _file_digest(path) for path in checker_files}
    return {
        "schema_version": FORMAT,
        "route": route,
        "artifact": {"commit": sha, "tree": tree},
        "checker_sha256": _digest(files),
        "checker_files": files,
        "results": {},
        "problems": [],
    }


def _finish(args, root, report, previous):
    resolved = run_git(root, ["rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}"])
    if resolved.returncode or resolved.stdout.strip() != report["artifact"]["commit"]:
        report["problems"].append("ref_moved")
    if previous is not None:
        comparison = _comparison(report, previous)
        report["receipt_comparison"] = comparison
        if any(comparison.values()):
            report["problems"].append("receipt_mismatch")
    report["problems"] = sorted(set(report["problems"]))
    report["status"] = "partial" if report["problems"] else "accepted"
    json_emit(report, pretty=args.pretty)
    return EXIT_POLICY_FAIL if report["problems"] else 0


def _valid_project_base(root, base, sha):
    if not base or run_git(root, ["merge-base", "--is-ancestor", base, sha]).returncode != 0:
        return False
    base_info = run_git(root, ["rev-list", "--parents", "-n1", base], check=True).stdout.split()
    return len(base_info) == 1


def _project_base_moved(root, base):
    try:
        return project.project_base(root) != base
    except LcbError as exc:
        if exc.code in ("run_changed", "legacy_project_base", "run_ref_error"):
            return True
        raise


def _verify_spec_alignment(spec, spec_id, alignment_path, root, sha):
    from . import alignment

    try:
        return alignment.verify_alignment(spec, spec_id, alignment_path), None, 0
    except LcbError as exc:
        if exc.code == "packet_id_mismatch":
            try:
                return alignment.verify_alignment(spec, spec_id, alignment_path, root=root, ref=sha), None, 0
            except LcbError as ref_exc:
                exc = ref_exc
        if exc.exit_code == EXIT_MISSING_BINARY:
            reason = exc.details.get("reason", exc.code) if isinstance(exc.details, dict) else exc.code
            return None, reason, EXIT_MISSING_BINARY
        if exc.exit_code != EXIT_POLICY_FAIL:
            raise
        return None, exc.code, EXIT_POLICY_FAIL


def _accept_spec(args):
    from . import project_cli, project_spec, schema_check
    from .git_ops import read_argument_file

    root = repo_root(args.repo)
    sha = _resolve(root, args.ref)
    if args.seed is not None:
        raise LcbError("This profile has deterministic cases", EXIT_CLI_ERROR, code="invalid_project_seed")
    alignment_path = getattr(args, "alignment", None)
    previous = None
    if args.receipt:
        raw = read_argument_file(args.receipt, what="release receipt", code="invalid_release_receipt")
        try:
            previous = schema_check.load_json(raw.encode())
            if not isinstance(previous, dict) or not isinstance(previous.get("results"), dict):
                raise ValueError("missing results")
        except ValueError as exc:
            raise LcbError("Invalid release receipt", EXIT_CLI_ERROR, code="invalid_release_receipt") from exc
    try:
        spec, request, approval = project_spec.read(args.spec, approved=True, repo=args.repo, verify_schema_pin=True)
    except LcbError as exc:
        if exc.code != "infrastructure_error" or not isinstance(exc.details, dict) or "reason" not in exc.details:
            raise
        base = project.project_base(root)
        digests, _, missing = project_cli.checker_digests(seed=True)
        report = _base(root, sha, route="project", checker_digests=digests)
        report.update(project_spec.access_report())
        report["inputs"] = {"base": base}
        report["replay"] = ["project", "accept", "--spec", str(args.spec.resolve()), "--ref", sha]
        if alignment_path is not None:
            report["replay"].extend(["--alignment", str(alignment_path.resolve())])
        report["epistemic_level"] = EPISTEMIC_SOURCE_ONLY
        if not _valid_project_base(root, base, sha):
            report["problems"].append("unrelated_project_base")
        report["observation"] = exc.details
        report["problems"].extend([exc.details["reason"], *missing, "incomplete_oracle"])
        if _project_base_moved(root, base):
            report["problems"].append("project_base_moved")
        _finish(args, root, report, previous)
        return 5
    base = project.project_base(root)
    digests, _, pin_problems = project_cli.verify_pins(approval["authority_commit"], seed=True, profile=spec["profile"],
                                version=spec["version"])
    report = _base(root, sha, route="project", checker_digests=digests)
    report.update(project_spec.access_report())
    report["approval_evidence"] = {k: approval[k] for k in ("tag_object", "authority_commit")}
    report["inputs"] = {"profile": spec["profile"], "base": base, "approval": project_spec.identity(approval),
                        "spec_id": request["id"]}
    rc = 0
    report["replay"] = ["project", "accept", "--spec", str(args.spec.resolve()), "--ref", sha]
    if alignment_path is not None:
        report["replay"].extend(["--alignment", str(alignment_path.resolve())])
    base_ok = _valid_project_base(root, base, sha)
    if not base_ok:
        report["problems"].append("unrelated_project_base")
    verified_alignment, alignment_problem, alignment_rc = None, None, 0
    if pin_problems:
        rc = 5
        report["observation"] = project_cli.failure("infrastructure_error", pin_problems[0])[0]
        report["problems"].extend(pin_problems)
        report["problems"].append("incomplete_oracle")
    else:
        if alignment_path is not None:
            verified_alignment, alignment_problem, alignment_rc = _verify_spec_alignment(
                spec, request["id"], alignment_path, root, sha
            )
            if alignment_rc == EXIT_MISSING_BINARY:
                rc = 5
                report["observation"] = project_cli.failure("infrastructure_error", alignment_problem)[0]
                report["problems"].extend([alignment_problem, "incomplete_oracle"])
        # F4: only regenerate and compare seed files against a proven root project base; a
        # non-root or non-ancestor base keeps the fail-closed partial receipt without enumerating.
        if base_ok:
            from . import project_seed

            for name, contents in project_seed.files(spec, approval).items():
                if name == spec["entrypoint"]:
                    continue
                oid = run_git(root, ["hash-object", "--stdin"], stdin=contents, check=True).stdout.strip()
                expected = f"100644 blob {oid}\t{name}\n"
                for rev in (base, sha):
                    if run_git(root, ["ls-tree", rev, "--", name], check=True).stdout != expected:
                        report["problems"].append("protected_input_changed:" + name)
                        break
    if not report["problems"]:
        verified = {}
        observed, rc = project_cli.check(root, sha, spec, approval, seed=True, checker_hashes=verified)
        if verified:
            report["checker_files"] = verified
            report["checker_sha256"] = _digest(verified)
        report["observation"] = observed
        if observed["status"] != "green":
            report["problems"].append(observed.get("reason", "behavior_mismatch"))
        for claim, check in zip(spec["claims"], observed["checks"], strict=False):
            report["results"][claim["id"]] = {
                "requirement_sha256": _digest(claim), "evidence_sha256": _digest(check),
                "outcome": "passed" if check["passed"] else "failed",
            }
        if set(report["results"]) != {c["id"] for c in spec["claims"]}:
            report["problems"].append("incomplete_oracle")
    if _project_base_moved(root, base):
        report["problems"].append("project_base_moved")
    replayed = _replayed(report.get("observation"))
    report["epistemic_level"] = EPISTEMIC_CLEAN_ROOM if replayed else EPISTEMIC_SOURCE_ONLY
    if alignment_problem is not None and alignment_rc != EXIT_MISSING_BINARY:
        report["problems"].append(alignment_problem)
    elif verified_alignment is not None:
        report["inputs"]["alignment_digest"] = verified_alignment["alignment_digest"]
        report["alignment"] = {k: verified_alignment[k] for k in _ALIGNMENT_FIELDS if k in verified_alignment}
        if replayed and not report["problems"]:
            report["epistemic_level"] = EPISTEMIC_CRITIC_ASSERTED
    verdict = _finish(args, root, report, previous)
    return 5 if rc == 5 else verdict


def _accept(args):
    if getattr(args, "spec", None):
        return _accept_spec(args)
    if getattr(args, "alignment", None) is not None:
        raise LcbError("Statement alignment requires --spec", EXIT_CLI_ERROR, code="invalid_alignment_review")
    root = repo_root(args.repo)
    sha = _resolve(root, args.ref)
    previous = _previous(args.receipt)
    seed = args.seed
    if seed is None and previous is not None:
        seed = previous.get("seed")
        if not isinstance(seed, str) or not seed:
            raise LcbError("Receipt lacks replay seed", EXIT_POLICY_FAIL, code="invalid_release_receipt")
    seed = seed or secrets.token_hex(6)
    contract = project._requirements(args.brief)
    report, code = project_verdict(root, sha, contract, seed)
    if args.brief:
        report["replay"] += ["--brief", str(args.brief.resolve())]
    finish = _finish(args, root, report, previous)
    return code or finish


def project_verdict(root, sha, contract, seed):
    observer = project.RESOURCES / "observer.py"
    storage = project.storage_format(contract)
    checkers = [LIB / name for name in ("release.py", "project.py", "findings.py", "git_ops.py")] + [observer]
    reader = project.RESOURCES / "storage_reader.py"
    if storage:
        checkers.append(reader)
    report = _base(root, sha, route="project", checker_files=checkers)
    report["inputs"] = {
        "requirements_sha256": contract["requirements_version"],
        "policy_sha256": _digest(project.POLICY),
        "profile": project.PROFILE,
    }
    report["seed"] = seed
    report["replay"] = ["project", "accept", "--ref", sha, "--seed", seed]
    report["handoff"] = {
        "build": contract["build_argv"],
        "import": ["python3", "records.py", "--store", "STORE", "import", "INPUT.jsonl"],
        "list": ["python3", "records.py", "--store", "STORE", "list"],
        "rollback": "Use the previous release checkout with a copy of its matching store backup.",
    }
    cases = project._examples(seed, recovery=True)
    if not project.REQUIREMENTS or cases.keys() != project.REQUIREMENTS.keys() or not all(cases.values()):
        report["problems"].append("empty_or_incomplete_oracle")
        report["epistemic_level"] = EPISTEMIC_SOURCE_ONLY
        report["status"] = "partial"
        return report, EXIT_POLICY_FAIL
    observed, rc = project._check(root, sha, contract, seed, cases=cases)
    report["observation"] = observed
    report["epistemic_level"] = EPISTEMIC_CLEAN_ROOM if _replayed(observed) else EPISTEMIC_SOURCE_ONLY
    if observed["status"] != "green" or observed.get("build") != {"passed": True}:
        report["problems"].append(observed["reason"])
    for check in observed["checks"]:
        key = check["id"]
        if key not in cases or key in report["results"]:
            report["problems"].append("unexpected_result:" + key)
            continue
        evidence = check["evidence"]
        if check["passed"] is not True or len(evidence) != len(cases[key]):
            report["problems"].append("unproven:" + key)
        report["results"][key] = {
            "requirement_sha256": _digest([project.REQUIREMENTS[key], cases[key]]),
            "evidence_sha256": _digest(check),
            "outcome": "passed" if check["passed"] else "failed",
        }
    report["problems"].extend("missing_result:" + k for k in cases.keys() - report["results"].keys())
    if storage:
        report["inputs"]["storage_format"] = storage
        rows = [{"id": "a-" + seed, "value": "Алма"}, {"id": "z-" + seed, "value": "é"}]
        with tempfile.TemporaryDirectory(prefix="lcb-storage-") as temp:
            source = Path(temp)
            reason = findings._copy_snapshot(root, sha, source)
            observation = (
                {"error": reason}
                if reason
                else findings._isolated(
                    source,
                    ["/usr/bin/python3", "-I", "-S", "-B", "/reviewer.py"],
                    15,
                    reviewer=reader,
                    request={"format": storage, "records": list(reversed(rows))},
                )
            )
        passed = observation.get("output") == {"rows": rows}
        report["storage_observation"] = observation
        report["results"]["storage_format"] = {
            "requirement_sha256": _digest([storage, rows]),
            "evidence_sha256": _digest(observation),
            "outcome": "passed" if passed else "failed",
        }
        if not passed:
            report["problems"].append("unproven:storage_format")
    report["status"] = "partial" if rc or report["problems"] else "accepted"
    return report, rc or (EXIT_POLICY_FAIL if report["problems"] else 0)


def _review_report(args):
    root = repo_root(args.repo)
    sha = _resolve(root, args.ref)
    previous = _previous(args.receipt)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise LcbError("Expected a positive finite timeout", EXIT_CLI_ERROR, code="invalid_review_options")
    report = _base(root, sha)
    response = args.response
    review_input = response or args.reviewer
    report["replay"] = [
        "review",
        "report",
        "--ref",
        sha,
        "--contract",
        str(args.contract.resolve()),
        "--response" if response else "--reviewer",
        str(review_input.resolve()),
        "--timeout",
        str(args.timeout),
    ]
    if any(path.resolve().is_relative_to(root) for path in (review_input, args.contract)):
        report["inputs"] = {}
        report["epistemic_level"] = EPISTEMIC_SOURCE_ONLY
        report["problems"].append("owner_inputs_inside_candidate")
        return _finish(args, root, report, previous)
    try:
        contract = findings._contract(args.contract)
    except LcbError as exc:
        report["inputs"] = {}
        report["epistemic_level"] = EPISTEMIC_SOURCE_ONLY
        report["problems"].append(exc.code)
        return _finish(args, root, report, previous)
    with tempfile.TemporaryDirectory(prefix="lcb-final-review-") as tmp:
        dest = Path(tmp)
        # Pin the map and the reviewer to one attempt. Its recorded hash is taken from the copy actually run.
        pinned = argparse.Namespace(**(vars(args) | {"ref": sha}))
        checked = findings._report(pinned, root, dest, contract, response=response, review_json=True)
        reviewer = json.loads((dest / "reviewer.json").read_bytes())
        snapshot = json.loads((dest / "snapshot.json").read_bytes())
    report["inputs"] = {"contract_sha256": _digest(contract)}
    if response:
        report["inputs"]["response_sha256"] = reviewer.get("response_sha256")
    else:
        report["inputs"]["reviewer_sha256"] = reviewer["adapter_sha256"]
    examined = {
        citation["path"]
        for finding in checked["findings"]
        for case in finding["cases"]
        if case["status"] in ("guarded", "defect")
        for support in case["support"]
        for citation in support["citations"]
    }
    report["coverage"] = {
        "areas": snapshot["areas"],
        "cited": sorted(examined),
        "remaining": snapshot["remaining"],
        "without_final_evidence": sorted(a["path"] for a in snapshot["areas"] if a["path"] not in examined),
    }
    if report["coverage"]["remaining"]:
        report["problems"].append("incomplete_coverage")
    report["observation"] = checked
    report["problems"].extend(checked["problems"])
    required = {case["id"]: case for case in contract["cases"]}
    replayed = set()
    for finding in checked["findings"]:
        for case in finding["cases"]:
            key = case["id"]
            if key not in required or key in report["results"]:
                report["problems"].append("unexpected_result:" + key)
                continue
            if case["status"] not in ("guarded", "defect") or not case["support"] or not case["evidence"]:
                report["problems"].append("unproven:" + key)
            # Only an `argv` probe runs in the namespace (`findings._probe`); its evidence then carries the
            # `exit_code` and `output` that only `findings._isolated` records. A `forbid_edge` verdict is read
            # statically from the snapshot's edge trace and has neither.
            if "argv" in required[key] and {"exit_code", "output"} <= case["evidence"].keys():
                replayed.add(key)
            report["results"][key] = {
                "requirement_sha256": _digest(required[key]),
                "evidence_sha256": _digest(case),
                "outcome": case["status"],
            }
    report["problems"].extend("missing_result:" + k for k in required.keys() - report["results"].keys())
    # Coverage completeness is carried by status/problems; the level only says how the case results were obtained.
    # Any reviewer-side error (stale contract, missing reviewer, isolation, timeout, invalid saved review) means the
    # replay was blocked or never ran, and a case decided without an isolated run was not replayed.
    all_proven = (
        set(report["results"]) == set(required)
        and all(r["outcome"] in ("guarded", "defect") for r in report["results"].values())
        and replayed == set(required)
    )
    replay_blocked = "error" in reviewer
    report["epistemic_level"] = (
        EPISTEMIC_CLEAN_ROOM if required and all_proven and not replay_blocked else EPISTEMIC_SOURCE_ONLY
    )
    return _finish(args, root, report, previous)


def register_report(actions):
    command = actions.add_parser("report", help="Issue a final verdict on the owner's review contract")
    command.add_argument("--ref", default="HEAD", help="Revision to verify from a clean snapshot")
    command.add_argument("--receipt", type=Path, help="Compare a previous verdict with a fresh run")
    command.add_argument("--contract", type=Path, required=True)
    source = command.add_mutually_exclusive_group(required=True)
    source.add_argument("--reviewer", type=Path)
    source.add_argument(
        "--response", type=Path, help="Owner-captured JSON envelope with snapshot sha and raw review text"
    )
    command.add_argument("--timeout", type=float, default=30)
    command.set_defaults(func=_review_report)


def register_accept(actions):
    command = actions.add_parser("accept", help="Independently accept a committed records CLI release")
    command.add_argument("--ref", default="HEAD")
    command.add_argument("--receipt", type=Path, help="Recheck a prior receipt")
    command.add_argument("--seed", help="Replay the exact external examples")
    command.add_argument(
        "--alignment",
        type=Path,
        help="Optional critic Statement Alignment review verified against the exact spec_id",
    )
    inputs = command.add_mutually_exclusive_group()
    inputs.add_argument("--spec", type=Path)
    inputs.add_argument("--brief", type=Path, help="Owner brief used at initialization")
    command.set_defaults(func=_accept)

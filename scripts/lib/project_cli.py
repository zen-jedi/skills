"""Run the installed CLI sampler against a pinned Git snapshot."""

import hashlib
import os
import re
import tempfile
from pathlib import Path

from . import findings, project_spec, schema_check
from .git_ops import EXIT_CLI_ERROR, LcbError, json_emit, repo_root, run_git

OBSERVER = project_spec.INSTALL / "profiles/cli-json-v1/observer.py"
ALIGNMENT_SCHEMA = project_spec.INSTALL / "schemas/alignment_review.schema.json"
LAUNCH = "import runpy,sys; sys.argv.pop(0); sys.path.insert(0, '/snapshot'); runpy.run_path(sys.argv[0], run_name='__main__')"
_HEX64 = re.compile(r"[0-9a-f]{64}")


def checker_paths(seed=False):
    names = ["release", "project", "project_cli", "project_spec", "schema_check", "findings", "git_ops",
             "approval", "policy", "sandbox", "alignment"]
    if seed:
        names.append("project_seed")
    return [Path(__file__).with_name(name + ".py") for name in names] + [OBSERVER, project_spec.SCHEMA,
                                                                         ALIGNMENT_SCHEMA]


def _valid_pins(pins, seed):
    # Closed key set bounded by {p.name for p in checker_paths(seed=True)}; it grows only when a unit adds a file
    # to checker_paths and the owner commits the new pin. Every key the operation hashes must be pinned.
    allowed = {path.name for path in checker_paths(seed=True)}
    required = {path.name for path in checker_paths(seed)}
    return (
        isinstance(pins, dict)
        and required <= set(pins) <= allowed
        and all(isinstance(value, str) and _HEX64.fullmatch(value) for value in pins.values())
    )


def checker_digests(seed=False):
    digests, source, missing = {}, None, []
    for path in checker_paths(seed):
        try:
            content = path.read_bytes()
        except OSError:
            missing.append("missing_checker:" + path.name)
            continue
        digests[path.name] = hashlib.sha256(content).hexdigest()
        if path == OBSERVER:
            source = content
    return digests, source, missing


def verify_pins(revision, seed=False):
    obj = run_git(project_spec.AUTHORITY, ["cat-file", "blob", f"{revision}:observer-pins.json"], binary_output=True)
    try:
        pins = schema_check.load_json(obj.stdout) if not obj.returncode else None
    except (ValueError, RecursionError):
        pins = None
    valid = _valid_pins(pins, seed)
    digests, source, problems = checker_digests(seed)
    if not valid:
        problems.insert(0, "observer_pin_mismatch")
    else:
        for path in checker_paths(seed):
            if path.name in digests and pins.get(path.name) != digests[path.name]:
                problems.append("observer_pin_mismatch")
    return digests, source, list(dict.fromkeys(problems))


def sampler(revision, seed):
    digests, source, problems = verify_pins(revision, seed)
    if problems:
        raise ValueError(problems[0])
    implementation = {}
    try:
        exec(compile(source, str(OBSERVER), "exec"), implementation)
        return implementation["observe"], digests
    except (Exception, SystemExit) as exc:  # Loading a provisioned observer is a plugin boundary.
        raise ValueError("observer_unavailable") from exc


def failure(status, reason):
    return {"status": status, "reason": reason, "checks": []}, 5 if status == "infrastructure_error" else 3


def run_sample(observe, namespace, state, arguments):
    try:
        sample = observe(namespace, state, arguments)
    except (Exception, SystemExit):  # An observer failure supplies no evidence about the subject.
        return {"error": "invalid_observation"}
    if isinstance(sample, dict):
        if sample.get("error") in ("timeout", "runner_unavailable", "isolation_unavailable", "output_limit", "abnormal_exit"):
            return {"error": sample["error"]}
        # Only an exit and stdout bytes, never an unknown failure reason, count as an observation.
        if ("error" not in sample and type(sample.get("exit")) is int and 0 <= sample["exit"] <= 125
                and isinstance(sample.get("raw"), bytes)):
            return {"exit": sample["exit"], "raw": bytes(sample["raw"])}
    return {"error": "invalid_observation"}


def observation(sample):
    raw = sample["raw"]
    if raw == b"":
        return {"exit": sample["exit"], "expect": "empty", "value": None}
    try:
        value = schema_check.load_json(raw)
    except (ValueError, RecursionError):
        return {"exit": sample["exit"], "invalid_json_sha256": hashlib.sha256(raw).hexdigest()}
    return {"exit": sample["exit"], "expect": "json", "value": value}


def check(root, sha, spec, approval, *, seed=False, checker_hashes=None):
    try:
        observe, digests = sampler(approval["authority_commit"], seed)
        if checker_hashes is not None:
            checker_hashes.update(digests)
    except ValueError as exc:
        return failure("infrastructure_error", str(exc))
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        reason = findings._copy_snapshot(root, sha, source)
        if reason:
            return failure("invalid_artifact", reason)
        name = spec["entrypoint"]
        if not (source / name).is_file() or (source / name).is_symlink():
            return failure("invalid_artifact", "missing_entrypoint")
        if not findings._namespace_works(source, 5):
            return failure("infrastructure_error", "isolation_unavailable")
        if not os.access("/usr/bin/python3", os.X_OK):
            return failure("infrastructure_error", "runner_unavailable")
        namespace = findings._bwrap_command(source)
        entry = "/snapshot/" + name
        build = ("from pathlib import Path\n"
                 "for path in Path('/snapshot').rglob('*.py'):\n"
                 " if path.is_file() and not path.is_symlink(): compile(path.read_bytes(), str(path), 'exec')")
        with tempfile.TemporaryDirectory() as state:
            built = run_sample(observe, namespace, state, ["-c", build])
        if "error" in built:
            return failure("infrastructure_error", built["error"])
        if built["exit"]:
            return failure("invalid_artifact", "build_failed")
        checks = []
        for claim in spec["claims"]:
            check_row = {"id": claim["id"]}
            for kind in ("positive", "counterexample"):
                rows = []
                with tempfile.TemporaryDirectory() as state:
                    for step in claim[kind]:
                        actual = run_sample(observe, namespace, state, ["-c", LAUNCH, entry, *step["argv"]])
                        if "error" in actual:
                            return failure("infrastructure_error", actual["error"])
                        actual = observation(actual)
                        expected = {k: step[k] for k in ("exit", "expect", "value")}
                        rows.append({"passed": findings._equal(actual, expected), "observed": actual})
                check_row[kind] = rows
            check_row["passed"] = all(row["passed"] for k in ("positive", "counterexample") for row in check_row[k])
            checks.append(check_row)
        green = all(row["passed"] for row in checks)
        return {"status": "green" if green else "red", "checks": checks, "commit": sha}, 0 if green else 3


def handle_check(args):
    from .release import _resolve

    root = repo_root(args.repo)
    if getattr(args, "seed", None) is not None:
        raise LcbError("This profile has deterministic cases", EXIT_CLI_ERROR, code="invalid_project_seed")
    try:
        spec, _, approval = project_spec.read(args.spec, approved=True, repo=args.repo, verify_schema_pin=True)
    except LcbError as exc:
        if exc.code == "infrastructure_error" and isinstance(exc.details, dict) and "status" in exc.details:
            json_emit({**exc.details, **project_spec.access_report()}, pretty=args.pretty)
            return exc.exit_code
        raise
    report, rc = check(root, _resolve(root, args.ref), spec, approval)
    json_emit({**report, **project_spec.access_report()}, pretty=args.pretty)
    return rc

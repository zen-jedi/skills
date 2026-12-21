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
CLI_PROFILE = "cli-json-v1"
# Service profiles run a pinned in-namespace driver (`profiles/<id>/driver.py`) that their observer launches.
SERVICE_PROFILES = ("http-sqlite-v1", "queue-worker-v1", "python-library-v1", "browser-static-v1")
KNOWN_PROFILES = (CLI_PROFILE, *SERVICE_PROFILES)
DRIVER = "/profile/driver.py"
# The ONE shared engine contract rides NEXT TO the pinned driver inside the namespace: the driver
# resolves it by looking beside its own `__file__`, so the in-namespace bind destination must be
# the driver's own directory — never a separate tree the driver would never find.
CONTRACT_MOUNT = "/profile/engine_contract.py"
DEFAULT_SPEC_VERSION = "2.0"
# browser-static-v1 additionally pins a loopback page server and runs a trusted pinned engine.
BROWSER_PROFILE = "browser-static-v1"
BROWSER_FILES = ("observer.py", "driver.py", "serve.py", "engine_contract.py")


def pins_file(profile=CLI_PROFILE, version=DEFAULT_SPEC_VERSION):
    # cli-json-v1 keeps its P9/P11.U0 file; every other profile has its own closed key set in its own file, so
    # basenames such as observer.py never collide and adding a profile never changes the cli-json-v1 set.
    # Spec version 2.1 is separately namespaced per (version, profile): its pin file holds only the 2.1 schema
    # key, so one committed authority can serve 2.0 and 2.1 specs of the same profile at the same time.
    name = "observer-pins.json" if profile == CLI_PROFILE else f"observer-pins.{profile}.json"
    return name if version == DEFAULT_SPEC_VERSION else f"{name.removesuffix('.json')}.v{version}.json"


def schema_path(version=DEFAULT_SPEC_VERSION):
    """The trusted schema file a spec of `version` is validated against (see `project_spec.schema_for`)."""
    return project_spec.SCHEMA_FILES[version]


def checker_paths(seed=False, profile=CLI_PROFILE, version=DEFAULT_SPEC_VERSION):
    names = ["release", "project", "project_cli", "project_spec", "schema_check", "findings", "git_ops",
             "approval", "policy", "sandbox", "alignment"]
    if seed:
        names.append("project_seed")
    if profile == CLI_PROFILE:
        observers = [OBSERVER]
    elif profile in SERVICE_PROFILES:
        base = project_spec.INSTALL / "profiles" / profile
        profile_files = BROWSER_FILES if profile == BROWSER_PROFILE else ("observer.py", "driver.py")
        observers = [base / name for name in profile_files]
    else:
        raise ValueError("unknown_profile")
    return [Path(__file__).with_name(name + ".py") for name in names] + observers + [schema_path(version),
                                                                                    ALIGNMENT_SCHEMA]


def _valid_pins(pins, seed, profile=CLI_PROFILE, version=DEFAULT_SPEC_VERSION):
    # Closed key set bounded by this (version, profile) pin file's own checker_paths; it grows only when a unit
    # adds a file to checker_paths and the owner commits the new pin. Every key the operation hashes is pinned,
    # and a file named for one version never satisfies another version's key set.
    allowed = {path.name for path in checker_paths(True, profile, version)}
    required = {path.name for path in checker_paths(seed, profile, version)}
    return (
        isinstance(pins, dict)
        and required <= set(pins) <= allowed
        and all(isinstance(value, str) and _HEX64.fullmatch(value) for value in pins.values())
    )


def checker_digests(seed=False, profile=CLI_PROFILE, contents=None, version=DEFAULT_SPEC_VERSION):
    digests, source, missing = {}, None, []
    for path in checker_paths(seed, profile, version):
        try:
            content = path.read_bytes()
        except OSError:
            missing.append("missing_checker:" + path.name)
            continue
        digests[path.name] = hashlib.sha256(content).hexdigest()
        if contents is not None:
            contents[path.name] = content
        if path.name == "observer.py":
            source = content
    return digests, source, missing


def verify_pins(revision, seed=False, profile=CLI_PROFILE, contents=None, version=DEFAULT_SPEC_VERSION):
    obj = run_git(project_spec.AUTHORITY,
                  ["cat-file", "blob", f"{revision}:{pins_file(profile, version)}"], binary_output=True)
    try:
        pins = schema_check.load_json(obj.stdout) if not obj.returncode else None
    except (ValueError, RecursionError):
        pins = None
    valid = _valid_pins(pins, seed, profile, version)
    digests, source, problems = checker_digests(seed, profile, contents, version)
    if not valid:
        problems.insert(0, "observer_pin_mismatch")
    else:
        for path in checker_paths(seed, profile, version):
            if path.name in digests and pins.get(path.name) != digests[path.name]:
                problems.append("observer_pin_mismatch")
    return digests, source, list(dict.fromkeys(problems))


def sampler(revision, seed, profile=CLI_PROFILE, contents=None, version=DEFAULT_SPEC_VERSION):
    digests, source, problems = verify_pins(revision, seed, profile, contents, version)
    if problems:
        raise ValueError(problems[0])
    implementation = {}
    try:
        name = str(OBSERVER) if profile == CLI_PROFILE else f"profiles/{profile}/observer.py"
        exec(compile(source, name, "exec"), implementation)
        if profile == BROWSER_PROFILE:
            # The engine contract (engine_spec/verify_engine) ships with the pinned observer bytes.
            implementation["engine_spec"] = getattr(implementation.get("__module__", None), "engine_spec", None)
        return implementation["observe"], digests
    except (Exception, SystemExit) as exc:  # Loading a provisioned observer is a plugin boundary.
        raise ValueError("observer_unavailable") from exc


def failure(status, reason):
    return {"status": status, "reason": reason, "checks": []}, 5 if status == "infrastructure_error" else 3


def _browser_engine(contents):
    """Resolve and identity-verify the trusted pinned engine via the pinned observer bytes, or None.

    The observer source (already pinned by `verify_pins`) is executed in a scratch namespace to expose
    `engine_spec`/`engine_resources`/`verify_engine`. The engine must come from the trusted installation
    config (`/etc/lcb/browser-engine.json`) with the full published trust contract enforced before any
    execution (absolute non-symlink root-owned root-only-writable regular files and path components,
    a supported official layout, digest match), its bounded read-only resource allowlist must verify,
    and it must report a Chromium-family version. Any failure is the typed unavailable.
    """
    implementation = {"CONTRACT_SOURCE": contents.get("engine_contract.py")}
    try:
        # No __file__ and no cwd are involved: the observer loads the ONE contract from the same
        # authenticated pinned bytes (CONTRACT_SOURCE), never a lookup relative to the working
        # directory — the contract verifies the engine with the same trust boundary as the profile.
        exec(compile(contents["observer.py"], "profiles/browser-static-v1/observer.py", "exec"), implementation)
        spec, reason = implementation["engine_spec"]()
    except (Exception, SystemExit, KeyError, ValueError):
        return None
    if not spec:
        return None
    resources, reason = implementation["engine_resources"](spec)
    if resources is None:
        return None
    identity = implementation["verify_engine"](spec)
    return {**spec, "resources": resources, "identity": identity} if identity else None


def _resource_relative(resource, root):
    """The resource's layout under /engine relative to the engine's own installation directory,
    preserving its subdirectory structure (e.g. locales/en-US.pak), never a parent directory."""
    return Path(resource).relative_to(root).as_posix()


ENGINE_MOUNT = "/engine/chrome"
# A Chromium-family engine resolves its read-only resource files (*.pak, icudtl.dat, V8 snapshots)
# relative to its own executable directory. Instead of binding the installation directory (or any
# wider host directory), the observer binds only the hash-verified executable plus the named,
# individually trust-checked resource files from the supported root-owned official layout into a
# dedicated read-only /engine tree. No parent directory of the installation is ever bound, nothing
# is writable inside the namespace, and no privilege is added.
ENGINE_TREE_MOUNT = "/engine"
SERVE_MOUNT = "/serve.py"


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
    return _sample_claims(root, sha, spec, approval, spec["claims"], seed=seed, checker_hashes=checker_hashes)


def _sample_claims(root, sha, spec, approval, claims, *, seed=False, checker_hashes=None):
    profile, version, contents = spec["profile"], spec["version"], {}
    try:
        observe, digests = sampler(approval["authority_commit"], seed, profile, contents, version)
        if checker_hashes is not None:
            checker_hashes.update(digests)
    except ValueError as exc:
        return failure("infrastructure_error", str(exc))
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as aux:
        source = Path(tmp)
        reason = findings._copy_snapshot(root, sha, source)
        if reason:
            return failure("invalid_artifact", reason)
        name = spec["entrypoint"]
        if not (source / name).is_file() or (source / name).is_symlink():
            return failure("invalid_artifact", "missing_entrypoint")
        if not findings._namespace_works(source, 5):
            return failure("infrastructure_error", "isolation_unavailable")
        from . import isolation

        isolation.assert_supported_role("profile observer")
        if not os.access("/usr/bin/python3", os.X_OK):
            return failure("infrastructure_error", "runner_unavailable")
        namespace = findings._bwrap_command(source)
        entry = "/snapshot/" + name
        if profile != CLI_PROFILE:
            # Bind the driver bytes that were just pinned, never a later read of the installed file.
            (Path(aux) / "driver.py").write_bytes(contents["driver.py"])
            namespace = [*namespace, "--ro-bind", str(Path(aux) / "driver.py"), DRIVER]
        if profile == BROWSER_PROFILE:
            # A real headless engine is a deployment prerequisite, not a property of the subject: without a
            # qualified pinned engine the check is typed unavailable infrastructure, never red or green.
            engine = _browser_engine(contents)
            if engine is None:
                return failure("infrastructure_error", "engine_unavailable")
            (Path(aux) / "serve.py").write_bytes(contents["serve.py"])
            # The pinned engine contract is ro-bound NEXT TO the pinned driver (the driver loads it
            # from its own directory) and the driver resolves the trusted in-namespace engine mount
            # through the SAME shared implementation.
            (Path(aux) / "engine_contract.py").write_bytes(contents["engine_contract.py"])
            # The engine's own process sandbox stays on; the dedicated read-only /engine tree holds
            # only the hash-verified binary and its trust-checked resource allowlist, and the page
            # server is bound next to it. Nothing writable, no host parent directory, no privilege.
            root = Path(engine["path"]).parent
            binds = [arg for resource in engine["resources"]
                     for arg in ("--ro-bind", str(resource),
                                 f"{ENGINE_TREE_MOUNT}/{_resource_relative(resource, root)}")]
            namespace = [*namespace, "--ro-bind", str(engine["path"]), ENGINE_MOUNT,
                         *binds, "--ro-bind", str(Path(aux) / "serve.py"), SERVE_MOUNT,
                         "--ro-bind", str(Path(aux) / "engine_contract.py"), CONTRACT_MOUNT]
        if profile == BROWSER_PROFILE:
            build = ("from pathlib import Path\n"
                     "for path in Path('/snapshot').rglob('*.html'):\n"
                     " if path.is_file() and not path.is_symlink():\n"
                     "  data = path.read_bytes()\n"
                     "  assert len(data) <= (1 << 20)\n"
                     "  data.decode('utf-8')")
        else:
            build = ("from pathlib import Path\n"
                     "for path in Path('/snapshot').rglob('*.py'):\n"
                     " if path.is_file() and not path.is_symlink(): compile(path.read_bytes(), str(path), 'exec')")
        with tempfile.TemporaryDirectory() as state:
            built = run_sample(observe, namespace, state, ["-c", build])
        if "error" in built:
            return failure("infrastructure_error", built["error"])
        if built["exit"]:
            return failure("invalid_artifact", "build_failed")
        if not claims:
            return failure("invalid_artifact", "missing_claims")
        checks = []
        for claim in claims:
            check_row = {"id": claim["id"]}
            for kind in ("positive", "counterexample"):
                rows = []
                with tempfile.TemporaryDirectory() as state:
                    for step in claim[kind]:
                        argv = (["-c", LAUNCH, entry] if profile == CLI_PROFILE else [DRIVER, entry]) + step["argv"]
                        actual = run_sample(observe, namespace, state, argv)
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


def observe_changes(args):
    """Informational replay of approved public cases. Never issue a partial acceptance receipt."""
    from .release import _resolve

    root = repo_root(args.repo)
    spec, request, approval = project_spec.read(args.spec, approved=True, repo=root, verify_schema_pin=True)
    old, prior = spec, request
    if args.previous_spec is not None:
        old, prior, _ = project_spec.read(args.previous_spec, approved=False)
    base = _resolve(root, args.base_ref)
    tip = _resolve(root, args.ref)
    delta = run_git(root, ["diff-tree", "--no-commit-id", "--no-renames", "-r", "-z", "--name-only", base, tip],
                    check=True, binary_output=True).stdout
    paths = {os.fsdecode(path) for path in delta.split(b"\0") if path}
    declared = {path for revision in (old, spec) for wave in revision["waves"] for path in wave["paths"]}
    impact = project_spec._impact(old, spec, prior["id"], request["id"], changed_paths=paths)
    selected = {row["wave"] for row in impact["checks"]}
    claims = [claim for claim in spec["claims"] if claim["wave"] in selected]
    report = {
        "informational_only": True, "reuse_permitted": False, "spec_id": request["id"],
        "previous_spec_id": prior["id"], "base_commit": base, "commit": tip,
        "changed_paths": sorted(paths & declared), "undeclared_path_count": len(paths - declared),
        "affected_waves": [row["wave"] for row in impact["checks"]],
        "checks": [], "outcome": "no_affected_claims",
    }
    rc = 0
    if claims:
        # Keep each ordered case intact. Only the approved new spec can supply executable inputs.
        result, rc = _sample_claims(root, tip, spec, approval, claims)
        if result["status"] in ("green", "red"):
            report.update(outcome="matched" if rc == 0 else "mismatch", checks=result["checks"])
            rc = 0  # A mismatch is a completed observation, not an additional gate.
        else:
            report.update(outcome=result["status"], reason=result["reason"])
    json_emit({**report, **project_spec.access_report()}, pretty=args.pretty)
    return rc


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

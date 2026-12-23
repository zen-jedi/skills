"""Validate an agent-drafted CLI specification and the owner's installation-local approval."""

import base64
import binascii
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from . import approval, schema_check
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_POLICY_FAIL,
    LcbError,
    _open_ref_file,
    git_dirs,
    json_emit,
    read_argument_file,
    require_files_ref_storage,
    run_git,
    system_binary,
    without_crash_hook,
)
from .policy import read_policy_at
from .sandbox import require_safe_git_config

CLI_PROFILE = "cli-json-v1"
# Service profiles run a pinned in-namespace driver (`profiles/<id>/driver.py`) that their observer launches.
SERVICE_PROFILES = ("http-sqlite-v1", "queue-worker-v1", "python-library-v1", "browser-static-v1")
KNOWN_PROFILES = (CLI_PROFILE, *SERVICE_PROFILES)

DEFAULT_SPEC_VERSION = "2.0"
INSTALL = Path(__file__).resolve().parents[2]
# Bounded, strict spec-version dispatch: every known version names exactly one trusted schema file, and an
# unknown version is refused before any schema is consulted (no fallback to another version's schema).
SPEC_VERSIONS = ("2.0", "2.1")
SCHEMA = INSTALL / "schemas/project_spec.schema.json"
SCHEMA_FILES = {"2.0": SCHEMA, "2.1": INSTALL / "schemas/project_spec-v2.1.schema.json"}
AUTHORITY = INSTALL / "project-approvals"


def invalid(message):
    return LcbError(message, EXIT_CLI_ERROR, code="invalid_project_spec")


def selector(wave):
    return ["python3", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", f"test_wave_{wave}.py"]


def wave_order(data):
    waves = {wave["id"]: wave for wave in data["waves"]}
    for wave in waves.values():
        paths, deps = wave["paths"], wave["depends_on"]
        if len(paths) > 10 or len(set(paths)) != len(paths):
            raise invalid("A wave needs at most ten distinct implementation paths")
        if len(set(deps)) != len(deps) or not set(deps) <= waves.keys():
            raise invalid("Invalid wave dependencies")
    order = []
    while len(order) < len(waves):
        ready = sorted(key for key, w in waves.items() if key not in order and set(w["depends_on"]) <= set(order))
        if not ready:
            raise invalid("Cyclic wave dependencies")
        order.extend(ready)
    if not any(data["entrypoint"] in wave["paths"] for wave in waves.values()):
        raise invalid("The entrypoint belongs in the declared paths")
    wanted = ".html" if data["profile"] == "browser-static-v1" else ".py"
    for wave in waves.values():
        if any(not path.endswith(wanted) for path in wave["paths"]):
            raise invalid(f"Every wave path of this profile ends in {wanted}")
    return order


def valid_ref(name):
    git = system_binary("git")
    if git is None:
        raise LcbError("Git is required to validate a ref name", EXIT_MISSING_BINARY, code="missing_binary")
    # A fixed environment (no caller's variable at all), so the crash-hook rule stated above
    # `git_ops.CRASH_HOOK_ENV` holds trivially: no crash-hook variable can reach this git child.
    return subprocess.run([git, "check-ref-format", name], cwd="/", env={"LC_ALL": "C"},
                          capture_output=True).returncode == 0


def _schema_error(message, reason):
    return LcbError(
        message,
        EXIT_MISSING_BINARY,
        code="infrastructure_error",
        details={"status": "infrastructure_error", "reason": reason, "checks": []},
    )


def schema_for(version):
    """The one trusted schema file for `version`; an unknown version never falls back to another schema."""
    if version not in SCHEMA_FILES:
        raise invalid(f"Unsupported project spec version: {version!r}")
    return SCHEMA_FILES[version]


def _load_schema(schema_path, *, expected_sha=None):
    try:
        raw = schema_path.read_bytes()
    except OSError as exc:
        raise _schema_error("Installed project spec schema is unavailable",
                            "missing_checker:" + schema_path.name) from exc
    if expected_sha is not None and hashlib.sha256(raw).hexdigest() != expected_sha:
        raise _schema_error("Installed project spec schema digest does not match pin", "observer_pin_mismatch")
    try:
        schema = schema_check.load_json(raw)
        schema_check.check_schema(schema)
    except (ValueError, RecursionError) as exc:
        raise _schema_error("Installed project spec schema is invalid", "observer_pin_mismatch") from exc
    return schema


def _peek_version(data):
    version = data.get("version") if isinstance(data, dict) else None
    return version if isinstance(version, str) else None


def pins_file(profile=CLI_PROFILE, version=DEFAULT_SPEC_VERSION):
    # cli-json-v1 keeps its P9/P11.U0 file; every other profile has its own closed key set in its own file, so
    # basenames such as observer.py never collide and adding a profile never changes the cli-json-v1 set.
    # Spec version 2.1 is separately namespaced per (version, profile): its pin file holds only the 2.1 schema
    # key, so one committed authority can serve 2.0 and 2.1 specs of the same profile at the same time.
    name = "observer-pins.json" if profile == CLI_PROFILE else f"observer-pins.{profile}.json"
    return name if version == DEFAULT_SPEC_VERSION else f"{name.removesuffix('.json')}.v{version}.json"


def _pin_profile(data):
    profile = data.get("profile") if isinstance(data, dict) else None
    return profile if isinstance(profile, str) and profile in KNOWN_PROFILES else CLI_PROFILE


def validate(data, *, schema=None):
    schema = _load_schema(schema_for(_peek_version(data))) if schema is None else schema
    failure = schema_check.first_failure(data, schema)
    if failure:
        raise invalid(f"{failure[0]}: {failure[2]}")
    tag = data["approval_tag"]
    if tag.startswith("refs/") or not valid_ref(f"refs/tags/{tag}"):
        raise invalid("Invalid Git tag name")
    if "\0" in data["source"]:
        raise invalid("NUL in source")
    claims, waves = data["claims"], data["waves"]
    if len(claims) > 24 or len(waves) > 12:
        raise invalid("Too many claims or waves")
    if len({c["id"] for c in claims}) != len(claims) or len({w["id"] for w in waves}) != len(waves):
        raise invalid("Duplicate claim or wave")
    if any(not item["answer"].strip() or not item["question"].strip() for item in data["decisions"]):
        raise invalid("An owner decision remains open")
    for claim in claims:
        quote = claim["quote"]
        offset = data["source"].find(quote)
        if not quote.strip() or offset < 0 or offset != data["source"].rfind(quote):
            raise invalid("Claim needs a unique exact quotation")
        positive, counter = claim["positive"], claim["counterexample"]
        if [s["argv"] for s in positive] == [s["argv"] for s in counter]:
            raise invalid("Counterexample repeats the positive inputs")
        if not any(s["exit"] == 0 for s in positive):
            raise invalid("Positive case has no successful invocation")
        for case in (positive, counter):
            if len(case) > 12:
                raise invalid("Too many steps")
            for step in case:
                if type(step["exit"]) is not int:
                    raise invalid("Expected an integer exit code")
                if len(step["argv"]) > 16 or any("\0" in arg for arg in step["argv"]):
                    raise invalid("Invalid arguments")
                if step["expect"] == "empty" and step["value"] is not None:
                    raise invalid("An empty stream has no JSON value")
    owners = {c["wave"] for c in claims}
    if owners != {wave["id"] for wave in waves}:
        raise invalid("Every claim needs one declared wave and every wave needs claims")
    wave_order(data)
    return data


def access_report():
    def writable(paths):
        return any(os.access(p, os.W_OK, effective_ids=True) for p in paths)
    authority = [AUTHORITY, AUTHORITY / ".git", AUTHORITY / ".lcb-policy.json", AUTHORITY / "observer-pins.json"]
    if (AUTHORITY / ".git").is_dir() and not (AUTHORITY / ".git").is_symlink():
        authority.extend((AUTHORITY / ".git").rglob("*"))
    installed = (INSTALL / name for name in ("scripts", "profiles", "schemas"))
    return {"authority_writable": writable(authority),
            "installation_writable": writable([INSTALL]) or any(writable([p]) or writable(p.rglob("*")) for p in installed)}


def approval_error(message):
    return LcbError(message, EXIT_POLICY_FAIL, code="approval_invalid")


def dedicated_keys(policy, repo):
    # allowed_signers rows contain a principal, optional restrictions, key type and base64 key.
    blobs = {match[1] for row in (policy or {}).get("approvers", [])
             if (match := re.search(r"(?:^|\s)(?:ssh-|ecdsa-|sk-)\S+\s+([A-Za-z0-9+/]+=*)(?:\s|$)", row))}
    if os.environ.get("SSH_AUTH_SOCK"):
        binary = system_binary("ssh-add")
        try:
            result = subprocess.run([binary, "-L"], text=True, capture_output=True, timeout=5,
                                    env=without_crash_hook(dict(os.environ, LC_ALL="C"))) if binary else None
        except (OSError, subprocess.SubprocessError) as exc:
            raise approval_error("Cannot inspect the inherited SSH agent") from exc
        if result is None or (result.returncode and "no identities" not in result.stdout + result.stderr):
            raise approval_error("Cannot inspect the inherited SSH agent")
        if any(len(line.split()) > 1 and line.split()[1] in blobs for line in result.stdout.splitlines()):
            raise approval_error("An approver key is available in the inherited SSH agent")
    fingerprints = set()
    for blob in blobs:
        try:
            digest = hashlib.sha256(base64.b64decode(blob, validate=True)).digest()
        except (ValueError, binascii.Error) as exc:
            raise approval_error("Malformed approver public key") from exc
        fingerprints.add("SHA256:" + base64.b64encode(digest).decode().rstrip("="))
    for root in {AUTHORITY, repo}:
        if not root.is_dir():
            continue
        for config in run_git(root, ["config", "--get-all", "user.signingkey"]).stdout.splitlines():
            config = config.strip().removeprefix("key::")
            fields = config.split()
            if config in fingerprints or (len(fields) > 1 and fields[1] in blobs):
                raise approval_error("Use a dedicated approval key")
            if not fields or len(fields) > 1 and fields[0].startswith(("ssh-", "ecdsa-", "sk-")):
                continue
            expanded = Path(config).expanduser()
            candidates = [expanded] if expanded.is_absolute() else [Path.cwd() / expanded, root / expanded]
            checked = set()
            for path in candidates:
                resolved = path.resolve()
                if resolved in checked or not path.is_file():
                    continue
                checked.add(resolved)
                binary = system_binary("ssh-keygen")
                if binary is None:
                    raise approval_error("Cannot inspect the configured signing key")
                try:
                    result = subprocess.run([binary, "-lf", str(path), "-E", "sha256"], capture_output=True,
                                            text=True, timeout=5, env=without_crash_hook(dict(os.environ)))
                except (OSError, subprocess.SubprocessError) as exc:
                    raise approval_error("Cannot inspect the configured signing key") from exc
                if result.returncode != 0:
                    raise approval_error(f"ssh-keygen cannot read the configured signing key {path} "
                                         f"(exit {result.returncode})")
                lines = [line.split() for line in result.stdout.splitlines() if line.strip()]
                if not lines or any(len(parts) < 2 for parts in lines):
                    raise approval_error("Cannot inspect the configured signing key")
                if any(parts[1] in fingerprints for parts in lines):
                    raise approval_error("Use a dedicated approval key")


def check_authority_ref(admin, ref):
    # A missing loose ref may be packed. Check every existing component without following filesystem links.
    seen = set()
    while ref not in seen:
        seen.add(ref)
        try:
            with _open_ref_file(admin, Path(ref)) as stream:
                if stream.read(4) != b"ref:":
                    return
                target = stream.readline().strip()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise approval_error("Linked or unreadable authority ref") from exc
        ref = os.fsdecode(target)
        if not ref.startswith("refs/") or "\0" in ref or not valid_ref(ref):
            raise approval_error("Invalid symbolic authority ref")
    raise approval_error("Cyclic symbolic authority ref")


def identity(approval_record):
    return {key: approval_record[key] for key in ("tag", "id", "signer_fingerprint")}


def _authority_head():
    if AUTHORITY.is_symlink() or not (AUTHORITY / ".git").is_dir() or (AUTHORITY / ".git").is_symlink():
        raise LcbError("Missing installation approval repository", EXIT_POLICY_FAIL, code="approval_invalid")
    admin = AUTHORITY / ".git"
    if any((admin / part).is_symlink() for part in ("HEAD", "refs", "refs/heads", "refs/tags", "packed-refs", "objects")):
        raise approval_error("Linked authority storage")
    if not ((admin / "HEAD").is_file() and (admin / "objects").is_dir() and (admin / "refs").is_dir()):
        raise LcbError("Invalid approval repository", EXIT_POLICY_FAIL, code="approval_invalid")
    if git_dirs(AUTHORITY) != (AUTHORITY, admin, admin):
        raise LcbError("Invalid approval repository", EXIT_POLICY_FAIL, code="approval_invalid")
    require_safe_git_config(AUTHORITY)
    require_files_ref_storage(AUTHORITY)
    check_authority_ref(admin, "HEAD")
    revision = run_git(AUTHORITY, ["rev-parse", "--verify", "HEAD^{commit}"]).stdout.strip()
    if not revision:
        raise approval_error("Authority has no provisioning commit")
    return admin, revision


def _pinned_schema_sha(version, profile):
    """The authority's pinned digest of `version`'s schema file, read from `profile`'s own pin file."""
    try:
        _, revision = _authority_head()
    except LcbError:
        return None
    obj = run_git(AUTHORITY, ["cat-file", "blob", f"{revision}:{pins_file(profile, version)}"],
                  binary_output=True)
    if obj.returncode:
        return None
    try:
        pins = schema_check.load_json(obj.stdout)
    except (ValueError, RecursionError):
        return None
    expected = pins.get(SCHEMA_FILES[version].name) if isinstance(pins, dict) else None
    return expected if isinstance(expected, str) and re.fullmatch(r"[0-9a-f]{64}", expected) else None


def read(path, *, approved, repo=None, verify_schema_pin=False):
    raw = read_argument_file(path, what="project spec", code="invalid_project_spec", limit=65536)
    try:
        parsed = schema_check.load_json(raw.encode())
    except (ValueError, RecursionError) as exc:
        raise invalid("Invalid strict JSON document") from exc
    # The version selects the one trusted schema; unknown versions and wrong pins fail without fallback.
    schema_path = schema_for(_peek_version(parsed))
    expected_sha = None
    if verify_schema_pin:
        peeked = _peek_version(parsed)
        expected_sha = _pinned_schema_sha(peeked, _pin_profile(parsed))
    schema = _load_schema(schema_path, expected_sha=expected_sha)
    data = validate(parsed, schema=schema)
    digest = hashlib.sha256(b"lcb-project-spec-v2\0" + raw.encode()).hexdigest()
    request = approval.request_for_id(digest)
    record = None
    if approved:
        admin, revision = _authority_head()
        check_authority_ref(admin, "refs/tags/" + data["approval_tag"])
        policy = read_policy_at(AUTHORITY, revision)
        dedicated_keys(policy, Path(repo).resolve() if repo else AUTHORITY)
        record = approval.verify_approval(AUTHORITY, policy, data["approval_tag"], digest, project=True)
        record["authority_commit"] = revision
    return data, request, record


def example_prompts(spec):
    """Compare inputs from the same fresh state. No guesses about application semantics."""
    seen, prompts = {}, []
    for claim in spec["claims"]:
        cid = claim["id"]
        answers = set()
        for case in ("positive", "counterexample"):
            history = []
            for number, step in enumerate(claim[case], 1):
                history.append(tuple(step["argv"]))
                answer = json.dumps([step["exit"], step["expect"], step["value"]], sort_keys=True, allow_nan=False)
                here = f"{cid}.{case}[{number}]"
                previous, expected = seen.setdefault(tuple(history), (here, answer))
                if expected != answer:
                    prompts.append({
                        "claim_id": cid, "kind": "conflicting_examples",
                        "prompt": f"{previous} and {here} expect different results after identical inputs "
                                  "from a fresh state. Resolve the discrepancy before asking for a signature.",
                    })
                if step["exit"] == 0 and step["expect"] == "json":
                    answers.add(answer)
        if len(answers) == 1:
            prompts.append({
                "claim_id": cid, "kind": "single_result",
                "prompt": "If the result should vary, add another successful input with a different expected "
                          "value. Keep a constant result when the requirement calls for it.",
            })
    return prompts


def spec_check(args):
    data, request, record = read(args.spec, approved=args.require_approval, repo=args.repo)
    json_emit({**access_report(), "version": data["version"], "profile": data["profile"],
               "advisory_prompts": example_prompts(data), "approval_request": request, "approval": record}, pretty=args.pretty)
    return 0


def slice_plan(args):
    spec, _, _ = read(args.spec, approved=True, repo=args.repo)
    waves = {wave["id"]: wave for wave in spec["waves"]}
    tasks = [{"id": key, "depends_on": sorted(waves[key]["depends_on"]), "verify": selector(key)}
             for key in wave_order(spec)]
    json_emit({"goal": spec["source"], "mode": "build", "budget": len(tasks), "tasks": tasks}, pretty=args.pretty)
    return 0


def _changed(left, right):
    # Match the receipt's type-sensitive JSON representation, including nested 1 versus true.
    return json.dumps(left, sort_keys=True, allow_nan=False) != json.dumps(right, sort_keys=True, allow_nan=False)


def _delta(before, after):
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "changed": sorted(key for key in before.keys() & after.keys() if _changed(before[key], after[key])),
    }


def _impact(old, new, old_id, new_id, *, changed_paths=()):
    """Explain declared dependencies only. No authority access, plan generation or receipt reuse."""
    fields = sorted(k for k in old.keys() | new.keys() if _changed(old.get(k), new.get(k)))
    claims = [{c["id"]: c for c in spec["claims"]} for spec in (old, new)]
    waves = [{w["id"]: w for w in spec["waves"]} for spec in (old, new)]
    claim_delta, wave_delta = _delta(*claims), _delta(*waves)
    changed_claims = set().union(*claim_delta.values())
    direct = set().union(*wave_delta.values())
    touched = set(changed_paths)
    for index in waves:
        direct.update(name for name, wave in index.items() if touched.intersection(wave["paths"]))
    # A moved or removed claim also affects its former owner.
    for index in claims:
        direct.update(index[key]["wave"] for key in changed_claims & index.keys())
    if set(fields) - {"claims", "waves", "approval_tag"}:
        direct.update(waves[0].keys() | waves[1].keys())

    # Walk each DAG independently so a path assembled from two revisions cannot invent a dependency.
    affected = set()
    for spec, index in zip((old, new), waves, strict=True):
        dirty = direct & index.keys()
        for name in wave_order(spec):
            if dirty.intersection(index[name]["depends_on"]):
                dirty.add(name)
        affected.update(dirty)
    impacted_claims = {c["id"] for index in claims for c in index.values() if c["wave"] in affected}
    return {
        "informational_only": True,
        "reuse_permitted": False,
        "old_spec_id": old_id,
        "new_spec_id": new_id,
        "changed_fields": fields,
        "claims": claim_delta,
        "waves": wave_delta,
        "affected_claims": sorted(impacted_claims),
        "affected_waves": sorted(affected),
        "checks": [
            {"wave": name, "claim_ids": sorted(c["id"] for c in new["claims"] if c["wave"] == name),
             "verify": selector(name)}
            for name in wave_order(new) if name in affected
        ],
        "stale_evidence": ["approval", "alignment", "project_accept"] if old_id != new_id else [],
    }


def spec_diff(args):
    old, previous, _ = read(args.old, approved=False)
    new, current, _ = read(args.new, approved=False)
    json_emit(_impact(old, new, previous["id"], current["id"]), pretty=args.pretty)
    return 0


def register(actions):
    diff = actions.add_parser("spec-diff", help="Explain changes to two specs without approving or reusing evidence")
    diff.add_argument("--old", type=Path, required=True)
    diff.add_argument("--new", type=Path, required=True)
    diff.set_defaults(func=spec_diff)
    plan = actions.add_parser("slice", help="Compile an approved CLI contract into a manual plan")
    plan.add_argument("--spec", type=Path, required=True)
    plan.set_defaults(func=slice_plan)
    command = actions.add_parser("spec-check", help="Validate a project specification and print its signing request")
    command.add_argument("--spec", type=Path, required=True)
    command.add_argument("--require-approval", action="store_true")
    command.set_defaults(func=spec_check)

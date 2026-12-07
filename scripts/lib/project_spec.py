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
)
from .policy import read_policy_at
from .sandbox import require_safe_git_config

INSTALL = Path(__file__).resolve().parents[2]
SCHEMA = INSTALL / "schemas/project_spec.schema.json"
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
    return order


def valid_ref(name):
    git = system_binary("git")
    if git is None:
        raise LcbError("Git is required to validate a ref name", EXIT_MISSING_BINARY, code="missing_binary")
    return subprocess.run([git, "check-ref-format", name], cwd="/", env={"LC_ALL": "C"},
                          capture_output=True).returncode == 0


def validate(data):
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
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
                                    env=dict(os.environ, LC_ALL="C")) if binary else None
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
            path = root / Path(config).expanduser()
            if path.is_file():
                binary = system_binary("ssh-keygen")
                try:
                    result = subprocess.run([binary, "-lf", str(path), "-E", "sha256"], capture_output=True,
                                            text=True, timeout=5) if binary else None
                except (OSError, subprocess.SubprocessError) as exc:
                    raise approval_error("Cannot inspect the configured signing key") from exc
                if result and not result.returncode and result.stdout.split()[1] in fingerprints:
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


def read(path, *, approved, repo=None):
    raw = read_argument_file(path, what="project spec", code="invalid_project_spec", limit=65536)
    try:
        data = validate(schema_check.load_json(raw.encode()))
    except (ValueError, RecursionError) as exc:
        raise invalid("Invalid strict JSON document") from exc
    digest = hashlib.sha256(b"lcb-project-spec-v2\0" + raw.encode()).hexdigest()
    request = approval.request_for_id(digest)
    record = None
    if approved:
        if AUTHORITY.is_symlink() or not (AUTHORITY / ".git").is_dir() or (AUTHORITY / ".git").is_symlink():
            raise LcbError("Missing installation approval repository", EXIT_POLICY_FAIL, code="approval_invalid")
        admin = AUTHORITY / ".git"
        if any((admin / part).is_symlink() for part in ("HEAD", "refs", "refs/heads", "refs/tags", "packed-refs", "objects")):
            raise approval_error("Linked authority storage")
        require_safe_git_config(AUTHORITY)
        if git_dirs(AUTHORITY) != (AUTHORITY, AUTHORITY / ".git", AUTHORITY / ".git"):
            raise LcbError("Invalid approval repository", EXIT_POLICY_FAIL, code="approval_invalid")
        require_files_ref_storage(AUTHORITY)
        check_authority_ref(admin, "HEAD")
        check_authority_ref(admin, "refs/tags/" + data["approval_tag"])
        revision = run_git(AUTHORITY, ["rev-parse", "--verify", "HEAD^{commit}"]).stdout.strip()
        if not revision:
            raise approval_error("Authority has no provisioning commit")
        policy = read_policy_at(AUTHORITY, revision)
        dedicated_keys(policy, Path(repo).resolve() if repo else AUTHORITY)
        record = approval.verify_approval(AUTHORITY, policy, data["approval_tag"], digest, project=True)
        record["authority_commit"] = revision
    return data, request, record


def spec_check(args):
    data, request, record = read(args.spec, approved=args.require_approval, repo=args.repo)
    json_emit({**access_report(), "profile": data["profile"], "approval_request": request, "approval": record}, pretty=args.pretty)
    return 0


def slice_plan(args):
    spec, _, _ = read(args.spec, approved=True, repo=args.repo)
    waves = {wave["id"]: wave for wave in spec["waves"]}
    tasks = [{"id": key, "depends_on": sorted(waves[key]["depends_on"]), "verify": selector(key)}
             for key in wave_order(spec)]
    json_emit({"goal": spec["source"], "mode": "build", "budget": len(tasks), "tasks": tasks}, pretty=args.pretty)
    return 0


def register(actions):
    plan = actions.add_parser("slice", help="Compile an approved CLI contract into a manual plan")
    plan.add_argument("--spec", type=Path, required=True)
    plan.set_defaults(func=slice_plan)
    command = actions.add_parser("spec-check", help="Validate a project specification and print its signing request")
    command.add_argument("--spec", type=Path, required=True)
    command.add_argument("--require-approval", action="store_true")
    command.set_defaults(func=spec_check)

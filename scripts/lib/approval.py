"""Human approvals: SSH-signed annotated tags `lcb-approve <id>`, verified by git against policy `approvers`."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_POLICY_FAIL,
    GIT_GRAFT_ENV,
    GIT_SAFETY_ARGS,
    LcbError,
    _base_git_env,
    bin_search_path,
    check_commondir,
    git_dirs,
    run_git,
    system_binary,
    without_crash_hook,
)
from .triage import _normalize_rel

APPROVAL_PREFIX = "lcb-approve"
_SSH_SIG_BEGIN = "-----BEGIN SSH SIGNATURE-----"
_OTHER_SIG_BEGINS = ("-----BEGIN PGP SIGNATURE-----", "-----BEGIN PGP MESSAGE-----", "-----BEGIN SIGNED MESSAGE-----")
# Ambient git config or repo redirection from the environment must not change how a signature is checked.
# Stricter than `run_git`: of the caller's `GIT_*` only `_GIT_ENV_KEEP` survives — no `GIT_CONFIG_*` at all
# (not even `GIT_CONFIG_GLOBAL`), no `GIT_INDEX_FILE`, no identity.
_GIT_ENV_KEEP = ("GIT_TRACE", "GIT_CEILING_DIRECTORIES")
_GIT_ENV_DROP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_REPLACE_REF_BASE")


def approval_id(base_ref: str, targets: Iterable[str], stop_criteria: Iterable[str], *, tampered: bool = False) -> str:
    """Request id: the scope's base_ref, its sorted, de-duplicated targets and the sorted stop criteria
    it triggered, so a signature approves exactly the stop the human was shown. `tampered` marks the
    release of a tampered scope, so a tag signed for the original stop cannot release it."""
    payload: list[Any] = [base_ref, sorted({_normalize_rel(t) for t in targets}), sorted(set(stop_criteria))]
    if tampered:
        payload.append("tampered")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(b"lcb-approval-v2\0" + data).hexdigest()


def approval_request(base_ref: str, targets: Iterable[str], stop_criteria: Iterable[str]) -> dict[str, str]:
    return request_for_id(approval_id(base_ref, targets, stop_criteria))


def request_for_id(req_id: str) -> dict[str, str]:
    return {"id": req_id, "message": f"{APPROVAL_PREFIX} {req_id}"}


def _str_list(value: Any) -> list[str] | None:
    return value if isinstance(value, list) and all(isinstance(v, str) for v in value) else None


def scope_request_id(scope: dict[str, Any]) -> str:
    """The id of the request that created `scope` (base_ref, targets, stop criteria); "" when unknown.

    A scope without `stop_criteria_triggered` (written before the field existed) counts as none. A tampered
    scope gets its own id (the `tampered` marker), so releasing it always takes a fresh signature.
    """
    base, targets = scope.get("base_ref"), _str_list(scope.get("targets"))
    criteria = _str_list(scope.get("stop_criteria_triggered", []))
    if not isinstance(base, str) or targets is None or criteria is None:
        return ""
    return approval_id(base, targets, criteria, tampered=bool(scope.get("tampered")))


def ci_approval_id(base_sha: str, entries: dict[str, str]) -> str:
    """CI request id: the base commit and, for each path behind an approvable violation, its tree entry
    at HEAD (`<mode> <object id>`) or `deleted`. Any later edit, deletion or retype changes the id."""
    payload = [base_sha, sorted(entries.items())]
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(b"lcb-ci-approval-v1\0" + data).hexdigest()


def head_entries(root: Path, paths: Iterable[str]) -> dict[str, str]:
    """`{path: "<mode> <object id>" | "deleted"}` for each path in HEAD's tree; git failure fails closed."""
    wanted = sorted({_normalize_rel(p) for p in paths})
    entries = dict.fromkeys(wanted, "deleted")
    if not wanted:
        return entries
    res = run_git(root, ["--literal-pathspecs", "-c", "core.quotePath=false", "ls-tree", "-z", "--full-tree",
                         "HEAD", "--", *wanted])
    if res.returncode != 0:
        raise LcbError(f"git ls-tree failed: {res.stderr.strip()}", EXIT_CLI_ERROR, code="git_error")
    for record in res.stdout.split("\0"):
        meta, sep, rel = record.partition("\t")
        fields = meta.split()
        if sep and len(fields) == 3 and _normalize_rel(rel) in entries:
            entries[_normalize_rel(rel)] = f"{fields[0]} {fields[2]}"
    return entries


def ci_approval_request(base_sha: str, entries: dict[str, str]) -> dict[str, str]:
    return request_for_id(ci_approval_id(base_sha, entries))


def find_ci_approval(
    root: Path, policy: dict[str, Any], expected_id: str
) -> tuple[dict[str, str] | None, list[dict[str, str]]]:
    """The first tag under refs/tags that verifies as `lcb-approve <expected_id>` against `policy`'s
    approvers, plus the tags that carry the id but do not verify (`{"tag", "reason"}`).

    Every candidate is checked on its own, so an invalid tag neither hides nor stands in for a valid one.
    """
    res = run_git(root, ["for-each-ref", "--format=%(objecttype)%00%(refname:strip=2)%00%(contents:subject)",
                         "refs/tags"])
    if res.returncode != 0:
        raise LcbError(f"git for-each-ref failed: {res.stderr.strip()}", EXIT_CLI_ERROR, code="git_error")
    rejected: list[dict[str, str]] = []
    for line in res.stdout.splitlines():
        fields = line.split("\0")
        if len(fields) != 3 or fields[0] != "tag" or expected_id not in fields[2]:
            continue
        try:
            return verify_approval(root, policy, fields[1], expected_id), rejected
        except LcbError as exc:
            rejected.append({"tag": fields[1], "reason": str(exc.details.get("reason", exc.message))})
    return None, rejected


# The only codes a signed `lcb-approve` tag can waive in CI.
CI_APPROVABLE_CODES = frozenset({"protected_path_modified", "policy_modified", "weakened_test"})


def apply_ci_approval(
    root: Path,
    base_sha: str,
    policy: dict[str, Any],
    violations: list[dict[str, Any]],
    out: dict[str, Any],
    uncommitted_paths: Callable[[Path], set[str]],
) -> list[dict[str, Any]]:
    """Drop the approvable violations when a tag signed by a base-policy approver carries this diff's id.

    The id binds `base_sha` and each approvable path's tree entry at HEAD, so another base, a later edit,
    a deletion or a rename of those paths needs a new signature. Approvable paths with uncommitted
    changes are never waived: the signature covers HEAD, not the working tree. Adds `approval_request`,
    and `approval` or `approval_rejected`, to `out`; returns the violations left.
    """
    approvable = [v for v in violations if v["code"] in CI_APPROVABLE_CODES]
    if not approvable:
        return violations
    # A weakened test that moved binds the file it moved to as well.
    paths = sorted({str(v["path"]) for v in approvable} | {v["now_at"]["path"] for v in approvable if v.get("now_at")})
    request = ci_approval_request(base_sha, head_entries(root, paths))
    out["approval_request"] = request
    hint = (f" Or a human listed in the base policy's approvers signs this exact diff: `git tag -s -m "
            f"\"{request['message']}\" lcb-approve/<name>` with an SSH key (gpg.format=ssh), and pushes the tag.")
    for violation in approvable:
        violation["message"] += hint
    found, rejected = find_ci_approval(root, policy, request["id"])
    if rejected:
        out["approval_rejected"] = rejected
    if found is None:
        return violations
    uncommitted = sorted(set(paths) & uncommitted_paths(root))
    if uncommitted:
        out["approval_rejected"] = [*rejected, {"tag": found["tag"], "reason": "approved paths have uncommitted "
                                                f"changes, and the signature covers HEAD only: {uncommitted}"}]
        return violations
    out["approval"] = {**found, "paths": paths}
    return [v for v in violations if v["code"] not in CI_APPROVABLE_CODES]


def _invalid(tag: str, why: str, expected_id: str) -> LcbError:
    return LcbError(
        f"Approval tag {tag!r} is not valid: {why}. Next: a human listed in the policy's approvers runs "
        f"`git tag -s -m \"{APPROVAL_PREFIX} {expected_id}\" <tag>` with an SSH signing key "
        "(gpg.format=ssh), then pass --approval <tag>.",
        EXIT_POLICY_FAIL,
        code="approval_invalid",
        details={"tag": tag, "reason": why, "expected_message": f"{APPROVAL_PREFIX} {expected_id}"},
    )


def _tag_object(root: Path, tag: str, expected_id: str) -> str:
    if not tag or tag.startswith("-") or tag.startswith("refs/"):
        raise _invalid(tag, "give the tag name, not a ref or an option", expected_id)
    if run_git(root, ["check-ref-format", f"refs/tags/{tag}"]).returncode != 0:
        raise _invalid(tag, "not a valid tag name", expected_id)
    sha = run_git(root, ["rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"]).stdout.strip()
    if not sha:
        raise _invalid(tag, "no such tag", expected_id)
    if run_git(root, ["cat-file", "-t", sha]).stdout.strip() != "tag":
        raise _invalid(tag, "not an annotated tag", expected_id)
    return sha


def _check_message(raw: bytes | str, tag: str, expected_id: str) -> None:
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    body = data.partition(b"\n\n")[2]
    first_line = body.split(b"\n", 1)[0]
    if first_line != f"{APPROVAL_PREFIX} {expected_id}".encode():
        shown = first_line[:120].decode("utf-8", errors="replace")
        raise _invalid(tag, f"first message line is {shown!r}, not the current request", expected_id)
    if body.count(_SSH_SIG_BEGIN.encode()) != 1 or any(marker.encode() in body for marker in _OTHER_SIG_BEGINS):
        raise _invalid(tag, "the tag must carry exactly one SSH signature", expected_id)


def _verify_signature(root: Path, sha: str, approvers: list[str], tag: str, expected_id: str) -> str:
    # Binaries that judge a signature come from system directories (`system_binary`), never PATH.
    keygen, git = system_binary("ssh-keygen"), system_binary("git")
    if keygen is None or git is None:
        raise _invalid(tag, f"ssh-keygen and git must be installed in {bin_search_path()}", expected_id)
    lines = [line.strip() for line in approvers if line.strip() and "\n" not in line and "\r" not in line]
    if not lines:
        raise _invalid(tag, "the policy lists no approvers", expected_id)
    # The same allowlisted base as `run_git`, then stricter: only `_GIT_ENV_KEEP` of the caller's `GIT_*`.
    env = without_crash_hook(
        {k: v for k, v in _base_git_env().items() if not k.startswith("GIT_") or k in _GIT_ENV_KEEP}
    )
    dirs = git_dirs(root)  # the same repository lcb's own git calls use; git's own discovery never runs
    if dirs is not None:
        check_commondir(dirs[1], dirs[2])
        env.update(GIT_WORK_TREE=str(dirs[0]), GIT_DIR=str(dirs[1]), GIT_COMMON_DIR=str(dirs[2]))
    env["GIT_NO_LAZY_FETCH"] = "1"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env.update(GIT_GRAFT_ENV)
    with tempfile.TemporaryDirectory(prefix="lcb-approvers-") as tmp:
        signers = Path(tmp) / "allowed_signers"
        signers.write_text("\n".join(lines) + "\n", encoding="utf-8")
        cmd = [
            git, *GIT_SAFETY_ARGS, "-C", str(root),
            "-c", "gpg.format=ssh",
            "-c", f"gpg.ssh.program={keygen}",
            "-c", f"gpg.ssh.allowedSignersFile={signers}",
            "-c", "gpg.minTrustLevel=fully",
            "-c", "gpg.program=false", "-c", "gpg.openpgp.program=false", "-c", "gpg.x509.program=false",
            "verify-tag", "--raw", sha,
        ]
        try:
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, errors="replace", check=False,
                                  timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            raise _invalid(tag, f"git verify-tag could not run ({exc})", expected_id) from exc
    output = proc.stdout + proc.stderr
    if proc.returncode != 0 or 'Good "git" signature for ' not in output:
        detail = output.strip().splitlines()[-1][:200] if output.strip() else f"exit {proc.returncode}"
        raise _invalid(tag, f"signature does not verify against the policy's approvers ({detail})", expected_id)

    match = re.search(r'^Good "git" signature for .+ with \S+ key (SHA256:[A-Za-z0-9+/]+)$', output, re.MULTILINE)
    return match.group(1) if match else ""


def verify_approval(root: Path, policy: dict[str, Any] | None, tag: str, expected_id: str,
                    *, project: bool = False) -> dict[str, str]:
    """Raise `approval_invalid` unless `tag` is an SSH-signed annotated tag by a policy approver whose
    raw first message line is byte-for-byte `lcb-approve <expected_id>` (no surrounding whitespace or
    carriage return). Returns {"tag", "id", "tag_object"}; with `project`, adds `signer_fingerprint`.
    """
    if policy is None:
        raise _invalid(tag, "no committed .lcb-policy.json, so there are no approvers", expected_id)
    if not expected_id:
        raise _invalid(tag, "the scope records no approval request (base_ref, targets, stop criteria)", expected_id)
    sha = _tag_object(root, tag, expected_id)
    raw = run_git(root, ["cat-file", "tag", sha], binary_output=True)
    if raw.returncode != 0:
        raise _invalid(tag, "cannot read the tag object", expected_id)
    _check_message(raw.stdout, tag, expected_id)
    fingerprint = _verify_signature(root, sha, list(policy["approvers"]), tag, expected_id)
    record = {"tag": tag, "id": expected_id, "tag_object": sha}
    if project:
        if not fingerprint:
            raise _invalid(tag, "expected a verified SSH fingerprint", expected_id)
        record["signer_fingerprint"] = fingerprint
    return record


def approved_targets(root: Path, scope: dict[str, Any] | None, policy: dict[str, Any] | None) -> frozenset[str]:
    """Targets the scope's recorded approval covers, re-verified now; empty when absent or no longer valid.

    The signed id binds the scope's base_ref, targets and stop criteria, so editing any of them in
    scope.json voids it, and deleting or moving the tag revokes it.
    """
    record = scope.get("approval") if isinstance(scope, dict) else None
    if policy is None or not isinstance(record, dict) or not isinstance(scope, dict):
        return frozenset()
    tag, targets = record.get("tag"), record.get("targets")
    if not isinstance(tag, str) or not isinstance(targets, list) or targets != scope.get("targets"):
        return frozenset()
    if not targets or not all(isinstance(t, str) and t for t in targets):
        return frozenset()
    request_id = scope_request_id(scope)
    if not request_id:
        return frozenset()
    try:
        verify_approval(root, policy, tag, request_id)
    except LcbError:
        return frozenset()
    return frozenset(_normalize_rel(t) for t in targets)

"""Human approvals: SSH-signed annotated tags `lcb-approve <id>`, verified by git against policy `approvers`."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .git_ops import EXIT_POLICY_FAIL, GIT_SAFETY_ARGS, LcbError, run_git
from .triage import _normalize_rel

APPROVAL_PREFIX = "lcb-approve"
# Binaries that judge a signature come from system directories, never the caller's PATH (a fake
# ssh-keygen or git earlier on PATH could print a good result). Windows keeps the PATH lookup.
_SYSTEM_BIN_PATH = os.pathsep.join(("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin"))
_SSH_SIG_BEGIN = "-----BEGIN SSH SIGNATURE-----"
_OTHER_SIG_BEGINS = ("-----BEGIN PGP SIGNATURE-----", "-----BEGIN PGP MESSAGE-----", "-----BEGIN SIGNED MESSAGE-----")
# Ambient git config or repo redirection from the environment must not change how a signature is checked.
_GIT_ENV_DROP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG")


def approval_id(base_ref: str, targets: Iterable[str]) -> str:
    """Request id: depends only on the scope's base_ref and the sorted, de-duplicated target list."""
    digest = hashlib.sha256(b"lcb-approval-v1\0" + base_ref.encode("utf-8"))
    for target in sorted({_normalize_rel(t) for t in targets}):
        digest.update(b"\0" + target.encode("utf-8"))
    return digest.hexdigest()


def approval_request(base_ref: str, targets: Iterable[str]) -> dict[str, str]:
    req_id = approval_id(base_ref, targets)
    return {"id": req_id, "message": f"{APPROVAL_PREFIX} {req_id}"}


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


def _check_message(raw: str, tag: str, expected_id: str) -> None:
    body = raw.partition("\n\n")[2]
    first_line = body.split("\n", 1)[0].strip()
    if first_line != f"{APPROVAL_PREFIX} {expected_id}":
        raise _invalid(tag, f"first message line is {first_line[:120]!r}, not the current request", expected_id)
    if body.count(_SSH_SIG_BEGIN) != 1 or any(marker in body for marker in _OTHER_SIG_BEGINS):
        raise _invalid(tag, "the tag must carry exactly one SSH signature", expected_id)


def _verify_signature(root: Path, sha: str, approvers: list[str], tag: str, expected_id: str) -> None:
    search = None if os.name == "nt" else _SYSTEM_BIN_PATH
    keygen, git = shutil.which("ssh-keygen", path=search), shutil.which("git", path=search)
    if keygen is None or git is None:
        raise _invalid(tag, f"ssh-keygen and git must be installed in {search or 'PATH'}", expected_id)
    lines = [line.strip() for line in approvers if line.strip() and "\n" not in line and "\r" not in line]
    if not lines:
        raise _invalid(tag, "the policy lists no approvers", expected_id)
    env = {k: v for k, v in os.environ.items() if k not in _GIT_ENV_DROP and not k.startswith("GIT_CONFIG_")}
    env["GIT_NO_LAZY_FETCH"] = "1"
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


def verify_approval(root: Path, policy: dict[str, Any] | None, tag: str, expected_id: str) -> dict[str, str]:
    """Raise `approval_invalid` unless `tag` is an SSH-signed annotated tag by a policy approver whose
    first message line is `lcb-approve <expected_id>`. Returns {"tag", "id", "tag_object"}.
    """
    if policy is None:
        raise _invalid(tag, "no committed .lcb-policy.json, so there are no approvers", expected_id)
    if not expected_id:
        raise _invalid(tag, "the scope records no approval request (base_ref and targets)", expected_id)
    sha = _tag_object(root, tag, expected_id)
    raw = run_git(root, ["cat-file", "tag", sha])
    if raw.returncode != 0:
        raise _invalid(tag, "cannot read the tag object", expected_id)
    _check_message(raw.stdout, tag, expected_id)
    _verify_signature(root, sha, list(policy["approvers"]), tag, expected_id)
    return {"tag": tag, "id": expected_id, "tag_object": sha}


def approved_targets(root: Path, scope: dict[str, Any] | None, policy: dict[str, Any] | None) -> frozenset[str]:
    """Targets the scope's recorded approval covers, re-verified now; empty when absent or no longer valid.

    The signed id binds the scope's base_ref and target list, so editing either in scope.json voids it,
    and deleting or moving the tag revokes it.
    """
    record = scope.get("approval") if isinstance(scope, dict) else None
    if policy is None or not isinstance(record, dict):
        return frozenset()
    tag, targets, base = record.get("tag"), record.get("targets"), scope.get("base_ref") if scope else None
    if not isinstance(tag, str) or not isinstance(base, str) or not isinstance(targets, list):
        return frozenset()
    if not targets or not all(isinstance(t, str) and t for t in targets):
        return frozenset()
    try:
        verify_approval(root, policy, tag, approval_id(base, targets))
    except LcbError:
        return frozenset()
    return frozenset(_normalize_rel(t) for t in targets)

"""Read-only operator deployment qualification (F6, Phase 12/13 draft `docs/drafts/phase-12-13.md`).

Verifies *observable* identities, permissions and committed authority pins for the three
deployment zones of an lcb installation — the controller/install, the approval authority
(project-approvals plus its observer-pins git directory), and the workspace repository —
and reports an explicit per-zone state. It never provisions accounts, changes ownership or
modes, or runs any system service; it only reads filesystem metadata (``stat``,
``os.access``) and runs read-only ``git`` calls in the authority through the trusted P9
APIs. It never reads or emits secrets (no key material, no policy `approvers` rows).

Role-specific semantics (a zone's writability means different things per role):

- The **controller install** and the **approval authority** are the zones an executor
  must *not* be able to write. Their state comes from the exact set
  ``verified | same_account | chmod_only | cannot_inspect``:

  - ``verified`` — the zone root exists, is not writable by the effective account, and
    every observed path is owned by a kernel-observed ``st_uid`` distinct from this
    process's euid: positive, measurable ownership evidence of a separate account.
  - ``same_account`` — the zone is writable by the current effective account (Phase 9's
    ``authority_writable``/``installation_writable`` observation, now per zone): the
    deployment is not isolated and this command says so, never green.
  - ``chmod_only`` — the zone is not writable by us but its observed ownership is not
    distinct from ours (e.g. a ``chmod`` away): writability alone is *not* isolation
    evidence, so this is an honest unknown, never a pass.
  - ``cannot_inspect`` — a zone path is missing or its metadata could not be observed.

- The **workspace** is the executor's own working area and *may* be writable by the
  executor; only sharing an account with the controller or authority zone is a problem.
  Its state comes from ``usable | shared_account | cannot_inspect``.

The authority's observer pins are read from the **committed** pin file at the authority's
HEAD via the trusted P9 APIs (`project_spec._authority_head` + read-only ``git
cat-file`` through `run_git`), never from the working-tree file or from installation
bytes, and are labeled exactly: ``absent`` (no committed pin file / no authority git
directory), ``unreadable`` (authority git storage exists but HEAD or the pin blob cannot
be read through the trusted APIs), ``mismatch`` (committed pins do not match the actual
installed checkout digests) or ``matching``.

The overall verdict comes from ``qualified | unisolated | incomplete``. ``qualified``
requires both protected zones ``verified`` (distinct observed ownership, not just
non-writability), the workspace ``usable``, the committed pins ``matching``, **and** the
two protected zones owned by identities distinct from *each other* (three independent
roles: operator/install-owner, authority-owner, executor; an overlay where one account
owns both protected zones is measurably shared, reported
``protected_zones_share_account: true``, and stays ``unisolated``); anything not
measurable — a missing or unreadable authority, mismatched pins, chmod-only protection,
an unobservable zone — is ``incomplete``. A self-declared UID in any file is
never evidence: identity is only the kernel-observed ``st_uid``/``st_gid`` of the zone's
installed roots. Inspection is bounded to the declared per-zone root set (no recursive
walk of the subject checkout or the authority git directory); the exact inspected set is
reported in each zone receipt.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from . import project_cli, project_spec, schema_check
from .git_ops import EXIT_OK, LcbError, json_emit, run_git

ZONE_STATES = ("verified", "same_account", "chmod_only", "cannot_inspect")
WORKSPACE_STATES = ("usable", "shared_account", "cannot_inspect")
PIN_STATES = ("absent", "unreadable", "mismatch", "matching")
VERDICTS = ("qualified", "unisolated", "incomplete")

ZONES = ("controller_install", "approval_authority")

# The bounded, declared inspection set per zone: zone-relative paths only, never a
# recursive walk. "" is the zone root itself (the only required entry).
_CONTROLLER_ROOTS = ("", "scripts", "profiles", "schemas")
_AUTHORITY_ROOTS = ("", "observer-pins.json", ".lcb-policy.json", ".git")


def _stat_identity(path: Path) -> dict[str, Any] | None:
    """Kernel-observed (st_mode bits, uid, gid) for ``path``; ``None`` when unobservable."""
    try:
        st = path.stat()
    except OSError:
        return None
    return {"mode": oct(st.st_mode & 0o7777), "uid": st.st_uid, "gid": st.st_gid}


def _zone_roots(zone: str) -> tuple[Path, tuple[str, ...]]:
    """The zone's base directory and its bounded, declared set of relative roots."""
    if zone == "controller_install":
        return project_spec.INSTALL, _CONTROLLER_ROOTS
    return project_spec.AUTHORITY, _AUTHORITY_ROOTS


def _effective_writable(paths: list[Path]) -> bool:
    """True when the effective account can write any *declared* root path.

    Bounded on purpose: only the zone's declared roots are probed (Phase 9 `os.access`
    semantics with effective ids); the inspected set is reported verbatim in the receipt,
    and no recursive descent into the subject checkout or the authority git directory
    ever happens (no rglob, so no symlink recursion and no unbounded duplication).
    """
    for path in paths:
        try:
            if os.access(path, os.W_OK, effective_ids=True):
                return True
        except OSError:
            continue
    return False


def _zone_report(zone: str) -> dict[str, Any]:
    """One protected zone's verified observations, sans secrets.

    Only the zone root itself is required to exist. Optional roots inside it (a
    not-yet-committed ``.lcb-policy.json``, an authority without a git directory yet) are
    recorded under ``missing_optional`` as honest unknowns and never fail the zone:
    absence is an observation, not non-inspectability.
    """
    base, relatives = _zone_roots(zone)
    # Deduplicate by resolved path so a symlinked duplicate never double-counts a root.
    seen: set[Path] = set()
    deduplicated: list[str] = []
    identities: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    missing_optional: list[str] = []
    paths: list[Path] = []
    for index, relative in enumerate(relatives):
        path = base / relative
        key = relative or "."
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved in seen:
            # A symlink (or hard) collision with an already-inspected path: recorded
            # transparently instead of double-counting under a colliding name.
            deduplicated.append(key)
            continue
        seen.add(resolved)
        paths.append(path)
        identity = _stat_identity(path)
        if identity is None:
            (missing if index == 0 else missing_optional).append(key)
        else:
            identities[key] = identity
    report: dict[str, Any] = {"zone": zone,
                              "inspected": [r or "." for r in relatives],
                              "roots_observed": len(identities),
                              "roots_total": len(relatives),
                              "identities": identities,
                              "missing": sorted(set(missing)),
                              "missing_optional": sorted(set(missing_optional)),
                              "deduplicated": sorted(set(deduplicated))}
    if missing:
        report["state"] = "cannot_inspect"
        report["effective_writable"] = None
        report["observed_uids"] = sorted({i["uid"] for i in identities.values()})
        return report
    report["effective_writable"] = _effective_writable(paths)
    observed_uids = sorted({i["uid"] for i in identities.values()})
    report["observed_uids"] = observed_uids
    if report["effective_writable"]:
        report["state"] = "same_account"
        return report
    # Not writable by us — but writability alone is never isolation evidence. Only a
    # kernel-observed st_uid distinct from this process's euid on *every* observed root
    # is positive ownership evidence; a chmod-only shield stays an honest unknown.
    distinct = bool(observed_uids) and all(uid != os.geteuid() for uid in observed_uids)
    report["state"] = "verified" if distinct else "chmod_only"
    report["observations"] = {
        "distinct_uid_observed": distinct,
        "self_declared_uid_used_as_evidence": False,
        "path_distinctness_used_as_isolation_evidence": False,
        "writability_alone_used_as_isolation_evidence": False,
    }
    return report


def _workspace_report(repo: str, protected_uids: set[int]) -> dict[str, Any]:
    """The workspace zone: role-specific — the executor may legitimately write it.

    Only sharing an account with a protected zone (controller install or approval
    authority) makes the workspace ``shared_account``; being writable by the executor is
    recorded as an observation, never as a failure.
    """
    root = Path(repo)
    identity = _stat_identity(root)
    report: dict[str, Any] = {"zone": "workspace", "inspected": ["."],
                              "roots_total": 1, "missing": [], "missing_optional": []}
    if identity is None:
        report.update({"state": "cannot_inspect", "roots_observed": 0, "identities": {},
                       "observed_uids": [], "effective_writable": None})
        return report
    report["roots_observed"] = 1
    report["identities"] = {".": identity}
    report["observed_uids"] = [identity["uid"]]
    report["effective_writable"] = _effective_writable([root])
    shared = identity["uid"] in protected_uids
    report["state"] = "shared_account" if shared else "usable"
    report["observations"] = {
        "executor_writable_allowed_for_workspace": True,
        "shares_account_with_protected_zone": shared,
    }
    return report


def _observer_pins_report() -> dict[str, Any]:
    """Read the *committed* authority pin file via the trusted P9 APIs and label it exactly.

    ``absent`` — no authority git directory (or a linked one, which the trusted APIs
    refuse), or no committed pin file at the authority's HEAD.
    ``unreadable`` — the authority git storage exists but HEAD or the pin blob cannot be
    read through `project_spec._authority_head` / read-only `git cat-file`.
    ``mismatch`` / ``matching`` — the committed pins compared against the SHA-256 digests
    of the *actual* installed checkout (`project_cli.checker_digests`, the P9/P10
    trusted-verifier set). Installation bytes are never mistaken for the committed pins.
    """
    report: dict[str, Any] = {"state": "absent", "revision": None, "problems": []}
    authority = project_spec.AUTHORITY
    git_dir = authority / ".git"
    if authority.is_symlink() or not git_dir.is_dir() or git_dir.is_symlink():
        return report
    try:
        _admin, revision = project_spec._authority_head()
    except LcbError as exc:
        # An unborn HEAD has no commits, hence no committed pin file: `absent`. Any other
        # refusal (linked storage, unsupported ref storage, unsafe config) means the
        # trusted APIs cannot read the authority at all: `unreadable`, never `absent`.
        if "no provisioning commit" in str(exc):
            report["problems"] = ["authority_head_unborn"]
            return report
        report["state"] = "unreadable"
        report["problems"] = [str(exc.code)]
        return report
    report["revision"] = revision
    raw = run_git(authority, ["cat-file", "blob", f"{revision}:{project_cli.pins_file()}"],
                  binary_output=True)
    if raw.returncode:
        return report  # no committed pin file at HEAD: absent, not unreadable
    try:
        pins = schema_check.load_json(raw.stdout)
    except (ValueError, RecursionError):
        report["state"] = "unreadable"
        report["problems"] = ["invalid_pin_json"]
        return report
    digests, _source, problems = project_cli.checker_digests()
    report["installed_checker_digests"] = digests
    valid = project_cli._valid_pins(pins, False)
    matches = (not problems and valid
               and all(pins.get(name) == digest for name, digest in digests.items()))
    report["state"] = "matching" if matches else "mismatch"
    report["problems"] = problems if matches else [*problems, "observer_pin_mismatch"]
    return report


def qualify(repo: str = ".") -> dict[str, Any]:
    """Build the three-zone qualification receipt for this installation and ``repo``.

    The authority pin evidence is the *committed* pin file at the authority's HEAD (read
    through the trusted P9 APIs) compared against the actual installed checkout, never
    the working-tree file and never installation bytes standing in for pins.
    ``self_declared_uid`` is never read: identity evidence is only kernel ``stat``.
    """
    zones = {zone: _zone_report(zone) for zone in ZONES}
    protected_uids = {uid for zone in ZONES for uid in zones[zone]["observed_uids"]}
    zones["workspace"] = _workspace_report(repo, protected_uids)
    pins = _observer_pins_report()
    states = {zone: zones[zone]["state"] for zone in ("controller_install", "approval_authority",
                                                      "workspace")}
    # Three independent roles (spec P12.U8): the protected zones must be distinct from the
    # executor *and from each other*. An overlay — one account owning both the controller
    # install and the approval authority — is a measurable same-account sharing between
    # protected roles, never `qualified`, even with matching pins and `verified` zones.
    protected_zones_share = bool(
        set(zones["controller_install"]["observed_uids"])
        & set(zones["approval_authority"]["observed_uids"]))
    not_measurable = (any(state in ("cannot_inspect", "chmod_only") for state in states.values())
                      or pins["state"] != "matching")
    unisolated = (any(state in ("same_account", "shared_account") for state in states.values())
                  or protected_zones_share)
    if not_measurable:
        verdict = "incomplete"
    elif unisolated:
        verdict = "unisolated"
    else:
        verdict = "qualified"
    return {"command": "deploy-qualify",
            "zones": zones,
            "states": states,
            "protected_zones_share_account": protected_zones_share,
            "observer_pins": pins,
            "observer_pins_present": pins["state"] in ("matching", "mismatch"),
            "observer_pins_match_checkout": pins["state"] == "matching",
            "verdict": verdict,
            "zone_state_set": list(ZONE_STATES),
            "workspace_state_set": list(WORKSPACE_STATES),
            "pin_state_set": list(PIN_STATES),
            "verdict_set": list(VERDICTS)}


def register_subparsers(subparsers: argparse._SubParsersAction) -> None:
    """Register the read-only `deploy-qualify` subcommand (operator-invoked diagnostic)."""
    parser = subparsers.add_parser(
        "deploy-qualify",
        help="Read-only three-zone deployment qualification (F6); never provisions anything",
        description="Report observable identities, permissions and the committed authority "
                    "pins for the controller install, approval authority and workspace, with "
                    "an honest verdict (qualified | unisolated | incomplete). Read-only; no "
                    "account, ownership, mode or service changes; no secrets are read or "
                    "emitted.",
    )
    # `--repo` and `--pretty` come from lcb.py's global option attachment (root and every
    # subparser), so both `lcb.py --repo X deploy-qualify` and
    # `lcb.py deploy-qualify --repo X` are honored identically; declaring them here too
    # would name the repository twice and trip `require_single_repo`'s `ambiguous_repo`
    # guard.
    parser.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    report = qualify(str(getattr(args, "repo", ".")))
    json_emit(report, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK

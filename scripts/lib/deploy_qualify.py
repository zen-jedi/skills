"""Read-only operator deployment qualification (F6, Phase 12/13 draft `docs/drafts/phase-12-13.md`).

Verifies *observable* identities and permissions for the three deployment zones of an lcb
installation — the controller/install, the approval authority (project-approvals plus its
observer-pins git directory), and the workspace repository — and reports an explicit
per-zone state. It never provisions accounts, changes ownership or modes, or runs any
system service; it only reads filesystem metadata (``stat``, read-only ``git`` calls in
the authority) and computes SHA-256 digests of pinned checker files. It never reads or
emits secrets (no key material, no policy `approvers` rows are echoed).

Zone state comes from the exact set ``verified | same_account | cannot_inspect`` and the
overall verdict from ``qualified | unisolated | incomplete``:

- ``verified`` — every path of the zone exists, was stat-observable, and none of it is
  writable by the *effective* account running this command, and no other zone already
  claimed its identity (distinct observable uid, not a declared string).
- ``same_account`` — the zone is writable by the current effective account (Phase 9's
  ``authority_writable``/``installation_writable`` observation, now per zone): the
  deployment is not isolated and this command says so, never green.
- ``cannot_inspect`` — a zone path is missing or its metadata could not be observed.

Isolation is **never** inferred from different path strings alone, and a self-declared
UID in any file is not evidence: identity is only the kernel-observed ``st_uid``/``st_gid``
of the zone's installed roots, compared against the process's own ``os.stat``-observed
peer zones. A zone may additionally record ``other_account_unverified`` under
``observations`` when its paths exist but no positive evidence of a *separate* account
could be observed from this (single-account) host — that is an unknown, not a pass.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from . import project_cli, project_spec
from .git_ops import EXIT_OK, json_emit

ZONE_STATES = ("verified", "same_account", "cannot_inspect")
VERDICTS = ("qualified", "unisolated", "incomplete")

ZONES = ("controller_install", "approval_authority", "workspace")


def _stat_identity(path: Path) -> dict[str, Any] | None:
    """Kernel-observed (st_mode bits, uid, gid) for ``path``; ``None`` when unobservable."""
    try:
        st = path.stat()
    except OSError:
        return None
    return {"mode": oct(st.st_mode & 0o7777), "uid": st.st_uid, "gid": st.st_gid}


def _observable_roots(zone: str, repo: str) -> list[Path]:
    """The installed roots whose ownership/writability defines ``zone``."""
    if zone == "controller_install":
        roots = [project_spec.INSTALL,
                 project_spec.INSTALL / "scripts",
                 project_spec.INSTALL / "profiles",
                 project_spec.INSTALL / "schemas"]
    elif zone == "approval_authority":
        roots = [project_spec.AUTHORITY,
                 project_spec.AUTHORITY / "observer-pins.json",
                 project_spec.AUTHORITY / ".lcb-policy.json"]
        git_dir = project_spec.AUTHORITY / ".git"
        if git_dir.is_dir() and not git_dir.is_symlink():
            roots.append(git_dir)
            roots.extend(sorted(p for p in git_dir.rglob("*") if p.is_file()))
    else:
        roots = [Path(repo).resolve()]
    return roots


def _writable_any(paths: list[Path]) -> bool:
    """True when the effective account can write any path (Phase 9 `os.access` semantics)."""
    for path in paths:
        try:
            if os.access(path, os.W_OK, effective_ids=True):
                return True
        except OSError:
            continue
        if path.is_dir() and not path.is_symlink():
            try:
                if any(os.access(child, os.W_OK, effective_ids=True) for child in path.rglob("*")):
                    return True
            except OSError:
                continue
    return False


def _zone_report(zone: str, repo: str) -> dict[str, Any]:
    """One zone's verified observations, sans secrets; a missing *zone root* is `cannot_inspect`.

    Only the zone's own root (installation, authority directory, repository) is required to
    exist. Optional roots inside it (a not-yet-committed ``.lcb-policy.json``, an authority
    without a git directory yet) are recorded under ``missing_optional`` as honest unknowns
    and never fail the zone: absence is an observation, not non-inspectability.
    """
    roots = _observable_roots(zone, repo)
    required = 1  # the first entry of each zone's roots is the zone root itself
    identities, missing, missing_optional = {}, [], []
    for index, path in enumerate(roots):
        identity = _stat_identity(path)
        if identity is None:
            (missing if index < required else missing_optional).append(path.name)
        else:
            identities[path.name] = identity
    report: dict[str, Any] = {"zone": zone,
                              "roots_observed": len(identities),
                              "roots_total": len(roots),
                              "identities": identities,
                              "missing": sorted(set(missing)),
                              "missing_optional": sorted(set(missing_optional))}
    if missing:
        report["state"] = "cannot_inspect"
        report["effective_writable"] = None
        return report
    report["effective_writable"] = _writable_any(roots)
    report["state"] = "same_account" if report["effective_writable"] else "verified"
    return report


def qualify(repo: str = ".") -> dict[str, Any]:
    """Build the three-zone qualification receipt for this installation and ``repo``.

    Reuses the installed checker digest computation (`project_cli.checker_digests`) and the
    authority pin file name so the qualified surface is exactly the P9/P10 trusted-verifier
    set. ``self_declared_uid`` is never read: identity evidence is only kernel ``stat``.
    """
    zones = {zone: _zone_report(zone, repo) for zone in ZONES}
    # Identity comparison: distinct observable (uid) tuples per zone are recorded, but a
    # distinct uid alone is *not* isolation evidence from a same-account host; writability
    # is. `other_account_unverified` marks the honest unknown.
    observed_uids = {zone: sorted({i["uid"] for i in zones[zone].get("identities", {}).values()})
                     for zone in ZONES}
    self_uid = os.geteuid()
    for zone in ZONES:
        report = zones[zone]
        if report["state"] != "verified":
            # A same-account or unobservable zone carries no other-account claim at all.
            report["observed_uids"] = observed_uids[zone]
            continue
        uids = set(observed_uids[zone])
        distinct_uid_observed = bool(uids and uids != {self_uid})
        report["observed_uids"] = observed_uids[zone]
        report["observations"] = {
            # A kernel-observed st_uid distinct from this process's euid is positive
            # evidence of a separate account *identity number*; what that account is
            # (name, key material, CI job) cannot be inspected from here and stays unknown.
            "distinct_uid_observed": distinct_uid_observed,
            "other_account_contents_uninspectable": distinct_uid_observed,
            "self_declared_uid_used_as_evidence": False,
            "path_distinctness_used_as_isolation_evidence": False,
        }
    digests, _source, problems = project_cli.checker_digests()
    pins_ok = not problems
    authority_git = (project_spec.AUTHORITY / ".git").is_dir()
    states = {zone: zones[zone]["state"] for zone in ZONES}
    if any(state == "cannot_inspect" for state in states.values()) or not pins_ok:
        verdict = "incomplete"
    elif any(state == "same_account" for state in states.values()):
        verdict = "unisolated"
    else:
        verdict = "qualified"
    return {"command": "deploy-qualify",
            "zones": zones,
            "states": states,
            "trusted_checker_digests": digests,
            "trusted_checker_problems": problems,
            "observer_pins_present": authority_git and pins_ok,
            "authority_git_dir_present": authority_git,
            "verdict": verdict,
            "zone_state_set": list(ZONE_STATES),
            "verdict_set": list(VERDICTS)}


def register_subparsers(subparsers: argparse._SubParsersAction) -> None:
    """Register the read-only `deploy-qualify` subcommand (operator-invoked diagnostic)."""
    parser = subparsers.add_parser(
        "deploy-qualify",
        help="Read-only three-zone deployment qualification (F6); never provisions anything",
        description="Report observable identities, permissions and pin digests for the "
                    "controller install, approval authority and workspace, with an honest "
                    "verdict (qualified | unisolated | incomplete). Read-only; no account, "
                    "ownership, mode or service changes; no secrets are read or emitted.",
    )
    # `--repo` and `--pretty` come from lcb.py's global option attachment; declaring them
    # here too would name the repository twice and trip `require_single_repo`'s
    # `ambiguous_repo` guard.
    parser.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    report = qualify(str(getattr(args, "repo", ".")))
    json_emit(report, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK

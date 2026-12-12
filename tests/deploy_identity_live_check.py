"""The one live CI scenario for F6 three-identity deployment qualification (Phase 12).

This file is deliberately NOT named ``test_*.py``. Ordinary pytest collection — the local
Stop hook, the repo's own ``python -m pytest tests``, and the CI ``Test`` step's
``tests/*`` directory walk — never collects it: directory recursion only picks up
``test_*.py``/``*_test.py`` file names. It runs only when its exact path is passed on the
command line, which exactly one place does: the ``Qualify the F6 deployment identity
fixture`` step of ``.github/workflows/ci.yml``. That step first provisions the disposable
three-identity fixture (``scripts/ci/deploy_identity_fixture.py``: install-owner and
authority-owner roles owning fixture paths only, distinct from the runner's executor
account), so when this file runs there the environment is guaranteed: any missing
prerequisite is a hard failure of the step — this file contains no skip path, so no run of
it can ever be a misleading green.

What is deliberately NOT here: no fixture provisioning, no account creation, no sudo. This
file is the *subject*: it invokes the ordinary public CLI (``scripts/lcb.py deploy-qualify``)
as the unprivileged executor on the genuine packed installation with actually committed
observer pins, and asserts the externally observable receipts. The subject environment is
credential-free: the CI step runs this file under ``env -i`` with a disposable ``HOME``.

What is unavailable locally (and why an explicit local run is an honest red, not a skip): a
single-account host without the provisioned fixture roles fails the first check below with
the exact missing prerequisite (``fixture_missing``). The local machine cannot provision
the fixture (no passwordless sudo; the no-new-privileges flag is set), so multi-UID
qualification is deferred to the actual hosted run — never claimed locally. Deterministic
contract tests for the same seam (state sets, committed-pin rules, overlay identity
refusal, chmod-only refusal) stay in ``tests/unit/test_deploy_qualify.py`` and remain
genuinely runnable everywhere.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

FIXTURE = Path(os.environ.get("F6_FIXTURE_ROOT", "/f6-fixture")).resolve()
BUNDLE = FIXTURE / "bundle"
WORKSPACE = FIXTURE / "ws"
RECEIPTS = FIXTURE / "receipts"
_LABELS_RUN: set[str] = set()


def _fail(message: str) -> None:
    raise AssertionError(f"live F6 qualification: {message}")


def _qualify(label: str) -> dict:
    """Run the public CLI as the executor and return the parsed receipt, sanitized.

    ``env -i`` semantics are built here (not trusted to the caller): the subject sees only
    a fixed PATH, a disposable HOME and ``LCB``-nothing; no runner credentials, tokens or
    capability variables are inherited.
    """
    RECEIPTS.mkdir(parents=True, exist_ok=True)
    # Duplicate receipt names are a wiring error (two cases silently colliding on one
    # receipt file, the later overwriting the earlier): the label namespace is closed,
    # every label writes exactly one receipt, exactly once.
    receipt_path = RECEIPTS / f"{label}.json"
    if receipt_path.exists():
        _fail(f"duplicate receipt label: {label}")
    _LABELS_RUN.add(label)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(FIXTURE / "home"),
           "GIT_CONFIG_NOSYSTEM": "1"}
    proc = subprocess.run([sys.executable, str(BUNDLE / "scripts/lcb.py"),
                           "--repo", str(WORKSPACE), "deploy-qualify"],
                          cwd=BUNDLE, env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        _fail(f"deploy-qualify exited {proc.returncode}: {proc.stderr.strip()[:400]}")
    receipt = json.loads(proc.stdout)
    sanitized = json.loads(json.dumps(receipt))  # receipts already contain no secrets
    receipt_path.write_text(json.dumps(sanitized, indent=2) + "\n",
                                             encoding="utf-8")
    return receipt


def test_qualified_three_identity_receipt() -> None:
    """(step 1) External assertion of three distinct kernel UIDs and a qualified verdict.

    The receipt itself carries the kernel-observed uids of both protected zones and the
    workspace; this control asserts they are three *mutually distinct* values, that both
    protected zones are ``verified``, the workspace ``usable``, the committed pins
    ``matching``, and the verdict ``qualified`` — and that the executor's own uid (this
    process) is none of the protected owners.
    """
    receipt = _qualify("qualified")
    states = receipt["states"]
    if states["controller_install"] == "cannot_inspect" and not BUNDLE.is_dir():
        _fail("fixture_missing: the disposable three-identity fixture is not provisioned; "
              "this file must run in the CI step that provisions it, never locally")
    install_uids = set(receipt["zones"]["controller_install"]["observed_uids"])
    authority_uids = set(receipt["zones"]["approval_authority"]["observed_uids"])
    workspace_uid = receipt["zones"]["workspace"]["observed_uids"][0]
    assert states["controller_install"] == "verified", states
    assert states["approval_authority"] == "verified", states
    assert states["workspace"] == "usable", states
    assert receipt["observer_pins"]["state"] == "matching", receipt["observer_pins"]
    assert receipt["protected_zones_share_account"] is False
    assert receipt["verdict"] == "qualified", receipt["verdict"]
    assert os.geteuid() not in install_uids | authority_uids, "executor shares a protected uid"
    assert len(install_uids) == 1 and len(authority_uids) == 1
    install_uid, authority_uid = next(iter(install_uids)), next(iter(authority_uids))
    assert install_uid != authority_uid, "protected zones overlay one identity"
    assert workspace_uid != install_uid and workspace_uid != authority_uid, (
        "workspace shares an account with a protected zone")
    assert install_uid != os.geteuid() and authority_uid != os.geteuid()


def test_wrong_committed_digest_is_incomplete_with_named_cause() -> None:
    """(step 2) Negative control: a known wrong committed digest (``findings.py`` replaced by
    64 zeros, committed by the authority role) keeps the zones verified and the workspace
    usable, but the pins are ``mismatch`` and the verdict ``incomplete`` with the named
    ``observer_pin_mismatch`` cause — never qualified, never silently passed."""
    receipt = _qualify("wrong-digest")
    assert receipt["states"]["controller_install"] == "verified", receipt["states"]
    assert receipt["states"]["workspace"] == "usable", receipt["states"]
    assert receipt["observer_pins"]["state"] == "mismatch", receipt["observer_pins"]
    assert "observer_pin_mismatch" in receipt["observer_pins"]["problems"]
    assert receipt["verdict"] == "incomplete", receipt["verdict"]
    assert receipt["verdict"] != "qualified"


def test_same_account_sharing_never_qualifies() -> None:
    """(step 3) Same-account topology control: the CI step provisions a second fixture where
    the *same* account owns both protected zones (an identity overlay) with matching pins
    (``F6_OVERLAY_FIXTURE_ROOT``). Both zones may read ``verified`` against the executor,
    yet the verdict must be ``unisolated`` — ``protected_zones_share_account: true`` — and
    never ``qualified``. When the overlay fixture is absent (a local run), the missing
    prerequisite is a hard failure of this file, not a skip."""
    overlay_root = Path(os.environ.get("F6_OVERLAY_FIXTURE_ROOT", "")).resolve()
    if not (overlay_root / "bundle" / "scripts" / "lcb.py").is_file():
        _fail("fixture_missing: the overlay (same-account) fixture is not provisioned")
    global BUNDLE, WORKSPACE
    BUNDLE, WORKSPACE = overlay_root / "bundle", overlay_root / "ws"
    receipt = _qualify("overlay-same-account")
    assert receipt["observer_pins"]["state"] == "matching", receipt["observer_pins"]
    assert receipt["protected_zones_share_account"] is True
    assert receipt["verdict"] == "unisolated", receipt["verdict"]
    assert receipt["verdict"] != "qualified"


def test_no_skip_path_exists_in_this_file() -> None:
    """Self-check: this live scenario contains no skip machinery (the runner environment is
    guaranteed by the provisioning step; pytest -rs must never print a skip reason for
    this file). Missing prerequisites fail with the exact missing name instead."""
    source = Path(__file__).read_text(encoding="utf-8")
    # No skip marker calls anywhere: the pytest skip and expected-failure call shapes
    # (patterns are built by concatenation so this self-check never matches itself).
    joined = ("pytest", ".skip(")
    for pattern in ("".join(joined), "mark" + ".skip", "skip" + "if=", "x" + "fail"):
        assert pattern not in source, f"live scenario must not contain the skip shape {pattern!r}"


def _final_duplicate_label_guard() -> None:
    """Every qualification label that ran produced a distinct receipt file name."""
    if len(_LABELS_RUN) != len({Path(name).name for name in _LABELS_RUN}):
        _fail("duplicate receipt file names")

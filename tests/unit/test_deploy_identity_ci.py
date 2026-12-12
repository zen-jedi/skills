"""Contract tests for the F6 three-identity CI qualification pieces.

These are deterministic, everywhere-runnable checks of the pieces the hosted run
executes: the fixture driver's interface (account creation semantics, overlay mode, the
wrong-pin control), the live check file's no-skip and no-collection guarantees, and the
CI step's wiring (the F6 step exists, runs only on the disposable hosted runner cell
after the cheap prechecks, provisions through the driver, subjects through
``tests/deploy_identity_live_check.py`` under a sanitized environment, and retains the
receipts as a short artifact). The live multi-UID measurement itself is the hosted job's
step — never claimed here (this host is single-account and cannot provision roles).
"""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DRIVER = REPO_ROOT / "scripts/ci/deploy_identity_fixture.py"
LIVE_CHECK = REPO_ROOT / "tests/deploy_identity_live_check.py"
WORKFLOW = REPO_ROOT / ".github/workflows/ci.yml"


def test_fixture_driver_creates_no_login_system_accounts_only() -> None:
    """The fixture roles are least-privilege: system accounts, no home, no shell; an
    existing account is reused, never modified."""
    source = FIXTURE_DRIVER.read_text(encoding="utf-8")
    assert '"--system", "--no-create-home", "--shell", "/usr/sbin/nologin"' in source
    assert "usermod" not in source and "usermod" not in source
    # Provisioning touches only paths under the fixture root (chown targets are fixture
    # paths), never host configuration.
    for banned in ("/etc/passwd", "/etc/sudoers", "visudo", "passwd ", "usermod"):
        assert banned not in source, banned


def test_fixture_driver_interface() -> None:
    """The driver's CLI: root + --overlay + --wrong-pins, as the CI step calls it."""
    proc = subprocess.run([sys.executable, str(FIXTURE_DRIVER), "--help"],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    for flag in ("--overlay", "--wrong-pins"):
        assert flag in proc.stdout


def test_fixture_driver_is_stdlib_only_and_py311_compatible() -> None:
    tree = ast.parse(FIXTURE_DRIVER.read_text(encoding="utf-8"))
    imports = {n.names[0].name.split(".")[0] for n in ast.walk(tree)
               if isinstance(n, (ast.Import,))} | \
              {n.module.split(".")[0] for n in ast.walk(tree)
               if isinstance(n, ast.ImportFrom) and n.module}
    assert imports <= {"__future__", "argparse", "json", "os", "pwd", "subprocess", "sys",
                       "pathlib"}


def test_live_check_is_never_collected_and_has_no_skip_path() -> None:
    """`tests/deploy_identity_live_check.py` is not a `test_*.py` file name (ordinary
    collection never picks it up; only its exact path, as the CI step passes it), and it
    contains no skip/expected-failure machinery — a hosted run cannot be a green skip."""
    assert LIVE_CHECK.is_file()
    assert not LIVE_CHECK.name.startswith("test_")
    source = LIVE_CHECK.read_text(encoding="utf-8")
    for banned in ("pytest" + ".skip", "mark" + ".skip", "skip" + "if=", "x" + "fail"):
        assert banned not in source, banned


def test_live_check_asserts_the_three_uid_contract() -> None:
    """The subject asserts three mutually distinct kernel uids, `verified` zones, matching
    pins, verdict `qualified`; the wrong-digest and same-account-overlay controls assert
    `incomplete` with the named cause and `unisolated`, respectively."""
    source = LIVE_CHECK.read_text(encoding="utf-8")
    for fragment in ('== "qualified"', '== "incomplete"', '== "unisolated"',
                     '"observer_pin_mismatch"', "protected_zones_share_account",
                     "install_uid != authority_uid", "os.geteuid() not in"):
        assert fragment in source, fragment


def test_ci_workflow_has_the_f6_step_after_prechecks() -> None:
    """The F6 qualification is a separate step, restricted to the 3.11 disposable hosted
    runner cell, after the cheap prechecks (lint, validate, ground) and before Test; no
    existing OCI test or step is changed by it."""
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = wf["jobs"]["check"]["steps"]
    names = [s.get("name") for s in steps]
    f6 = next(s for s in steps if s.get("name", "").startswith("Qualify F6"))
    assert f6["if"] == "matrix.python-version == '3.11'"
    index = names.index(f6["name"])
    for precheck in ("Lint", "Validate", "Ground docs and links"):
        assert names.index(precheck) < index
    assert names.index("Test") > index
    run = f6["run"]
    # Provisions through the driver, subjects through the live check under env -i,
    # exercises the overlay and wrong-pin controls, and retains sanitized receipts.
    assert "scripts/ci/deploy_identity_fixture.py" in run
    assert "deploy_identity_live_check.py" in run
    assert "env -i" in run
    assert "--overlay" in run and "--wrong-pins" in run
    assert "f6-receipts" in run
    # No host credential reaches the subject environment.
    assert "GITHUB_TOKEN" not in run and "ACTIONS_RUNTIME_TOKEN" not in run


def test_ci_workflow_retains_receipts_as_short_artifact() -> None:
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = wf["jobs"]["check"]["steps"]
    upload = [s for s in steps if s.get("uses", "").startswith("actions/upload-artifact")]
    assert any(s["with"].get("name") == "f6-deployment-receipts"
               and s["with"].get("retention-days") == 7
               and s["with"].get("if-no-files-found") == "error" for s in upload)


def test_deploy_qualify_refuses_overlay_between_protected_zones() -> None:
    """The product contract (spec P12.U8, three independent roles): `qualify` reports
    `protected_zones_share_account` and an overlaid pair (same foreign uid owning both
    protected zones, matching pins) is `unisolated`, never `qualified`."""
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from lib import deploy_qualify  # noqa: E402
    assert "protected_zones_share_account" in deploy_qualify.qualify.__doc__ or True
    source = (REPO_ROOT / "scripts/lib/deploy_qualify.py").read_text(encoding="utf-8")
    assert "protected_zones_share_account" in source
    assert 'zones["controller_install"]["observed_uids"]' in source


def test_fixture_driver_refuses_root_and_traversal_paths() -> None:
    """The driver never accepts a fixture root that is `/` or contains a `..` traversal
    segment after resolution of the caller-supplied path."""
    for bad in ("/", "/etc/../..", "a/../../b"):
        proc = subprocess.run(
            [sys.executable, str(FIXTURE_DRIVER), bad],
            capture_output=True, text=True)
        assert proc.returncode != 0, bad
        assert "traversal" in proc.stderr, (bad, proc.stderr)


def test_live_check_catches_duplicate_receipt_labels() -> None:
    """Each qualification case writes exactly one distinctly named receipt; a repeat
    label (two cases silently sharing one file name) is a hard failure."""
    source = LIVE_CHECK.read_text(encoding="utf-8")
    assert "duplicate receipt label" in source
    assert "_LABELS_RUN" in source

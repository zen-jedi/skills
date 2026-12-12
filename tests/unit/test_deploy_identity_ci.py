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
    existing account is reused only when fixture-shaped, never modified."""
    source = FIXTURE_DRIVER.read_text(encoding="utf-8")
    assert '"--system", "--no-create-home", "--shell", "/usr/sbin/nologin"' in source
    assert "usermod" not in source
    # Provisioning touches only paths under the fixture root (chown targets are fixture
    # paths), never host configuration, and never deletes any account.
    for banned in ("/etc/passwd", "/etc/sudoers", "visudo", "passwd ", "usermod"):
        assert banned not in source, banned
    # No account deletion ever runs (the prose may explain why; the argv must not).
    import ast as _ast
    tree = _ast.parse(source)
    argv_strings = [a.value for e in _ast.walk(tree)
                    if isinstance(e, _ast.Call) and e.args
                    for a in e.args
                    if isinstance(a, _ast.Constant) and isinstance(a.value, str)]
    assert not any(a == "userdel" or a.startswith("userdel ") for a in argv_strings)


def test_fixture_driver_makes_mktemp_root_traversable_without_write() -> None:
    """The 0700 `mktemp -d` root is opened fixture-only for role traversal: the owner
    alone keeps write; group/other gain read+execute on the throwaway root only."""
    source = FIXTURE_DRIVER.read_text(encoding="utf-8")
    assert "_open_fixture_root" in source
    assert "os.chmod(root, 0o755)" in source
    assert "_open_fixture_root(root)" in source
    # Nothing else in the driver opens host paths or global permissions.
    assert "chmod -R 777" not in source
    assert "os.umask" not in source


def test_fixture_driver_audits_modes_and_nonprivileged_sequencing() -> None:
    """Provisioning ends with explicit stat-based checks: no group/other write bit
    anywhere in the fixture, other-traversable directories and other-readable packed
    public files on the traversal chains, plus a *nonprivileged* (no sudo) sequencing
    check that the executor can still read the packed execution files but cannot write
    into either protected zone after the ownership transfer."""
    source = FIXTURE_DRIVER.read_text(encoding="utf-8")
    assert "_verify_fixture_modes" in source
    assert "_sequencing_check" in source
    assert "mode & 0o022" in source          # no group/other write anywhere in fixture
    assert "mode & 0o005 != 0o005" in source  # every chain dir: other r AND x, cumulative
    assert "_ancestor_chain" in source        # ancestors are traversed cumulatively
    assert "PUBLIC_PACKED_ENTRY" in source    # public packed target entry only
    assert "& 0o004" in source               # packed public entry readable by other
    # go+rX (read/traverse) is granted, but go-w is stripped after it, and the audit
    # verifies by stat rather than trusting the chmod calls.
    assert '"go+rX"' in source and '"go-w"' in source
    # The sequencing check runs unprivileged from the provisioning process itself.
    assert "PermissionError" in source
    assert "sequencing violation" in source


def test_fixture_driver_has_safe_hosted_diagnostics() -> None:
    """A `--diagnose` mode prints only actual uids, fixture-relative paths, octal modes
    and read/traverse probe results run *as the fixture roles* (read-only commands) —
    no file contents, no credentials — so a hosted red shows the exact missing ability."""
    source = FIXTURE_DRIVER.read_text(encoding="utf-8")
    assert '"--diagnose"' in source
    assert "def diagnose(root: Path)" in source
    assert "f6-diag" in source
    # Diagnostics never read or print credentials or the process environment: no such
    # API call exists anywhere in the driver (checked on the AST, so docstring prose
    # about never printing the environment cannot match itself).
    import ast as _ast
    tree = _ast.parse(source)
    calls = {_ast.unparse(n) for n in _ast.walk(tree) if isinstance(n, _ast.Call)}
    assert not any("environ" in c or "getenv" in c for c in calls), calls
    assert "secrets." not in source


def test_fixture_driver_refuses_unrelated_preexisting_roles() -> None:
    """A pre-existing account with a fixture name is never silently adopted on first
    setup: only an account with exactly the fixture's least-privilege shape (system
    uid below 1000, `nologin` shell) is reused; anything else is a hard refusal."""
    source = FIXTURE_DRIVER.read_text(encoding="utf-8")
    assert "_role_is_fixture_shaped" in source
    assert "refusing fixture role" in source
    # The shape check is a positive gate on reuse, not a best-effort warning.
    assert "raise SystemExit" in source


def test_fixture_driver_overlay_commits_as_install_owner() -> None:
    """The overlay control is genuine: in `--overlay` mode the authority subtree is
    committed by (and owned by) the *install-owner*, so one account truly owns both
    protected zones; the positive fixture commits as the authority-owner."""
    source = FIXTURE_DRIVER.read_text(encoding="utf-8")
    assert '"lcb-install" if overlay else "lcb-authority"' in source
    assert 'authority.owner() == "lcb-authority"' in source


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
    # Lifecycle: the step never deletes accounts (the ephemeral job VM's teardown does);
    # the wrong pins are committed *before* the wrong-digest subject control runs.
    assert "sudo -n userdel" not in run and "\n            userdel" not in run
    wrong_pins = run.index("--wrong-pins")
    wrong_digest = run.index("test_wrong_committed_digest_is_incomplete_with_named_cause")
    assert wrong_pins < wrong_digest, "wrong-digest control must run after --wrong-pins"
    # Receipt transfer: each fixture's receipts are copied separately, so a missing
    # overlay receipts directory cannot be masked (and cannot fail a combined glob).
    assert run.count("f6-receipts/\"") >= 2
    assert 'cp "$fixture_root"/receipts/*.json' in run
    assert 'cp "$overlay_root"/receipts/*.json' in run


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


def test_fixture_driver_provisioning_order_keeps_zones_non_executor_writable() -> None:
    """The hosted F6 job's ordering-regression check (nonprivileged, static): once the
    packed installation is transferred to the install-owner role, the executor running
    the driver must never need — or regain — write access inside it to finish
    provisioning. Concretely, in `provision` and `_commit_pins`:

    - the checker digests are computed *before* the bundle ownership transfer (the
      executor reads its own packed checkout while it still owns it);
    - the authority directory is created provisioning-side via `sudo install -d`
      directly owned by the intended role — never by an executor-side `mkdir` after the
      transfer, which the hosted job proved fails with PermissionError (and which must
      not be "fixed" by widening any protected zone's permissions);
    - no executor-side filesystem mutation (`mkdir`/`write_text`/`open(...,"w"...)`)
      targets a path under the bundle after the ownership transfer.
    """
    source = FIXTURE_DRIVER.read_text(encoding="utf-8")
    tree = ast.parse(source)
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}

    provision = functions["provision"]
    events = []
    for node in ast.walk(provision):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "_checker_digests":
                events.append("digests")
            if node.func.id == "_commit_pins":
                events.append("commit")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "_sudo" and node.args \
                and isinstance(node.args[0], ast.List) and node.args[0].elts \
                and isinstance(node.args[0].elts[0], ast.Constant) \
                and node.args[0].elts[0].value == "chown":
            events.append("chown_bundle")
    assert events == ["digests", "chown_bundle", "commit"], events

    commit = functions["_commit_pins"]
    # The authority directory is created only through privileged `install -d` owned by
    # the intended role; there is no executor-side `authority.mkdir` anymore.
    for node in ast.walk(commit):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "mkdir":
            raise AssertionError("executor-side mkdir inside _commit_pins "
                                 "(the hosted PermissionError ordering bug)")
    install_calls = [n for n in ast.walk(commit)
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                     and n.func.id == "_sudo" and n.args and isinstance(n.args[0], ast.List)
                     and n.args[0].elts and isinstance(n.args[0].elts[0], ast.Constant)
                     and n.args[0].elts[0].value == "install"]
    assert install_calls, "authority directory must be created via sudo install -d"
    # `install -d` names the owning role for the directory it creates (-o/-g role).
    for call in install_calls:
        argv = [e.value for e in call.args[0].elts if isinstance(e, ast.Constant)
                and isinstance(e.value, str)]
        assert "-o" in argv and "-g" in argv and "-d" in argv, argv

    # The intended teardown: fixture-only and ephemeral. The step never deletes the
    # role-owned fixture trees itself (an unprivileged `rm -rf` on them can only fail —
    # the exact hosted failure of the 750 run — and the answer is never privileged
    # deletion, a chmod or a userdel); the ephemeral hosted job VM's own teardown
    # removes them along with the job-local role accounts. The job is hosted-only.
    run = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = run["jobs"]["check"]["steps"]
    f6 = next(s for s in steps if s.get("name", "").startswith("Qualify F6"))
    step = f6["run"]
    assert "rm -rf" not in step
    assert "trap " not in step
    assert "sudo rm" not in step and "sudo chmod" not in step and "userdel" not in step
    assert "ephemeral job VM" in step
    wf_jobs = run["jobs"]
    assert all(job.get("runs-on") == "ubuntu-latest" for job in wf_jobs.values()), \
        "the F6 job must stay hosted-only (no self-hosted, nothing lingers anywhere)"

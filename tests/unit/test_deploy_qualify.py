"""Unit tests for the F6 read-only three-zone deployment qualification (`deploy-qualify`).

Positive and negative controls over benign temporary fixtures only: no account, ownership,
mode or service changes are ever made (the module under test is read-only; these tests only
build throwaway directories). A foreign-owned root is simulated the only way a read-only
probe can — files owned by this account with modes that deny us write and a *reported*
uid patched to another value — and the command must still treat a chmod-only shield
(``chmod_only``) differently from observed distinct ownership (``verified``).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from lib import deploy_qualify, project_cli, project_spec

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(authority: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(authority), "-c", "user.email=t@example.org", "-c",
                    "user.name=t", *args], check=True, capture_output=True)


@pytest.fixture(name="single_account_install")
def _single_account_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A benign same-account installation: install tree and authority both writable by us."""
    install = tmp_path / "install"
    for name in ("scripts", "profiles/cli-json-v1", "schemas"):
        (install / name).mkdir(parents=True)
    # The checker set the pins are compared against: real scripts/lib plus stand-in
    # observer/schema files inside the fixture install.
    (install / "profiles/cli-json-v1/observer.py").write_text("# observer\n", encoding="utf-8")
    (install / "schemas/project_spec.schema.json").write_text("{}", encoding="utf-8")
    (install / "schemas/alignment_review.schema.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(project_spec, "INSTALL", install)
    monkeypatch.setattr(project_spec, "AUTHORITY", install / "project-approvals")
    return install


@pytest.fixture(name="authority_repo")
def _authority_repo(single_account_install: Path) -> Path:
    """An authority git directory with a committed observer-pins.json matching the checkout."""
    authority = single_account_install / "project-approvals"
    authority.mkdir()
    _git(authority, "init", "-q", "-b", "main")
    return authority


def _commit_pins(authority: Path, pins: dict[str, str]) -> None:
    (authority / "observer-pins.json").write_text(json.dumps(pins), encoding="utf-8")
    _git(authority, "add", "observer-pins.json")
    _git(authority, "commit", "-q", "-m", "pins")


def _correct_pins() -> dict[str, str]:
    digests, _source, problems = project_cli.checker_digests()
    assert problems == []
    return digests


def _patch_foreign_uid(monkeypatch: pytest.MonkeyPatch, install_uid: int, authority_uid: int) -> None:
    """Report a kernel-style identity: foreign uids (per protected zone) for protected-zone
    paths, the real identity for the rest. Install and authority may be given the same or
    distinct foreign uids — the exact overlay the three-independent-roles contract splits."""
    real = deploy_qualify._stat_identity

    def fake(path: Path):
        for base, uid in ((project_spec.AUTHORITY, authority_uid), (project_spec.INSTALL, install_uid)):
            try:
                if path == base or base in path.parents:
                    return {"mode": "0o555", "uid": uid, "gid": uid}
            except OSError:
                continue
        return real(path)

    real_writable = deploy_qualify._effective_writable

    def fake_writable(paths):
        # The protected zones (under INSTALL or AUTHORITY) report foreign ownership, hence
        # not writable by us; anything else keeps the real observation.
        for path in paths:
            for base in (project_spec.AUTHORITY, project_spec.INSTALL):
                if path == base or base in path.parents:
                    return False
        return real_writable(paths)

    monkeypatch.setattr(deploy_qualify, "_stat_identity", fake)
    monkeypatch.setattr(deploy_qualify, "_effective_writable", fake_writable)


def test_single_account_install_reports_same_account_and_never_qualified(
        single_account_install: Path, tmp_path: Path) -> None:
    """The current real-world shape: same-account zones, honest non-`qualified` verdict."""
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["states"]["controller_install"] == "same_account"
    assert report["states"]["workspace"] == "shared_account"
    assert report["verdict"] in ("unisolated", "incomplete")
    assert report["verdict"] != "qualified"
    assert set(report["zones"]["controller_install"]["identities"]["scripts"]) == {"mode", "uid", "gid"}


def test_missing_authority_is_cannot_inspect(single_account_install: Path, tmp_path: Path) -> None:
    """A missing authority root is an honest unknown (`cannot_inspect`), never a pass."""
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["states"]["approval_authority"] == "cannot_inspect"
    assert report["verdict"] == "incomplete"
    assert report["observer_pins"]["state"] == "absent"
    assert report["observer_pins_present"] is False


def test_committed_pins_matching_with_distinct_uid_qualifies(authority_repo: Path,
                                                             tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """Positive control: committed pins match the checkout, both protected zones are `verified`
    with a distinct observed uid each (install 4242, authority 4343 — distinct from each other
    and from the executor), and the workspace is the executor's own — the only `qualified`
    shape (spec P12.U8: three independent roles)."""
    _commit_pins(authority_repo, _correct_pins())
    _patch_foreign_uid(monkeypatch, 4242, 4343)
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["protected_zones_share_account"] is False
    assert report["states"]["controller_install"] == "verified"
    assert report["states"]["approval_authority"] == "verified"
    assert report["states"]["workspace"] == "usable"
    assert report["observer_pins"]["state"] == "matching"
    assert report["observer_pins_match_checkout"] is True
    assert report["verdict"] == "qualified"
    observations = report["zones"]["approval_authority"]["observations"]
    assert observations["distinct_uid_observed"] is True
    assert observations["self_declared_uid_used_as_evidence"] is False
    assert observations["path_distinctness_used_as_isolation_evidence"] is False
    assert observations["writability_alone_used_as_isolation_evidence"] is False


def test_committed_pins_are_the_authority_not_working_tree_or_installation_bytes(
        authority_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression (F6 review): the pin evidence is the *committed* authority file. Editing the
    working-tree pin file (or any installation byte) after the commit must not change the
    state; a committed mismatch must never be upgraded to a pass by clean installation bytes."""
    _commit_pins(authority_repo, _correct_pins())
    # Tamper with the working-tree pin file only: the committed blob still matches.
    (authority_repo / "observer-pins.json").write_text("{}", encoding="utf-8")
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["observer_pins"]["state"] == "matching"
    # A genuinely mismatched committed pin set stays `mismatch` even though the installed
    # checker files themselves are pristine (old bug: installation digests stood in for pins).
    _commit_pins(authority_repo, {**_correct_pins(), "findings.py": "0" * 64})
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["observer_pins"]["state"] == "mismatch"
    assert report["verdict"] == "incomplete"
    assert report["observer_pins_match_checkout"] is False


def test_authority_git_dir_without_committed_pins_is_absent_not_matching(
        authority_repo: Path, tmp_path: Path) -> None:
    """A bare authority git directory with no committed pin file is `absent`: the old
    `.git`-exists-plus-clean-installation-digests reasoning must not report pins present."""
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["observer_pins"]["state"] == "absent"
    assert report["observer_pins"]["problems"] == ["authority_head_unborn"]
    assert report["observer_pins_present"] is False
    assert report["verdict"] == "incomplete"


def test_unreadable_authority_storage_is_unreadable(authority_repo: Path,
                                                    tmp_path: Path) -> None:
    """Authority git storage that the trusted P9 APIs refuse (here: a reftable `.git`,
    which `require_files_ref_storage` rejects) is `unreadable` — an honest unknown, never
    `absent`-with-pass and never `matching`."""
    import shutil
    # A commit first, so the unborn-HEAD probe passes and the refusal comes from the
    # trusted APIs themselves (files-ref storage is required).
    (authority_repo / "observer-pins.json").write_text("{}", encoding="utf-8")
    _git(authority_repo, "add", "observer-pins.json")
    _git(authority_repo, "commit", "-q", "-m", "empty pins")
    reftable = tmp_path / "reftable-authority"
    subprocess.run(["git", "init", "-q", "--ref-format=reftable", str(reftable)],
                   check=True, capture_output=True)
    shutil.rmtree(authority_repo / ".git")
    shutil.move(str(reftable / ".git"), str(authority_repo / ".git"))
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["observer_pins"]["state"] == "unreadable"
    assert report["verdict"] == "incomplete"


def test_chmod_only_shield_is_never_qualified(single_account_install: Path, tmp_path: Path,
                                              authority_repo: Path) -> None:
    """Negative control: protected zones read-only to us but owned by our own uid are
    `chmod_only` — writability alone is not isolation evidence, so never `qualified`."""
    _commit_pins(authority_repo, _correct_pins())
    # No uid patch: everything stays owned by this account; deny ourselves write via mode.
    for relative in ("", "scripts", "profiles", "schemas", "profiles/cli-json-v1"):
        os.chmod(single_account_install / relative, 0o555)
    for path in authority_repo.rglob("*"):
        if path.is_symlink():
            continue
        os.chmod(path, 0o555 if path.is_dir() else 0o444)
    os.chmod(authority_repo, 0o555)
    os.chmod(authority_repo / "observer-pins.json", 0o444)
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["states"]["controller_install"] == "chmod_only"
    assert report["states"]["approval_authority"] == "chmod_only"
    assert report["zones"]["controller_install"]["effective_writable"] is False
    assert report["verdict"] == "incomplete"
    assert report["verdict"] != "qualified"
    observations = report["zones"]["controller_install"]["observations"]
    assert observations["distinct_uid_observed"] is False
    assert observations["writability_alone_used_as_isolation_evidence"] is False


def test_read_only_workspace_still_usable(authority_repo: Path, tmp_path: Path,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """Role-specific control: a workspace the executor cannot write is still `usable` (and a
    writable one, below) — only sharing an account with a protected zone is `shared_account`."""
    _commit_pins(authority_repo, _correct_pins())
    _patch_foreign_uid(monkeypatch, 4242, 4343)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    os.chmod(workspace, 0o555)
    report = deploy_qualify.qualify(str(workspace))
    assert report["states"]["workspace"] == "usable"
    assert report["zones"]["workspace"]["effective_writable"] is False
    assert report["zones"]["workspace"]["observations"]["executor_writable_allowed_for_workspace"]


def test_writable_workspace_of_own_account_is_usable(authority_repo: Path, tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """A writable workspace owned by the executor (not by the protected zones) is `usable`."""
    _commit_pins(authority_repo, _correct_pins())
    _patch_foreign_uid(monkeypatch, 4242, 4343)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    report = deploy_qualify.qualify(str(workspace))
    assert report["states"]["workspace"] == "usable"
    assert report["zones"]["workspace"]["effective_writable"] is True
    assert report["zones"]["workspace"]["observations"]["shares_account_with_protected_zone"] is False
    assert report["verdict"] == "qualified"


def test_inspection_is_bounded_and_deduplicated(single_account_install: Path,
                                                 authority_repo: Path, tmp_path: Path) -> None:
    """The inspected set is the declared root list only: deep files under `.git` are never
    walked, and a symlinked duplicate root is deduplicated by resolved path, not counted
    twice under a colliding name."""
    deep = authority_repo / ".git/objects/deep/deeper/deepest.txt"
    deep.parent.mkdir(parents=True)
    deep.write_text("x", encoding="utf-8")
    (single_account_install / "scripts").rmdir()
    (single_account_install / "scripts").symlink_to(single_account_install / "profiles",
                                                    target_is_directory=True)
    report = deploy_qualify.qualify(str(tmp_path))
    controller = report["zones"]["controller_install"]
    assert controller["inspected"] == [".", "scripts", "profiles", "schemas"]
    assert controller["roots_total"] == 4
    # The symlinked duplicate is recorded under `deduplicated`, never double-counted.
    assert controller["deduplicated"] == ["profiles"]
    assert set(controller["identities"]) <= {".", "scripts", "schemas"}
    authority = report["zones"]["approval_authority"]
    assert authority["inspected"] == [".", "observer-pins.json", ".lcb-policy.json", ".git"]
    assert set(authority["identities"]) <= {".", "observer-pins.json", ".lcb-policy.json", ".git"}


def test_overlay_identity_between_protected_zones_is_unisolated(authority_repo: Path,
                                                                  tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Meaningful wrong-role pair (spec P12.U8): one foreign account owns *both* protected
    zones (install and authority the same uid, distinct from the executor). Both zones read
    `verified` with matching pins, yet the roles are overlaid — the shared ownership is
    measured, reported `protected_zones_share_account: true`, and the verdict is
    `unisolated`, never `qualified` (a prior false positive, now closed)."""
    _commit_pins(authority_repo, _correct_pins())
    _patch_foreign_uid(monkeypatch, 4242, 4242)
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["states"]["controller_install"] == "verified"
    assert report["states"]["approval_authority"] == "verified"
    assert report["states"]["workspace"] == "usable"
    assert report["observer_pins"]["state"] == "matching"
    assert report["protected_zones_share_account"] is True
    assert report["verdict"] == "unisolated"
    assert report["verdict"] != "qualified"


def test_overlay_identity_with_wrong_pins_stays_incomplete(authority_repo: Path,
                                                            tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Not-measurable states dominate: an overlaid pair with a wrong committed digest is
    `incomplete` (the named pin cause), never upgraded to `unisolated` or `qualified`."""
    _commit_pins(authority_repo, {**_correct_pins(), "findings.py": "0" * 64})
    _patch_foreign_uid(monkeypatch, 4242, 4242)
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["protected_zones_share_account"] is True
    assert report["observer_pins"]["state"] == "mismatch"
    assert report["observer_pins"]["problems"] == ["observer_pin_mismatch"]
    assert report["verdict"] == "incomplete"


def test_cli_honors_global_and_subcommand_repo(tmp_path: Path) -> None:
    """Both `lcb.py --repo X deploy-qualify` and `lcb.py deploy-qualify --repo X` work."""
    import sys
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    for argv in (["--repo", str(REPO_ROOT), "deploy-qualify"],
                 ["deploy-qualify", "--repo", str(REPO_ROOT)]):
        proc = subprocess.run([sys.executable, "scripts/lcb.py", *argv], cwd=REPO_ROOT,
                              capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["command"] == "deploy-qualify"
        assert payload["zone_state_set"] == ["verified", "same_account", "chmod_only", "cannot_inspect"]
        assert payload["workspace_state_set"] == ["usable", "shared_account", "cannot_inspect"]
        assert payload["pin_state_set"] == ["absent", "unreadable", "mismatch", "matching"]
        assert payload["verdict_set"] == ["qualified", "unisolated", "incomplete"]
        assert payload["verdict"] != "qualified"


def test_in_process_run_emits_json(single_account_install: Path, tmp_path: Path,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    """The documented in-process entry point emits the exact state sets."""
    rc = deploy_qualify._run(type("A", (), {"repo": str(tmp_path), "pretty": False})())
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["states"]["controller_install"] == "same_account"
    assert payload["states"]["workspace"] == "shared_account"

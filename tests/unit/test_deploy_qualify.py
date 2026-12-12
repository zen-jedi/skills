"""Unit tests for the F6 read-only three-zone deployment qualification (`deploy-qualify`).

Positive and negative controls over benign temporary fixtures only: no account, ownership,
mode or service changes are ever made (the module under test is read-only; these tests
only build throwaway directories and, where a fixture needs to simulate another account's
root, they use a read-only-to-us file via mode 000 with a distinct *reported* uid that the
command must still treat honestly — a self-declared or path-distinct uid is never
isolation evidence).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lib import deploy_qualify, project_spec


@pytest.fixture(name="single_account_install")
def _single_account_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A benign same-account installation: install tree and authority both writable by us."""
    install = tmp_path / "install"
    for name in ("scripts", "profiles", "schemas"):
        (install / name).mkdir(parents=True)
    monkeypatch.setattr(project_spec, "INSTALL", install)
    monkeypatch.setattr(project_spec, "AUTHORITY", install / "project-approvals")
    (install / "project-approvals").mkdir()
    return install


def test_single_account_install_reports_same_account_and_incomplete(single_account_install: Path,
                                                                    tmp_path: Path) -> None:
    """The current real-world shape: same-account zones, honest `unisolated`-family verdict."""
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["states"]["controller_install"] == "same_account"
    assert report["states"]["workspace"] == "same_account"
    assert report["verdict"] in ("unisolated", "incomplete")
    # No fake green: a same-account deployment never qualifies.
    assert report["verdict"] != "qualified"
    # No secrets: identities carry only mode/uid/gid numbers.
    assert set(report["zones"]["controller_install"]["identities"]["scripts"]) == {"mode", "uid", "gid"}


def test_missing_authority_is_cannot_inspect_not_failure(single_account_install: Path,
                                                         tmp_path: Path) -> None:
    """A missing authority root is an honest unknown (`cannot_inspect`), never a pass."""
    import shutil
    shutil.rmtree(single_account_install / "project-approvals")
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["states"]["approval_authority"] == "cannot_inspect"
    assert report["verdict"] == "incomplete"
    assert report["states"]["approval_authority"] not in ("verified", "same_account")


def test_read_only_roots_report_verified_without_claiming_other_account_contents(
        single_account_install: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Positive control: mode-000 roots (read-only to us) are `verified` with an honest unknown
    for the other account's contents — a kernel-observed distinct uid is recorded but never
    used as proof that the other zone's storage or CI job is separate."""
    # Simulate a foreign-owned root the only way a read-only probe can: deny ourselves
    # write access, then pin the *reported* uid to something else to prove the command
    # does not upgrade path distinctness or a declared uid into isolation evidence.
    authority = single_account_install / "project-approvals"
    pins = authority / "observer-pins.json"
    pins.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(deploy_qualify, "_stat_identity",
                        lambda path: {"mode": "0o400", "uid": 4242, "gid": 4242})
    monkeypatch.setattr(deploy_qualify, "_writable_any", lambda paths: False)
    report = deploy_qualify.qualify(str(tmp_path))
    assert report["states"]["approval_authority"] == "verified"
    observations = report["zones"]["approval_authority"]["observations"]
    assert observations["distinct_uid_observed"] is True
    assert observations["other_account_contents_uninspectable"] is True
    assert observations["self_declared_uid_used_as_evidence"] is False
    assert observations["path_distinctness_used_as_isolation_evidence"] is False


def test_unwritable_everything_without_distinct_uid_stays_qualified_only_on_writability(
        single_account_install: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The verdict `qualified` requires only honest writability evidence; uid equality with
    the running process is recorded as an unknown (`distinct_uid_observed: false`)."""
    # A complete authority (pins file present) so no root is missing.
    (single_account_install / "project-approvals" / "observer-pins.json").write_text(
        "{}", encoding="utf-8")
    monkeypatch.setattr(deploy_qualify, "_writable_any", lambda paths: False)
    report = deploy_qualify.qualify(str(tmp_path))
    assert set(report["states"].values()) == {"verified"}, report["states"]
    assert report["verdict"] == "qualified"
    for zone in deploy_qualify.ZONES:
        obs = report["zones"][zone]["observations"]
        assert obs["distinct_uid_observed"] is False
        assert obs["other_account_contents_uninspectable"] is False


def test_cli_emits_json_and_exact_state_sets(single_account_install: Path, tmp_path: Path,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    """The documented entry point emits the exact zone-state and verdict sets."""
    rc = deploy_qualify._run(type("A", (), {"repo": str(tmp_path), "pretty": False})())
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["zone_state_set"] == ["verified", "same_account", "cannot_inspect"]
    assert payload["verdict_set"] == ["qualified", "unisolated", "incomplete"]
    assert payload["states"]["controller_install"] == "same_account"


def test_trusted_checker_digests_cover_the_p9_p10_pin_set(single_account_install: Path,
                                                          tmp_path: Path) -> None:
    """The qualified digest surface is exactly the installed trusted-verifier pin set."""
    report = deploy_qualify.qualify(str(tmp_path))
    from lib import project_cli
    assert set(report["trusted_checker_digests"]) == {p.name for p in project_cli.checker_paths()}
    assert report["trusted_checker_problems"] == []

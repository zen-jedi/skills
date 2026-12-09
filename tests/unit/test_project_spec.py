"""Unit tests for `project_spec.dedicated_keys` signing-key inspection (P10.U3 `L189`)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib import project_spec
from lib.git_ops import LcbError


@pytest.fixture(name="approver_policy")
def _approver_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    monkeypatch.setattr(project_spec, "AUTHORITY", tmp_path / "no-authority")
    key = tmp_path / "approver"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "approver", "-f", str(key)], check=True)
    return {"approvers": ["owner " + key.with_suffix(".pub").read_text(encoding="utf-8").strip()]}


def test_signingkey_file_rejected_by_ssh_keygen_fails_closed(
    approver_policy: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    monkeypatch.chdir(tmp_path)
    text = tmp_path / "not-a-key.txt"
    text.write_text("this is not an ssh key\n", encoding="utf-8")
    git_run(repo, "config", "user.signingkey", str(text))
    with pytest.raises(LcbError) as caught:
        project_spec.dedicated_keys(approver_policy, repo)
    assert caught.value.code == "approval_invalid"
    assert caught.value.exit_code == project_spec.EXIT_POLICY_FAIL == 3
    assert "ssh-keygen cannot read the configured signing key" in caught.value.message


@pytest.mark.parametrize("value", ["key::ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAbCdEfGhIjKlMnOpQrStUvWxYz0123456789abcdefgh",
                                   "missing.pub", "ABCDEF0123456789"])
def test_signingkey_literal_or_missing_file_never_reaches_ssh_keygen(
    approver_policy: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    monkeypatch.chdir(tmp_path)
    git_run(repo, "config", "user.signingkey", value)
    project_spec.dedicated_keys(approver_policy, repo)

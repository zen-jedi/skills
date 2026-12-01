"""P0.U6: only a human-signed approval tag lifts stop_for_human; --allow-public-api does not."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from p0_helpers import (
    PYTEST_CMD,
    clean_env,
    git,
    lcb,
    make_repo,
    policy,
    read_scope,
    write_hook,
)

TARGET = ["--targets", "migrations/001.sql", "--verification-cmd", PYTEST_CMD]


def _keypair(tmp_path: Path, name: str) -> Path:
    keygen = shutil.which("ssh-keygen")
    if keygen is None:
        pytest.fail("ssh-keygen is required for approval signing (install openssh-client)")
    key = tmp_path / f"{name}_key"
    subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True)
    return key


def _sign_tag(repo: Path, key: Path | None, tag: str, message: str) -> None:
    if key is None:
        git(repo, "tag", "-a", "-m", message, tag)
        return
    subprocess.run(
        ["git", "-C", str(repo), "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}.pub",
         "tag", "-s", "-m", message, tag],
        env=clean_env(repo.parent / "home"), check=True, capture_output=True, text=True,
    )


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, Path, Path, str]:
    human = _keypair(tmp_path, "human")
    agent = _keypair(tmp_path, "agent")
    pub = (human.with_name(human.name + ".pub")).read_text(encoding="utf-8").strip()
    repo = make_repo(tmp_path, with_policy=policy(approvers=[f"human@example.com {pub}"]))
    rc, out = lcb(repo, "triage", *TARGET)
    assert rc == 4, out
    request = out.get("approval_request") or {}
    approval_id = request.get("id")
    assert isinstance(approval_id, str) and len(approval_id) >= 16, out
    return repo, human, agent, approval_id


def test_allow_public_api_flag_no_longer_lifts_stop(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, "triage", *TARGET, "--allow-public-api")
    assert rc == 4, out
    assert out.get("lane") == "stop_for_human", out


def test_approval_id_is_stable(setup: tuple[Path, Path, Path, str]) -> None:
    repo, _human, _agent, approval_id = setup
    _rc, out = lcb(repo, "triage", *TARGET, "--dry-run")
    assert (out.get("approval_request") or {}).get("id") == approval_id, out


@pytest.mark.parametrize("signer", ["agent", "unsigned", "wrong_id"])
def test_invalid_approvals_are_rejected(setup: tuple[Path, Path, Path, str], signer: str) -> None:
    repo, human, agent, approval_id = setup
    key = {"agent": agent, "unsigned": None, "wrong_id": human}[signer]
    msg_id = "0" * 64 if signer == "wrong_id" else approval_id
    _sign_tag(repo, key, f"lcb-approve/{signer}", f"lcb-approve {msg_id}")
    rc, out = lcb(repo, "triage", *TARGET, "--approval", f"lcb-approve/{signer}")
    assert rc == 3, out
    assert out.get("code") == "approval_invalid", out
    assert read_scope(repo)["lane"] == "stop_for_human"


def test_valid_approval_lifts_stop_and_unlocks_approved_target(setup: tuple[Path, Path, Path, str]) -> None:
    repo, human, _agent, approval_id = setup
    assert write_hook(repo, "migrations/001.sql")[0] == "deny"
    _sign_tag(repo, human, "lcb-approve/ok", f"lcb-approve {approval_id}")
    rc, out = lcb(repo, "triage", *TARGET, "--approval", "lcb-approve/ok")
    assert rc == 0, out
    assert read_scope(repo)["lane"] != "stop_for_human"
    assert write_hook(repo, "migrations/001.sql")[0] == "allow"

    git(repo, "tag", "-d", "lcb-approve/ok")
    assert write_hook(repo, "migrations/001.sql")[0] == "deny", "approval must be re-verified, not cached"


def test_release_with_valid_approval(setup: tuple[Path, Path, Path, str]) -> None:
    repo, human, _agent, approval_id = setup
    _sign_tag(repo, human, "lcb-approve/release", f"lcb-approve {approval_id}")
    rc, out = lcb(repo, "scope", "release", "--approval", "lcb-approve/release")
    assert rc == 0, out
    assert not (repo / ".lcb" / "scope.json").exists()

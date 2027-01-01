"""P0.U6: a signed approval counts only with an approver's own signature, and only in CI. Nothing unlocks a local write."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from p0_helpers import (
    PYTEST_CMD,
    clean_env,
    commit_all,
    git,
    lcb,
    make_repo,
    policy,
    read_scope,
    violation_codes,
    write,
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


def _ci(repo: Path) -> tuple[int, dict]:
    return lcb(repo, "guard", "--mode", "ci", "--base-ref", "HEAD~1")


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, Path, Path, str]:
    human = _keypair(tmp_path, "human")
    agent = _keypair(tmp_path, "agent")
    pub = (human.with_name(human.name + ".pub")).read_text(encoding="utf-8").strip()
    repo = make_repo(tmp_path, with_policy=policy(approvers=[f"human@example.com {pub}"]))
    write(repo, "migrations/001.sql", "create table t (id int, name text);\n")
    commit_all(repo, "migration")
    rc, out = _ci(repo)
    assert rc == 3 and "protected_path_modified" in violation_codes(out), out
    request = out.get("approval_request") or {}
    approval_id = request.get("id")
    assert isinstance(approval_id, str) and len(approval_id) >= 16, out
    return repo, human, agent, approval_id


@pytest.mark.parametrize("args", [
    ["triage", *TARGET, "--allow-public-api"],
    ["triage", *TARGET, "--pre-pmf"],
    ["triage", *TARGET, "--approval", "lcb-approve/x"],
    ["scope", "release", "--approval", "lcb-approve/x"],
], ids=["allow-public-api", "pre-pmf", "triage-approval", "release-approval"])
def test_the_options_of_the_stops_are_gone(tmp_path: Path, args: list[str]) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, *args)
    assert rc == 2, out
    assert not (repo / ".lcb" / "scope.json").exists()


def test_triage_warns_about_a_migration_and_does_not_unlock_it(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, "triage", *TARGET)
    assert rc == 0 and out["lane"] == "direct", out
    assert "public_api_or_migration_seam" in out["stop_criteria_triggered"], out
    assert any(w.startswith("public_api_or_migration_seam") for w in out["warnings"]), out
    assert "approval_request" not in out, out
    assert read_scope(repo)["allowed_paths"] == ["migrations/001.sql"]
    decision, reason = write_hook(repo, "migrations/001.sql")
    assert decision == "deny" and "protected" in reason and "human" in reason, reason


def test_approval_id_is_stable(setup: tuple[Path, Path, Path, str]) -> None:
    repo, _human, _agent, approval_id = setup
    _rc, out = _ci(repo)
    assert (out.get("approval_request") or {}).get("id") == approval_id, out


@pytest.mark.parametrize("signer", ["agent", "unsigned", "wrong_id"])
def test_invalid_approvals_are_rejected(setup: tuple[Path, Path, Path, str], signer: str) -> None:
    repo, human, agent, approval_id = setup
    key = {"agent": agent, "unsigned": None, "wrong_id": human}[signer]
    msg_id = "0" * 64 if signer == "wrong_id" else approval_id
    _sign_tag(repo, key, f"lcb-approve/{signer}", f"lcb-approve {msg_id}")
    rc, out = _ci(repo)
    assert rc == 3, out
    assert "protected_path_modified" in violation_codes(out) and "approval" not in out, out


def test_valid_approval_counts_in_ci_only_and_is_re_verified(setup: tuple[Path, Path, Path, str]) -> None:
    repo, human, _agent, approval_id = setup
    _sign_tag(repo, human, "lcb-approve/ok", f"lcb-approve {approval_id}")
    rc, out = _ci(repo)
    assert rc == 0, out
    rc, out = lcb(repo, "triage", *TARGET)
    assert rc == 0, out
    assert write_hook(repo, "migrations/001.sql")[0] == "deny", "a signed tag must not open a local write"

    git(repo, "tag", "-d", "lcb-approve/ok")
    rc, out = _ci(repo)
    assert rc == 3 and "protected_path_modified" in violation_codes(out), "approval must be re-verified, not cached"

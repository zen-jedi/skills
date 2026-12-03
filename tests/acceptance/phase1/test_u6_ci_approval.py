"""P1.U6: a human-signed tag can approve protected or policy changes in CI; approvals bind what was shown."""

from __future__ import annotations

import json
from pathlib import Path

import p1_helpers as h
import pytest

APPROVAL_CODES = {"protected_path_modified", "policy_modified"}


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, str, Path, Path]:
    human = h.keypair(tmp_path, "human")
    agent = h.keypair(tmp_path, "agent")
    pub = human.with_name(human.name + ".pub").read_text(encoding="utf-8").strip()
    repo = h.make_repo(tmp_path / "r", with_policy=h.policy(approvers=[f"human@example.com {pub}"]))
    base = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    h.git(repo, "checkout", "-q", "-b", "change")
    return repo, base, human, agent


def _ci(repo: Path, base: str) -> tuple[int, dict]:
    return h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify")


def _request_id(out: dict) -> str:
    request = out.get("approval_request") or {}
    assert isinstance(request.get("id"), str) and len(request["id"]) >= 16, out
    assert request.get("message") == f"lcb-approve {request['id']}", out
    return request["id"]


def test_signed_tag_approves_a_protected_change(setup: tuple[Path, str, Path, Path]) -> None:
    repo, base, human, _agent = setup
    h.write(repo, "migrations/001.sql", "create table t (id int, name text);\n")
    h.commit_all(repo, "migration")
    rc, out = _ci(repo, base)
    assert rc == 3 and "protected_path_modified" in h.violation_codes(out), out
    approval = _request_id(out)

    h.sign_tag(repo, human, "lcb-approve/m1", f"lcb-approve {approval}")
    rc, out = _ci(repo, base)
    assert rc == 0, out


def test_approval_does_not_cover_later_edits(setup: tuple[Path, str, Path, Path]) -> None:
    repo, base, human, _agent = setup
    h.write(repo, "migrations/001.sql", "create table t (id int, name text);\n")
    h.commit_all(repo, "migration")
    _rc, out = _ci(repo, base)
    h.sign_tag(repo, human, "lcb-approve/m1", f"lcb-approve {_request_id(out)}")

    h.write(repo, "migrations/001.sql", "drop table t;\n")
    h.commit_all(repo, "sneak in a different migration")
    rc, out = _ci(repo, base)
    assert rc == 3 and "protected_path_modified" in h.violation_codes(out), out


def test_agent_signed_tag_is_ignored(setup: tuple[Path, str, Path, Path]) -> None:
    repo, base, _human, agent = setup
    h.write(repo, ".lcb-policy.json", json.dumps(h.policy(protected_paths=["migrations/**", "src/**"])) + "\n")
    h.commit_all(repo, "tighten policy")
    _rc, out = _ci(repo, base)
    assert "policy_modified" in h.violation_codes(out), out
    h.sign_tag(repo, agent, "lcb-approve/p1", f"lcb-approve {_request_id(out)}")
    rc, out = _ci(repo, base)
    assert rc == 3 and "policy_modified" in h.violation_codes(out), out


def test_approval_waives_only_approvable_violations(setup: tuple[Path, str, Path, Path]) -> None:
    repo, base, human, _agent = setup
    h.write(repo, "migrations/001.sql", "create table t (id int, name text);\n")
    h.write(repo, "tests/test_app.py", "def test_f():\n    assert True\n")
    h.commit_all(repo, "migration plus weakened locked test")
    _rc, out = _ci(repo, base)
    h.sign_tag(repo, human, "lcb-approve/m2", f"lcb-approve {_request_id(out)}")
    rc, out = _ci(repo, base)
    assert rc == 3, out
    codes = h.violation_codes(out)
    assert "locked_test_modified" in codes and not codes & APPROVAL_CODES, out


def test_local_approval_id_binds_stop_criteria(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    _rc, with_oracle = h.lcb(repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd",
                             h.PYTEST_CMD, "--dry-run")
    _rc, without = h.lcb(repo, "triage", "--targets", "migrations/001.sql", "--dry-run")
    assert set(with_oracle["stop_criteria_triggered"]) != set(without["stop_criteria_triggered"])
    assert with_oracle["approval_request"]["id"] != without["approval_request"]["id"]

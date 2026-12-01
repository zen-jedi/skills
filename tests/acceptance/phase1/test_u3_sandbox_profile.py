"""P1.U3: lcb emits a Claude Code sandbox profile that turns the policy into OS-level write denials."""

from __future__ import annotations

import shutil
from pathlib import Path

import p1_helpers as h


def _profile(repo: Path) -> tuple[int, dict]:
    return h.lcb(repo, "sandbox-profile", "--harness", "claude")


def test_profile_denies_policy_paths_and_lcb_state(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = _profile(repo)
    assert rc == 0, out
    sandbox = out["settings"]["sandbox"]
    assert sandbox["enabled"] is True
    assert sandbox["allowUnsandboxedCommands"] is False
    assert sandbox["failIfUnavailable"] is True
    deny = set(out["settings"]["permissions"]["deny"])
    for rule in (
        "Edit(./migrations/**)",
        "Edit(./tests/test_app.py)",
        "Edit(./.lcb-policy.json)",
        "Edit(./.lcb/scope.json)",
        "Edit(./.git/lcb/**)",
    ):
        assert rule in deny, (rule, sorted(deny))


def test_only_state_commands_leave_the_sandbox(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = _profile(repo)
    assert rc == 0, out
    excluded = out["settings"]["sandbox"]["excludedCommands"]
    lcb_path = str(h.LCB.resolve())
    assert sorted(excluded) == sorted([f"python3 {lcb_path} triage *", f"python3 {lcb_path} scope *"]), excluded


def test_refuses_when_lcb_lives_inside_the_repo(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    shutil.copytree(h.LCB_ROOT / "scripts", repo / "tools" / "lcb")
    h.commit_all(repo, "vendor lcb")
    proc_rc, out = h.lcb_at(repo / "tools" / "lcb" / "lcb.py", repo, "sandbox-profile", "--harness", "claude")
    assert proc_rc == 3, out
    assert out.get("code") == "lcb_inside_repo", out


def test_requires_a_policy(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    rc, out = _profile(repo)
    assert rc == 3, out
    assert out.get("code") == "missing_policy", out


def test_state_commands_cannot_write_outside_lcb_dir(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    outside = tmp_path / "evil.json"
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD,
                    "--scope", str(outside))
    assert rc != 0, out
    assert not outside.exists()
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    rc, out = h.lcb(repo, "scope", "lock-tests", "--paths", "tests/test_app.py", "--scope", str(outside))
    assert rc != 0, out
    assert not outside.exists()

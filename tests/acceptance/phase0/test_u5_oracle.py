"""P0.U5: only policy-approved commands become the test command, and CI rejects empty oracles."""

from __future__ import annotations

from pathlib import Path

from p0_helpers import PY, PYTEST, lcb, make_repo, policy


def _ci(repo: Path) -> tuple[int, dict]:
    return lcb(repo, "guard", "--mode", "ci", "--base-ref", "HEAD", "--run-verify")


def test_command_outside_policy_is_refused(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, "prove-test", "--test", "tests/test_app.py", "--", PY, "-m", "unittest", "tests.test_app")
    assert rc == 3, out
    assert out.get("code") == "verify_command_not_allowed", out


def test_triage_rejects_verification_cmd_outside_policy(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    for cmd in ("true", f"{PY} -c pass"):
        rc, out = lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", cmd)
        assert rc == 3, (cmd, out)
        assert out.get("code") == "verify_command_not_allowed", out


def test_collect_only_is_an_empty_oracle(tmp_path: Path) -> None:
    collect = [*PYTEST, "-p", "no:cacheprovider", "--collect-only", "-q", "tests"]
    repo = make_repo(tmp_path, with_policy=policy(ci_commands=[collect], locked_tests=[]))
    rc, out = _ci(repo)
    assert rc == 3, out
    [failed] = [v for v in out["violations"] if v["code"] == "verify_failed"]
    assert "empty oracle" in failed["message"], out


def test_real_test_run_records_executed_count(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = _ci(repo)
    assert rc == 0, out
    assert out.get("tests_executed") == 1, out


def test_verify_is_gone(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, "verify", "--", *PYTEST, "tests")
    assert rc == 2 and out.get("code") == "cli_error", out
    assert not (repo / ".lcb").exists()

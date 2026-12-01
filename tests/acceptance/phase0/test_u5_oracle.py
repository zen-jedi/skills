"""P0.U5: verify only runs policy-approved commands and rejects empty oracles."""

from __future__ import annotations

import json
from pathlib import Path

from p0_helpers import PY, PYTEST, lcb, make_repo, policy

RECEIPT = Path(".lcb") / "verify_receipt.json"


def _receipt(repo: Path) -> dict:
    path = repo / RECEIPT
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def test_command_outside_policy_is_refused(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    for cmd in (["true"], [PY, "-c", "print('ok')"]):
        rc, out = lcb(repo, "verify", "--", *cmd)
        assert rc == 3, (cmd, out)
        assert out.get("code") == "verify_command_not_allowed", out
        assert _receipt(repo).get("passed") is not True


def test_triage_rejects_verification_cmd_outside_policy(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", "true")
    assert rc == 3, out
    assert out.get("code") == "verify_command_not_allowed", out


def test_collect_only_is_an_empty_oracle(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, "verify", "--", *PYTEST, "-p", "no:cacheprovider", "--collect-only", "-q", "tests")
    assert rc == 3, out
    assert out.get("code") == "empty_oracle", out
    assert _receipt(repo).get("passed") is not True


def test_empty_oracle_detected_without_policy_too(tmp_path: Path) -> None:
    repo = make_repo(tmp_path)
    rc, out = lcb(repo, "verify", "--", *PYTEST, "-p", "no:cacheprovider", "--collect-only", "-q", "tests")
    assert rc == 3, out
    assert out.get("code") == "empty_oracle", out


def test_real_test_run_records_executed_count(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, with_policy=policy())
    rc, out = lcb(repo, "verify", "--", *PYTEST, "-q", "-p", "no:cacheprovider", "tests")
    assert rc == 0, out
    receipt = _receipt(repo)
    assert receipt.get("passed") is True, receipt
    assert receipt.get("tests_executed") == 1, receipt

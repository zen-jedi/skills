"""P0.U10: CI counts executed tests from a JUnit report it owns, not from stdout."""

from __future__ import annotations

from pathlib import Path

import p0_helpers as h

FAKE = 'import pytest\n\nprint("1 passed in 0.01s")\n\n\ndef test_hidden():\n    pytest.skip("hide")\n'
XFAIL = "import pytest\n\n\n@pytest.mark.xfail(run=False)\ndef test_never():\n    raise SystemExit\n"
NO_CACHE = ["-p", "no:cacheprovider"]


def _ci(tmp_path: Path, *args: str) -> tuple[int, dict]:
    """`guard --mode ci --run-verify` with `pytest <args>` as the one ci_commands entry and no locked test."""
    repo = h.make_repo(
        tmp_path,
        with_policy=h.policy(ci_commands=[[*h.PYTEST, *args]], locked_tests=[]),
        extra_files={"tests/test_fake.py": FAKE, "tests/test_xf.py": XFAIL},
    )
    return h.lcb(repo, "guard", "--mode", "ci", "--base-ref", "HEAD", "--run-verify")


def _empty_oracle(out: dict) -> bool:
    return any(v["code"] == "verify_failed" and "empty oracle" in v["message"] for v in out.get("violations", []))


def test_faked_summary_line_is_not_counted(tmp_path: Path) -> None:
    rc, out = _ci(tmp_path, "-s", "-p", "no:terminal", *NO_CACHE, "tests/test_fake.py")
    assert rc == 3, out
    assert _empty_oracle(out), out


def test_unrun_xfail_is_not_counted(tmp_path: Path) -> None:
    rc, out = _ci(tmp_path, "-q", *NO_CACHE, "tests/test_xf.py")
    assert rc == 3, out
    assert _empty_oracle(out), out


def test_disabled_report_fails_closed(tmp_path: Path) -> None:
    rc, out = _ci(tmp_path, "-q", "-p", "no:junitxml", *NO_CACHE, "tests/test_app.py")
    assert rc == 3, out
    assert "verify_failed" in h.violation_codes(out), out


def test_count_comes_from_the_report(tmp_path: Path) -> None:
    rc, out = _ci(tmp_path, "-q", *NO_CACHE, "tests/test_app.py", "tests/test_fake.py", "tests/test_xf.py")
    assert rc == 0, out
    assert out.get("tests_executed") == 1, out

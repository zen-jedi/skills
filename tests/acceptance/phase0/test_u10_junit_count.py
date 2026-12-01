"""P0.U10: verify counts executed tests from a JUnit report it owns, not from stdout."""

from __future__ import annotations

import json
from pathlib import Path

import p0_helpers as h

FAKE = 'import pytest\n\nprint("1 passed in 0.01s")\n\n\ndef test_hidden():\n    pytest.skip("hide")\n'
XFAIL = "import pytest\n\n\n@pytest.mark.xfail(run=False)\ndef test_never():\n    raise SystemExit\n"
NO_CACHE = ["-p", "no:cacheprovider"]


def _repo(tmp_path: Path) -> Path:
    return h.make_repo(
        tmp_path,
        with_policy=h.policy(),
        extra_files={"tests/test_fake.py": FAKE, "tests/test_xf.py": XFAIL},
    )


def _receipt(repo: Path) -> dict:
    path = repo / ".lcb" / "verify_receipt.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def test_faked_summary_line_is_not_counted(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST, "-s", "-p", "no:terminal", *NO_CACHE, "tests/test_fake.py")
    assert rc == 3, out
    assert out.get("code") == "empty_oracle", out
    assert _receipt(repo).get("passed") is not True


def test_unrun_xfail_is_not_counted(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST, "-q", *NO_CACHE, "tests/test_xf.py")
    assert rc == 3, out
    assert out.get("code") == "empty_oracle", out


def test_disabled_report_fails_closed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST, "-q", "-p", "no:junitxml", *NO_CACHE, "tests/test_app.py")
    assert rc == 3, out
    assert _receipt(repo).get("passed") is not True


def test_count_comes_from_the_report(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    rc, out = h.lcb(
        repo, "verify", "--", *h.PYTEST, "-q", *NO_CACHE,
        "tests/test_app.py", "tests/test_fake.py", "tests/test_xf.py",
    )
    assert rc == 0, out
    receipt = _receipt(repo)
    assert receipt.get("passed") is True, receipt
    assert receipt.get("tests_executed") == 1, receipt

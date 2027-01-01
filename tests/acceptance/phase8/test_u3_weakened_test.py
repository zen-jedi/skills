"""P8.U3: `guard` no longer judges whether a change weakens an unlocked test (docs/adr/0004-what-stays.md).

What stays from the unit: a locked test that changes is reported once, as `locked_test_modified`.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))

import p1_helpers as h  # noqa: E402

CALC = "def add(a, b):\n    return a + b\n"
ONE_TEST = "from src.calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
BASE_TEST = ONE_TEST + "\n\ndef test_zero():\n    assert add(0, 0) == 0\n"
REL = "tests/test_calc.py"


def _repo(tmp_path: Path) -> tuple[Path, str]:
    """A fixture whose policy locks `tests/test_app.py`, and its base commit."""
    repo = h.make_repo(tmp_path, with_policy=h.policy(), extra_files={"src/calc.py": CALC, REL: BASE_TEST})
    return repo, h.git(repo, "rev-parse", "HEAD").stdout.strip()


def test_deleting_an_unlocked_test_is_not_refused(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path)
    rc, out = h.lcb(repo, "triage", "--targets", "src/calc.py", "--verification-cmd", h.PYTEST_CMD,
                    "--allowed-paths", "src/**", "tests/**")
    assert rc == 0, out
    h.write(repo, REL, ONE_TEST)
    rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc == 0 and out["violations"] == [] and out["changed_files"] == [REL], out
    h.commit_all(repo, "drop a test")
    assert h.lcb(repo, "scope", "release")[0] == 0
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 0 and out["violations"] == [] and out["changed_files"] == [REL], out


def test_scope_locked_test_is_reported_once(tmp_path: Path) -> None:
    """Under a scope, a file in `locked_test_paths` is `locked_test_modified` only."""
    repo, _ = _repo(tmp_path)
    rc, out = h.lcb(repo, "triage", "--targets", "src/calc.py", "--verification-cmd", h.PYTEST_CMD,
                    "--allowed-paths", "src/**", "tests/**", "--locked-tests", REL)
    assert rc == 0, out
    h.write(repo, REL, ONE_TEST)
    rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc == 3 and [v["code"] for v in out["violations"]] == ["locked_test_modified"], out


def test_policy_locked_test_is_reported_once_in_ci(tmp_path: Path) -> None:
    """In CI, a file in the base policy's `locked_tests` is `locked_test_modified` only."""
    repo, base = _repo(tmp_path)
    h.write(repo, "tests/test_app.py", "def test_f():\n    assert True\n")
    h.commit_all(repo, "change")
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 3 and [v["code"] for v in out["violations"]] == ["locked_test_modified"], out

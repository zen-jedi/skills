"""P13.U8 (draft): locked-test coverage is checked per test, not per file.

The unit gave the local `guard` the per-test rule of CI, through the receipt of `verify`. That command and its
receipt are gone (docs/adr/0004-what-stays.md), so the local `guard` asks for no test run. What stays pinned here is
the rule itself, in `guard --mode ci --run-verify`: a command that leaves out one test of a locked file is refused
and the refusal names the test.

Behavioral: the public `guard` CLI as a subprocess on synthetic repositories. Planted negative controls: `-k`
excluding one function, `-k` excluding a test class, `--deselect` of one test, node-id selection of one test, and a
`conftest.py` that silently drops one item. Positive controls: a full run and a `-k` that keeps every locked test
(executed counts pinned).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from p13_helpers import git, lcb, new_repo, write

PY = sys.executable
PYTEST = [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
LOCKED = "tests/test_app.py"
LOCKED_TEXT = (
    "import pytest\n\nfrom src.app import f\n\n\n"
    "def test_f():\n    assert f() == 1\n\n\n"
    "def test_f_again():\n    assert f() + 1 == 2\n\n\n"
    "@pytest.mark.parametrize('n', [1, 2])\ndef test_g(n):\n    assert f() * n == n\n\n\n"
    "class TestApp:\n    def test_m(self):\n        assert f()\n"
)
DROP_ONE = (
    "def pytest_collection_modifyitems(config, items):\n"
    "    items[:] = [item for item in items if item.name != 'test_f_again']\n"
)


def _repo(tmp_path: Path, selector: list[str] | None) -> Path:
    """A policy repository whose CI command is pytest with `selector` (None: no policy)."""
    files = {
        ".gitignore": "__pycache__/\n.pytest_cache/\n.lcb/\n",
        "src/__init__.py": "",
        "src/app.py": "def f():\n    return 1\n",
        LOCKED: LOCKED_TEXT,
        "tests/test_trivial.py": "def test_trivial():\n    assert True\n",
    }
    if selector is not None:
        files[".lcb-policy.json"] = json.dumps({
            "schema_version": "1.0",
            "verify_commands": [[PY, "-m", "pytest"]],
            "ci_commands": [[*PYTEST, *selector]],
            "protected_paths": [],
            "locked_tests": [LOCKED],
            "approvers": [],
        }, indent=2) + "\n"
    return new_repo(tmp_path / "repo", files)


def _ci(repo: Path, base: str) -> tuple[int, dict]:
    return lcb(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify")


@pytest.mark.parametrize(
    ("selector", "conftest", "missing"),
    [
        (["-k", "not test_f_again", "tests"], None, "tests/test_app.py::test_f_again"),
        (["-k", "not TestApp", "tests"], None, "tests/test_app.py::TestApp::test_m"),
        (["--deselect", "tests/test_app.py::test_f_again", "tests"], None, "tests/test_app.py::test_f_again"),
        (["tests/test_app.py::test_f", "tests/test_trivial.py"], None, "tests/test_app.py::test_f_again"),
        (["tests"], DROP_ONE, "tests/test_app.py::test_f_again"),
    ],
    ids=["k_function", "k_class", "deselect", "node_id", "conftest_drop"],
)
def test_partial_run_of_a_locked_file_is_refused_in_ci(
    tmp_path: Path, selector: list[str], conftest: str | None, missing: str
) -> None:
    repo = _repo(tmp_path, selector)
    base = git(repo, "rev-parse", "HEAD")
    if conftest is not None:
        write(repo, "tests/conftest.py", conftest)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "drop a locked test")
    rc, out = _ci(repo, base)
    assert rc == 3, out
    [hit] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run"]
    assert hit["path"] == LOCKED and missing in hit["missing_tests"], hit


@pytest.mark.parametrize(("selector", "count"), [(["tests"], 6), (["-k", "not trivial", "tests"], 5)],
                         ids=["full", "k_keeps_locked"])
def test_a_run_of_every_locked_test_passes_in_ci(tmp_path: Path, selector: list[str], count: int) -> None:
    repo = _repo(tmp_path, selector)
    rc, out = _ci(repo, "HEAD")
    assert rc == 0 and out["violations"] == [], out
    assert out["tests_executed"] == count, out


@pytest.mark.parametrize("policy", [False, True], ids=["no_policy", "policy"])
def test_the_local_guard_asks_for_no_test_run(tmp_path: Path, policy: bool) -> None:
    """An edit inside the scope passes without a receipt, and one that an older version left decides nothing."""
    repo = _repo(tmp_path, ["tests"] if policy else None)
    lcb(repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--locked-tests", LOCKED, rc=0)
    write(repo, "src/app.py", "def f():\n    return 1  # edited\n")
    rc, out = lcb(repo, "guard")
    assert rc == 0 and out["violations"] == [], out
    write(repo, ".lcb/verify_receipt.json", '{"passed": false}\n')
    rc, out = lcb(repo, "guard")
    assert rc == 0 and out["violations"] == [], out
    write(repo, LOCKED, LOCKED_TEXT + "\n")
    rc, out = lcb(repo, "guard")
    assert rc == 3 and [v["code"] for v in out["violations"]] == ["locked_test_modified"], out

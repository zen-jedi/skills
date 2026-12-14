"""P13.U8 (draft): local `guard` checks locked-test coverage per test, not per file, without `verification_cmd`.

Closes FOLLOWUPS line 245 (P11.U1 review): under an active scope with no `verification_cmd`,
`scope_rules.oracle_problem` accepts a receipt when every locked file appears in `executed_test_files`, so
`-k` / `--deselect` / a node-id selection / a `conftest.py` that drops one test of a locked file that defines
several still passes locally, while CI (`ci_guard._locked_test_violations`) requires every test. P13.U8 records
the executed node ids in the receipt (`executed_tests`) and requires every test that CI's static inventory
(`ci_guard._static_tests` on the locked file's copy at the locked base) lists.

Behavioral: the public `lcb.py verify` and `guard` CLI as subprocesses on synthetic repositories.

Planted negative controls (RED on the pre-P13.U8 code): `-k` excluding one function, `-k` excluding a test class,
`--deselect` of one test, node-id selection of one test, and a `conftest.py` that silently drops one item,
each with and without a policy; the new receipt field. Positive regression controls (pass before and after):
a full run (executed count pinned), a `-k` that keeps every locked test, and `verify -- true` still refused.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from p13_helpers import lcb, new_repo, write

PY = sys.executable
PYTEST = [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
LOCKED = "tests/test_app.py"
APP = "def f():\n    return 1\n"
LOCKED_TEXT = (
    "import pytest\n\nfrom src.app import f\n\n\n"
    "def test_f():\n    assert f() == 1\n\n\n"
    "def test_f_again():\n    assert f() + 1 == 2\n\n\n"
    "@pytest.mark.parametrize('n', [1, 2])\ndef test_g(n):\n    assert f() * n == n\n\n\n"
    "class TestApp:\n    def test_m(self):\n        assert f()\n"
)
TRIVIAL = "def test_trivial():\n    assert True\n"
ALL_LOCKED_IDS = [
    "tests/test_app.py::TestApp::test_m",
    "tests/test_app.py::test_f",
    "tests/test_app.py::test_f_again",
    "tests/test_app.py::test_g[1]",
    "tests/test_app.py::test_g[2]",
]
DROP_ONE = (
    "def pytest_collection_modifyitems(config, items):\n"
    "    items[:] = [item for item in items if item.name != 'test_f_again']\n"
)


def _policy() -> dict:
    return {
        "schema_version": "1.0",
        "verify_commands": [[PY, "-m", "pytest"]],
        "ci_commands": [[*PYTEST, "tests"]],
        "protected_paths": [],
        "locked_tests": [LOCKED],
        "approvers": [],
    }


def _repo(tmp_path: Path, *, policy: bool) -> Path:
    files = {
        ".gitignore": "__pycache__/\n.pytest_cache/\n.lcb/\n",
        "src/__init__.py": "",
        "src/app.py": APP,
        LOCKED: LOCKED_TEXT,
    }
    if policy:
        files[".lcb-policy.json"] = json.dumps(_policy(), indent=2) + "\n"
    repo = new_repo(tmp_path / "repo", files)
    lcb(repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--locked-tests", LOCKED, rc=0)
    scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    assert scope["verification_cmd"] is None and scope["locked_test_paths"] == [LOCKED], scope
    write(repo, "src/app.py", "def f():\n    return 1  # edited\n")
    write(repo, "tests/test_trivial.py", TRIVIAL)
    return repo


def _codes(out: dict) -> set[str]:
    return {str(v.get("code")) for v in out.get("violations", [])}


@pytest.mark.parametrize("policy", [False, True], ids=["no_policy", "policy"])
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
def test_partial_run_of_a_locked_file_does_not_satisfy_guard(
    tmp_path: Path, policy: bool, selector: list[str], conftest: str | None, missing: str
) -> None:
    repo = _repo(tmp_path, policy=policy)
    if conftest is not None:
        write(repo, "tests/conftest.py", conftest)
    _, out_v = lcb(repo, "verify", "--", *PYTEST, *selector, rc=0)
    assert out_v["passed"] is True and LOCKED in out_v["executed_test_files"], out_v  # the file-level rule is met
    rc, out = lcb(repo, "guard")
    assert rc == 3 and "stale_or_missing_verify_receipt" in _codes(out), out
    assert out.get("verify_fresh") is False, out
    assert missing in json.dumps(out), "the refusal must name the locked test that did not run"


@pytest.mark.parametrize("policy", [False, True], ids=["no_policy", "policy"])
def test_receipt_records_executed_node_ids(tmp_path: Path, policy: bool) -> None:
    repo = _repo(tmp_path, policy=policy)
    _, out = lcb(repo, "verify", "--", *PYTEST, "tests", rc=0)
    receipt = json.loads((repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    assert receipt["executed_tests"] == [*ALL_LOCKED_IDS, "tests/test_trivial.py::test_trivial"], receipt
    assert out["executed_tests"] == receipt["executed_tests"], out
    if not policy:  # a policy's verify_commands refuses `true`
        _, out_true = lcb(repo, "verify", "--", "true", rc=0)
        assert out_true["executed_tests"] is None, out_true


@pytest.mark.parametrize("policy", [False, True], ids=["no_policy", "policy"])
def test_full_run_still_satisfies_guard(tmp_path: Path, policy: bool) -> None:
    """Positive regression control with the executed count."""
    repo = _repo(tmp_path, policy=policy)
    _, out_v = lcb(repo, "verify", "--", *PYTEST, "tests", rc=0)
    assert out_v["tests_executed"] == 6, out_v
    rc, out = lcb(repo, "guard")
    assert rc == 0 and out.get("verify_fresh") is True, out


def test_selection_that_keeps_every_locked_test_still_satisfies_guard(tmp_path: Path) -> None:
    """Positive regression control: selection is allowed when it covers every locked test."""
    repo = _repo(tmp_path, policy=False)
    _, out_v = lcb(repo, "verify", "--", *PYTEST, "-k", "not trivial", "tests", rc=0)
    assert out_v["tests_executed"] == 5, out_v
    rc, out = lcb(repo, "guard")
    assert rc == 0 and out.get("verify_fresh") is True, out


def test_verify_true_is_still_refused(tmp_path: Path) -> None:
    """Positive regression control: the P11.U1 `tests_executed >= 1` rule is unchanged."""
    repo = _repo(tmp_path, policy=False)
    lcb(repo, "verify", "--", "true", rc=0)
    rc, out = lcb(repo, "guard")
    assert rc == 3 and "stale_or_missing_verify_receipt" in _codes(out), out

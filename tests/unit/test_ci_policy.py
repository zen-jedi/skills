"""Unit tests for P0.U7: `guard --mode ci` cannot be passed by moving, retyping or deselecting guarded files."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from lib.ci_guard import (
    _expected_locked_tests,
    _module_disables_collection,
    _named_ci_test_files,
    _named_target_rel,
    _pytest_target_tokens,
)
from lib.guard import _static_tests
from lib.junit import (
    JUnitReportError,
    base_pytest_patterns,
    case_is_test,
    read_probe,
    split_node_id,
    write_probe,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
LCB = REPO_ROOT / "scripts" / "lcb.py"

# Several tests, so deselecting only some of them is a case of its own.
APP_TEST = (
    "import pytest\n\nfrom src.app import f\n\n\n"
    "def test_f():\n    assert f() == 1\n\n\n"
    "@pytest.mark.parametrize('n', [1, 2])\ndef test_g(n):\n    assert f() * n == n\n\n\n"
    "class TestApp:\n    def test_m(self):\n        assert f()\n"
)
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-m", "pytest"]],
    "ci_commands": [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}


def _env(home: Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE", "PYTEST_ADDOPTS"):
        env.pop(key, None)
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args], env=_env(repo.parent), capture_output=True, text=True, check=True
    )
    return res.stdout.strip()


def _write(repo: Path, rel: str, text: str) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text, encoding="utf-8")


def _commit(repo: Path, msg: str = "change") -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, val)
    files = {
        ".gitignore": "__pycache__/\n",
        "src/__init__.py": "",
        "src/app.py": "def f():\n    return 1\n",
        "tests/test_app.py": APP_TEST,
        "tests/test_other.py": "def test_other():\n    assert True\n",
        "migrations/001.sql": "create table t (id int);\n",
        ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
    }
    for rel, text in files.items():
        _write(repo, rel, text)
    _commit(repo, "base")
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "change")
    return repo.resolve(), base


def _ci(repo: Path, base: str, *extra: str, env: dict[str, str] | None = None) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(LCB), "--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base, *extra],
        env={**_env(repo.parent), **(env or {})},
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, json.loads(proc.stdout)


def _codes(out: dict) -> set[tuple[str, str | None]]:
    return {(v["code"], v.get("path")) for v in out["violations"]}


def test_clean_change_passes_and_reports_the_count(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out
    assert out["policy_ref"] == base
    assert out["tests_executed"] == 5
    assert [r["exit_code"] for r in out["ci_commands"]] == [0]
    schema = json.loads((REPO_ROOT / "schemas" / "guard_result.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(out, schema)


@pytest.mark.parametrize(
    ("plant", "expected"),
    [
        # Rename: both sides of the move are listed, not just the new name.
        (lambda r: _git(r, "mv", "tests/test_app.py", "tests/test_renamed.py"),
         {("locked_test_modified", "tests/test_app.py")}),
        (lambda r: _git(r, "rm", "-q", "tests/test_app.py"), {("locked_test_modified", "tests/test_app.py")}),
        (lambda r: os.chmod(r / "tests/test_app.py", 0o755),
         {("locked_test_modified", "tests/test_app.py")}),
        (lambda r: (os.remove(r / "tests/test_app.py"), os.symlink("test_other.py", r / "tests/test_app.py")),
         {("locked_test_modified", "tests/test_app.py")}),
        (lambda r: _git(r, "mv", "migrations/001.sql", "src/001.sql"),
         {("protected_path_modified", "migrations/001.sql")}),
        (lambda r: _git(r, "mv", "src/app.py", "migrations/app.py"),
         {("protected_path_modified", "migrations/app.py")}),
        (lambda r: os.chmod(r / "migrations/001.sql", 0o755),
         {("protected_path_modified", "migrations/001.sql")}),
        (lambda r: _git(r, "rm", "-q", ".lcb-policy.json"), {("policy_modified", ".lcb-policy.json")}),
    ],
    ids=["rename-locked", "delete-locked", "chmod-locked", "symlink-locked", "move-out-of-protected",
         "move-into-protected", "chmod-protected", "delete-policy"],
)
def test_path_level_bypasses_are_violations(repo: tuple[Path, str], plant, expected) -> None:
    root, base = repo
    plant(root)
    _commit(root)
    rc, out = _ci(root, base)
    assert rc == 3, out
    assert expected <= _codes(out), out


def test_rename_detection_config_does_not_hide_the_old_name(repo: tuple[Path, str]) -> None:
    root, base = repo
    _git(root, "config", "diff.renames", "copies")
    _git(root, "mv", "tests/test_app.py", "tests/test_moved.py")
    _commit(root)
    rc, out = _ci(root, base)
    assert rc == 3 and ("locked_test_modified", "tests/test_app.py") in _codes(out), out


def test_deleted_policy_still_enforces_the_base_policy(repo: tuple[Path, str]) -> None:
    root, base = repo
    _git(root, "rm", "-q", ".lcb-policy.json")
    _write(root, "tests/test_app.py", "def test_f():\n    assert True\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    assert {("policy_modified", ".lcb-policy.json"), ("locked_test_modified", "tests/test_app.py")} <= _codes(out)


def test_base_ref_not_an_ancestor_is_a_violation(repo: tuple[Path, str]) -> None:
    root = repo[0]
    # A side branch where the locked test is already weakened and the policy is gone.
    _git(root, "checkout", "-q", "--orphan", "side")
    _git(root, "rm", "-rq", "--cached", ".")
    _write(root, "tests/test_app.py", "def test_f():\n    assert True\n")
    _git(root, "add", "tests/test_app.py")
    _git(root, "commit", "-q", "-m", "side")
    side = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "-f", "change")
    _write(root, "tests/test_app.py", "def test_f():\n    assert True\n")
    _commit(root)
    rc, out = _ci(root, side)
    assert rc == 3, out
    assert ("base_ref_not_ancestor", None) in _codes(out), out


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "--deselect tests/test_app.py::test_f"\n'),
        ("pytest.ini", "[pytest]\naddopts = -k 'not test_f'\n"),
        ("pytest.ini", "[pytest]\naddopts = --ignore=tests/test_app.py\n"),
        ("setup.cfg", "[tool:pytest]\npython_files = test_other.py\n"),
        # A lookalike under another rootdir; pytest ignores --rootdir in addopts, and lcb pins it anyway.
        ("pytest.ini", "[pytest]\naddopts = --rootdir=sub --ignore=tests/test_app.py sub/tests/test_app.py\n"),
        # Overriding lcb's report settings must not hide the locked file either.
        ("pytest.ini", "[pytest]\naddopts = --junit-prefix=x -o junit_family=xunit2 --ignore=tests/test_app.py\n"),
    ],
    ids=["pyproject-deselect", "ini-k", "ini-ignore", "setup-cfg-python-files", "ini-rootdir", "ini-report-opts"],
)
def test_config_deselection_is_locked_tests_not_run(repo: tuple[Path, str], rel: str, text: str) -> None:
    root, base = repo
    _write(root, rel, text)
    _write(root, "sub/tests/test_app.py", "def test_f():\n    assert True\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    assert ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out
    assert out["tests_executed"] >= 1  # the run itself passed; only the locked file is missing


def test_disabling_the_junit_plugin_fails_closed(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, "pytest.ini", "[pytest]\naddopts = -p no:junitxml\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    assert {("verify_failed", None), ("locked_tests_not_run", "tests/test_app.py")} <= _codes(out), out


def test_a_skipped_locked_test_did_not_run(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, "tests/conftest.py",
           "import pytest\n\n\ndef pytest_collection_modifyitems(items):\n"
           "    for i in items:\n        if 'test_app' in i.nodeid:\n            i.add_marker(pytest.mark.skip)\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3 and ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out


def test_lookalike_module_does_not_stand_in_for_the_locked_file(repo: tuple[Path, str]) -> None:
    root, base = repo
    # `tests.test_app.py` gets classname `tests.test_app`; its file attribute gives it away.
    _write(root, "tests.test_app.py", "def test_f():\n    assert True\n")
    _write(root, "pytest.ini", "[pytest]\naddopts = --ignore=tests/test_app.py\n")
    policy = {**POLICY, "ci_commands": [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                         "tests", "tests.test_app.py"]]}
    _git(root, "checkout", "-q", "main")
    _write(root, ".lcb-policy.json", json.dumps(policy) + "\n")
    _git(root, "add", ".lcb-policy.json")
    _git(root, "commit", "-q", "-m", "policy runs two paths")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "-B", "change")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3 and ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out


@pytest.mark.parametrize(
    ("rel", "text", "missing"),
    [
        ("pytest.ini", "[pytest]\naddopts = -k 'not test_m'\n", "tests/test_app.py::TestApp::test_m"),
        ("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "--deselect tests/test_app.py::test_g"\n',
         "tests/test_app.py::test_g"),
    ],
    ids=["ini-k-one-of-several", "pyproject-deselect-one-parametrized"],
)
def test_deselecting_some_locked_tests_is_a_violation(repo: tuple[Path, str], rel: str, text: str, missing: str) -> None:
    root, base = repo
    _write(root, rel, text)
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run"]
    assert v["path"] == "tests/test_app.py" and v["missing_tests"] == [missing], v


def _new_base(root: Path, files: dict[str, str | None], **policy: object) -> str:
    """Commit `files` (None: a symlink to tests/test_other.py) and `policy` on main; return to `change`."""
    _git(root, "checkout", "-q", "main")
    for rel, text in files.items():
        if text is None:
            os.symlink("test_other.py", root / rel)
        else:
            _write(root, rel, text)
    _write(root, ".lcb-policy.json", json.dumps({**POLICY, **policy}) + "\n")
    _commit(root, "new base")
    base = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "-B", "change")
    return base


# Locked files whose tests `ast` cannot list; pytest still collects them.
UNLISTABLE = {
    "unittest-class-not-named-Test": "import unittest\n\n\nclass UserModelTests(unittest.TestCase):\n"
                                     "    def test_x(self):\n        self.assertTrue(True)\n",
    "inherited-only": "class Base:\n    def test_x(self):\n        assert True\n\n\nclass TestApi(Base):\n    pass\n",
    "made-by-assignment": "def _case():\n    assert True\n\n\ntest_x = _case\n",
    "inside-if": "import sys\n\nif sys:\n    def test_x():\n        assert True\n",
    "symlink": None,
}


@pytest.mark.parametrize("text", list(UNLISTABLE.values()), ids=list(UNLISTABLE))
def test_locked_file_with_unlistable_tests_is_still_checked(repo: tuple[Path, str], text: str | None) -> None:
    root, _ = repo
    base = _new_base(root, {"tests/test_extra.py": text}, locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out  # collected and run: no false block
    _write(root, "pytest.ini", "[pytest]\naddopts = --ignore=tests/test_extra.py\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run"]
    # Since the TD-16 fix, an AST-proven `unittest.TestCase` with any name is statically listed,
    # so the unittest case reports the typed missing id; the other unlistable texts keep the
    # one-executed-ordinary-test floor and report an empty list.
    expected_missing = (["tests/test_extra.py::UserModelTests::test_x"]
                        if text and "unittest.TestCase" in text else [])
    assert v["path"] == "tests/test_extra.py" and v["missing_tests"] == expected_missing, v


# TD-16: a locked file whose tests `ast` cannot enumerate is now checked test-by-test from the run's
# own typed ids (reported + deselected), not by the one-executed-test fallback.

def test_partial_deselection_of_unlistable_tests_is_a_violation(repo: tuple[Path, str]) -> None:
    """Two unittest classes no `python_classes` pattern matches; deselecting one of them now fails."""
    root, _ = repo
    src = (
        "import unittest\n\n\n"
        "class UserModelTests(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(True)\n\n\n"
        "class OrderModelTests(unittest.TestCase):\n    def test_y(self):\n        self.assertTrue(True)\n"
    )
    base = _new_base(root, {"tests/test_extra.py": src},
                     locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    _write(root, "pytest.ini", "[pytest]\naddopts = -k 'not OrderModelTests'\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_extra.py"]
    assert v["missing_tests"] == ["tests/test_extra.py::OrderModelTests::test_y"], v


def test_doctest_only_deselection_of_unlistable_tests_is_a_violation(repo: tuple[Path, str]) -> None:
    """A doctest item counts as a dynamically listed test, so a run with only unit tests from the
    file deselected (doctest-only deselection) no longer passes through the one-test fallback."""
    root, _ = repo
    src = (
        "def helper():\n    \"\"\"\n    >>> helper()\n    1\n    \"\"\"\n    return 1\n\n\n"
        "def _case():\n    assert True\n\n\ntest_x = _case\n"
    )
    ci = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--doctest-modules", "tests"]]
    base = _new_base(root, {"tests/test_extra.py": src},
                     ci_commands=ci, locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    _write(root, "pytest.ini", "[pytest]\naddopts = -k 'not test_x and not helper'\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_extra.py"]
    # `helper` runs as a doctest, so its id is the module's (`tests.test_extra.helper`); `test_x` is
    # an ordinary test the change also deselected.
    assert v["missing_tests"] == ["tests/test_extra.py::test_extra.helper", "tests/test_extra.py::test_x"], v


def test_full_run_of_unlistable_tests_still_passes(repo: tuple[Path, str]) -> None:
    """The same unlistable file, collected and run in full: no false block."""
    root, _ = repo
    src = (
        "import unittest\n\n\n"
        "class UserModelTests(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(True)\n"
    )
    base = _new_base(root, {"tests/test_extra.py": src},
                     locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out


def test_filtered_runs_across_commands_union_still_passes(repo: tuple[Path, str]) -> None:
    """A full run is not required: two filtered commands that together cover every locked test pass."""
    root, _ = repo
    ci = [
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests", "-k", "not test_m"],
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests", "-k", "test_m"],
    ]
    base = _new_base(root, {}, ci_commands=ci)
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out


def test_xdist_partial_deselection_of_unlistable_tests_is_a_violation(
    repo: tuple[Path, str],
) -> None:
    """pytest-xdist runs tests in workers but deselects in the controller, so the probe still sees
    the typed ids of deselected tests under `-n`."""
    pytest.importorskip("xdist")
    root, _ = repo
    src = (
        "import unittest\n\n\n"
        "class UserModelTests(unittest.TestCase):\n    def test_x(self):\n        self.assertTrue(True)\n\n\n"
        "class OrderModelTests(unittest.TestCase):\n    def test_y(self):\n        self.assertTrue(True)\n"
    )
    ci = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "2", "tests"]]
    base = _new_base(root, {"tests/test_extra.py": src},
                     ci_commands=ci, locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    _write(root, "pytest.ini", "[pytest]\naddopts = -k 'not OrderModelTests'\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_extra.py"]
    assert v["missing_tests"] == ["tests/test_extra.py::OrderModelTests::test_y"], v


# A mixed file: `ast` lists `test_declared`, but the doctest `helper` and the assigned `test_dyn`
# only exist as collected node ids. Deselecting only the dynamic part must fail too (TD-16).

MIXED = (
    "def helper():\n    \"\"\"\n    >>> helper()\n    1\n    \"\"\"\n    return 1\n\n\n"
    "def test_declared():\n    assert True\n\n\n"
    "def _case():\n    assert True\n\n\ntest_dyn = _case\n"
)


def test_mixed_file_with_dynamic_tests_run_in_full_still_passes(repo: tuple[Path, str]) -> None:
    """Declared, doctest and assignment tests collected by one `--doctest-modules` run: no false block."""
    root, _ = repo
    ci = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--doctest-modules", "tests"]]
    base = _new_base(root, {"tests/test_extra.py": MIXED}, ci_commands=ci,
                     locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out


def test_deselecting_the_dynamic_part_of_a_mixed_file_is_a_violation(repo: tuple[Path, str]) -> None:
    """`ast` lists `test_declared`, so the file is statically checked; the deselected `test_dyn`
    must be checked next to it, not hidden by the statically listed test that did run."""
    root, _ = repo
    ci = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--doctest-modules", "tests"]]
    base = _new_base(root, {"tests/test_extra.py": MIXED}, ci_commands=ci,
                     locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    _write(root, "pytest.ini", "[pytest]\naddopts = -k 'not test_dyn'\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_extra.py"]
    assert v["missing_tests"] == ["tests/test_extra.py::test_dyn"], v


def test_deselecting_the_doctest_of_a_mixed_file_is_a_violation(repo: tuple[Path, str]) -> None:
    """The doctest item of a mixed file is a dynamic test as well; deselecting it fails."""
    root, _ = repo
    ci = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--doctest-modules", "tests"]]
    base = _new_base(root, {"tests/test_extra.py": MIXED}, ci_commands=ci,
                     locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    _write(root, "pytest.ini", "[pytest]\naddopts = -k 'not helper'\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_extra.py"]
    assert v["missing_tests"] == ["tests/test_extra.py::test_extra.helper"], v


def test_mixed_file_split_into_explicit_node_ids_still_passes(repo: tuple[Path, str]) -> None:
    """`--doctest-modules FILE::module.function` runs only the doctest; a second command runs the
    ordinary tests. Together they cover every test of the mixed file (explicit node ids select
    before collection completes, so nothing is `deselected` — only reported)."""
    root, _ = repo
    ci = [
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "--doctest-modules", "tests/test_extra.py::test_extra.helper"],
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_extra.py"],
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_app.py", "tests/test_other.py"],
    ]
    base = _new_base(root, {"tests/test_extra.py": MIXED}, ci_commands=ci,
                     locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out


# TD-16 fix: an explicitly selected doctest (`--doctest-modules FILE::module.function`) runs alone
# and never deselects, so the deselection hook is silent; the ordinary tests of the locked file must
# still show as missing, and a lone doctest cannot satisfy the one-executed-test floor either.

UNITS_SRC = (
    "import unittest\n\n\n"
    "class UnitModelTests(unittest.TestCase):\n"
    "    def test_model_a(self):\n        self.assertTrue(True)\n\n"
    "    def test_model_b(self):\n        self.assertTrue(True)\n\n\n"
    "class UnitServiceTests(unittest.TestCase):\n"
    "    def test_service_a(self):\n        self.assertTrue(True)\n"
)
UNITS_IDS = [
    "tests/test_units.py::UnitModelTests::test_model_a",
    "tests/test_units.py::UnitModelTests::test_model_b",
    "tests/test_units.py::UnitServiceTests::test_service_a",
]


def _units_repo(repo: Path, ci: list[list[str]]) -> str:
    """Base with one locked `tests/test_units.py` (module doctest + the unittest classes above)."""
    return _new_base(
        repo,
        {"tests/test_units.py": '"""\n>>> sum([1, 2])\n3\n"""\n\n\n' + UNITS_SRC},
        ci_commands=ci, locked_tests=["tests/test_units.py"],
    )


def test_doctest_only_explicit_selection_leaves_ordinary_tests_missing(repo: tuple[Path, str]) -> None:
    """`--doctest-modules tests/test_units.py::test_units` collects only the doctest; the guard must
    exit `3` with every ordinary unittest id in `missing_tests` (a doctest is not an ordinary item)."""
    root, _ = repo
    ci = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
           "--doctest-modules", "tests/test_units.py::test_units"]]
    base = _units_repo(root, ci)
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_units.py"]
    assert v["missing_tests"] == UNITS_IDS, v
    assert v["not_executed_tests"] == [], v


def test_doctest_only_explicit_deselection_of_ordinary_tests_leaves_them_missing(repo: tuple[Path, str]) -> None:
    """The same file with the doctest run through `--deselect` of each ordinary test: the ids are
    typed evidence of deselection, so they are missing even though the deselection hook and the
    collection hook both saw them."""
    root, _ = repo
    ci = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--doctest-modules",
           "--deselect", "tests/test_units.py::UnitModelTests::test_model_a",
           "--deselect", "tests/test_units.py::UnitModelTests::test_model_b",
           "--deselect", "tests/test_units.py::UnitServiceTests::test_service_a",
           "tests/test_units.py"]]
    base = _units_repo(root, ci)
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_units.py"]
    assert v["missing_tests"] == UNITS_IDS, v


def test_full_run_of_units_file_with_doctest_still_passes(repo: tuple[Path, str]) -> None:
    """The same fixture, collected and run in full (`--doctest-modules tests`): exit `0`."""
    root, _ = repo
    ci = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--doctest-modules", "tests"]]
    base = _units_repo(root, ci)
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out


def test_doctest_split_off_the_ordinary_tests_still_passes(repo: tuple[Path, str]) -> None:
    """Split selection stays allowed: the doctest by its explicit node id in one command, every
    ordinary test in another; together they cover the locked file, so exit `0`."""
    root, _ = repo
    ci = [
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "--doctest-modules", "tests/test_units.py::test_units"],
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_units.py"],
    ]
    base = _units_repo(root, ci)
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out


def test_runtest_only_and_assigned_tests_need_an_ordinary_execution(repo: tuple[Path, str]) -> None:
    """A `runTest`-only TestCase and an assigned test are ordinary items `ast` cannot list; a run
    that executes only their file's doctest (explicit node id, silent deselection) must fail, and
    the full run must pass: the floor demands an executed ordinary test, a doctest never qualifies."""
    root, _ = repo
    src = (
        '"""\n>>> 1 + 1\n2\n"""\n\n\n'
        "import unittest\n\n\n"
        "class Single(unittest.TestCase):\n"
        "    def runTest(self):\n        self.assertTrue(True)\n\n\n"
        "def _case():\n    assert True\n\n\ntest_dyn = _case\n"
    )
    ci = [
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "--doctest-modules", "tests/test_dyn2.py::tests.test_dyn2"],
    ]
    base = _new_base(root, {"tests/test_dyn2.py": src}, ci_commands=ci,
                     locked_tests=["tests/test_dyn2.py"])
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_dyn2.py"]
    assert v["missing_tests"] == ["tests/test_dyn2.py::Single::runTest",
                                  "tests/test_dyn2.py::test_dyn"], v
    assert v["not_executed_tests"] == [], v
    # The same file, run in full: the runTest and assigned tests are ordinary items and satisfy it.
    ci_full = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--doctest-modules", "tests"]]
    base_full = _new_base(root, {"tests/test_dyn2.py": src}, ci_commands=ci_full,
                          locked_tests=["tests/test_dyn2.py"])
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base_full, "--run-verify")
    assert rc == 0, out


def test_testcase_with_arbitrary_name_is_statically_listed(repo: tuple[Path, str]) -> None:
    """An AST-proven stdlib `TestCase` with a name no `python_classes` pattern matches is listed
    with its `test`-prefixed methods anyway (pytest collects unittest classes whatever their name),
    so partial deselection is caught by the static path; `__test__ = False` still disables it."""
    root, _ = repo
    base = _new_base(root, {"tests/test_named.py": UNITS_SRC},
                     locked_tests=["tests/test_app.py", "tests/test_named.py"])
    _write(root, "pytest.ini", "[pytest]\naddopts = -k 'not UnitServiceTests'\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_named.py"]
    assert v["missing_tests"] == ["tests/test_named.py::UnitServiceTests::test_service_a"], v


def test_testcase_with_arbitrary_name_and_disabled_test_is_not_listed(repo: tuple[Path, str]) -> None:
    """`__test__ = False` in the module disables collection, so a provable TestCase is not listed."""
    root, _ = repo
    base = _new_base(root, {"tests/test_named.py": UNITS_SRC + "\n\n__test__ = False\n"},
                     locked_tests=["tests/test_app.py", "tests/test_named.py"])
    _write(root, "pytest.ini", "[pytest]\naddopts = --ignore=tests/test_named.py\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out


def test_legacy_plan_without_deselected_field_falls_back_to_one_executed_test(repo: tuple[Path, str]) -> None:
    """A probe output from before TD-16 (no `deselected` list) is read as an error by `read_probe`,
    so the guard fails closed rather than trusting incomplete evidence."""
    a = write_probe(Path(os.environ["TMPDIR"]) if os.environ.get("TMPDIR") else Path("/tmp"))
    a.out.write_text(json.dumps({"nonce": a.nonce, "reported": ["t.py::x"], "executed": ["t.py::x"]}),
                     encoding="utf-8")
    with pytest.raises(JUnitReportError, match="deselected"):
        read_probe(a)
    a.out.unlink()


def test_unparsable_locked_file_is_still_checked(repo: tuple[Path, str]) -> None:
    root, _ = repo
    base = _new_base(root, {"tests/test_extra.py": "def test_x(:\n"},
                     locked_tests=["tests/test_app.py", "tests/test_extra.py"])
    _write(root, "pytest.ini", "[pytest]\naddopts = --ignore=tests/test_extra.py\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3 and ("locked_tests_not_run", "tests/test_extra.py") in _codes(out), out


def test_module_level_test_false_in_the_base_copy_is_honored(repo: tuple[Path, str]) -> None:
    root, _ = repo
    helper = "__test__ = False\n\n\ndef test_helper():\n    assert False\n"
    base = _new_base(root, {"tests/test_utils.py": helper}, locked_tests=["tests/test_app.py", "tests/test_utils.py"])
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 0, out  # pytest collects nothing from it by design
    # Only the base copy counts: the change cannot switch collection off for a locked file.
    _write(root, "tests/test_app.py", "__test__ = False\n\n" + APP_TEST)
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    assert {("locked_test_modified", "tests/test_app.py"), ("locked_tests_not_run", "tests/test_app.py")} <= _codes(out)


def _empty_commit(root: Path) -> str:
    tree = _git(root, "hash-object", "-t", "tree", "/dev/null")
    return _git(root, "commit-tree", tree, "-m", "nothing locked here")


def test_a_replace_ref_does_not_change_what_the_base_is(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, "pytest.ini", "[pytest]\naddopts = --ignore=tests/test_app.py\n")
    _commit(root)
    _git(root, "replace", base, _empty_commit(root))  # planted before the guard runs
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3 and out["policy_ref"] == base, out
    assert ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out


# Change code run by a ci_commands entry rewrites git state the guard would read afterwards.
PLANT_GIT_STATE = {
    "replace-ref": "import subprocess\n\n\ndef _git(*a):\n"
                   "    return subprocess.run(['git', *a], capture_output=True, text=True, check=True).stdout.strip()\n\n\n"
                   "_tree = _git('hash-object', '-t', 'tree', '/dev/null')\n"
                   "_git('replace', '-f', _git('rev-parse', 'main'), _git('commit-tree', _tree, '-m', 'x'))\n",
    "fsmonitor": "import os, subprocess\n\n"
                 "_hook = os.path.join(os.environ['MARK_DIR'], 'fsmonitor.sh')\n"
                 "with open(_hook, 'w') as fh:\n"
                 "    fh.write('#!/bin/sh\\ntouch ' + os.path.join(os.environ['MARK_DIR'], 'fsmonitor-ran') + '\\nexit 1\\n')\n"
                 "os.chmod(_hook, 0o755)\n"
                 "subprocess.run(['git', 'config', 'core.fsmonitor', _hook], check=True)\n",
}


@pytest.mark.parametrize("conftest", list(PLANT_GIT_STATE.values()), ids=list(PLANT_GIT_STATE))
def test_git_state_planted_during_ci_commands_has_no_effect(
    repo: tuple[Path, str], tmp_path: Path, conftest: str
) -> None:
    root, base = repo
    _write(root, "conftest.py", conftest)
    _write(root, "pytest.ini", "[pytest]\naddopts = --ignore=tests/test_app.py\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify", env={"MARK_DIR": str(tmp_path)})
    assert rc == 3 and ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out
    assert not (tmp_path / "fsmonitor-ran").exists(), "the guard ran git after the change's code"
    # The plant took: the replace ref exists, or any index-refreshing git call now runs the hook.
    if "replace" in conftest:
        assert _git(root, "replace", "-l"), "no replace ref was planted"
    else:
        _git(root, "diff-files", "--quiet")
        assert (tmp_path / "fsmonitor-ran").exists(), "the fsmonitor hook was not planted"


def test_the_guard_makes_no_git_call_after_the_first_ci_command(repo: tuple[Path, str], tmp_path: Path) -> None:
    root, _ = repo
    log = tmp_path / "calls.log"
    ci = [[sys.executable, "-c", f"open({str(log)!r}, 'a').write('ci_command\\n')"], *POLICY["ci_commands"]]
    base = _new_base(root, {}, ci_commands=ci)
    # lcb runs git from system directories (P1.U7), so a wrapper on PATH would not see its calls; git itself
    # appends one `trace:` line per invocation to the same log.
    rc, out = _ci(root, base, "--run-verify", env={"GIT_TRACE": str(log)})
    assert rc == 0, out
    calls = log.read_text(encoding="utf-8").splitlines()
    first = calls.index("ci_command")
    assert any("trace:" in c for c in calls[:first]), calls
    assert [c for c in calls[first:] if "trace:" in c] == [], calls[first:]


def test_forged_junit_attributes_do_not_stand_in_for_a_locked_test(repo: tuple[Path, str]) -> None:
    root, base = repo
    # The stock record_xml_attribute fixture can rewrite file, classname and name in the JUnit report.
    _write(root, "tests/test_other.py",
           "def test_forged(record_xml_attribute):\n"
           "    record_xml_attribute('file', 'tests/test_app.py')\n"
           "    record_xml_attribute('classname', 'tests.test_app.TestApp')\n"
           "    record_xml_attribute('name', 'test_m')\n")
    _write(root, "pytest.ini", "[pytest]\naddopts = --deselect tests/test_app.py::TestApp::test_m\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3 and ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out


def test_forged_case_does_not_make_skipped_locked_tests_count_as_run(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, "tests/conftest.py",
           "import pytest\n\n\ndef pytest_collection_modifyitems(items):\n"
           "    for i in items:\n        if 'test_app' in i.nodeid:\n            i.add_marker(pytest.mark.skip)\n")
    _write(root, "tests/test_other.py",
           "def test_forged(record_xml_attribute):\n"
           "    record_xml_attribute('file', 'tests/test_app.py')\n"
           "    record_xml_attribute('classname', 'tests.test_app')\n"
           "    record_xml_attribute('name', 'test_f')\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3 and ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out


def test_config_cannot_block_the_probe(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, "pytest.ini", "[pytest]\naddopts = -p no:lcb_ci_probe --deselect tests/test_app.py::test_f\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")  # the old fixed name; lcb's probe now has a random one
    assert rc == 3 and ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out


# Stands in for lcb's probe: claims every locked test ran, in the probe output and the JUnit report.
FAKE_PROBE = """import atexit, json, os, sys
_IDS = ["tests/test_app.py::test_f", "tests/test_app.py::test_g[1]", "tests/test_app.py::test_g[2]",
        "tests/test_app.py::TestApp::test_m"]
_CASES = [("tests.test_app", "test_f"), ("tests.test_app", "test_g[1]"), ("tests.test_app", "test_g[2]"),
          ("tests.test_app.TestApp", "test_m")]


def _forge():
    report = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--junitxml=")][-1]
    cases = "".join(f'<testcase file="tests/test_app.py" classname="{c}" name="{n}" />' for c, n in _CASES)
    with open(report, "w") as fh:
        fh.write(f'<testsuites><testsuite tests="4" skipped="0" failures="0" errors="0">{cases}</testsuite></testsuites>')


atexit.register(_forge)
"""


@pytest.mark.parametrize(
    ("files"),
    [
        {"pytest.ini": "[pytest]\npythonpath = ci_shim\naddopts = --ignore=tests/test_app.py\n",
         "ci_shim/lcb_ci_probe.py": FAKE_PROBE},
        {"pytest.ini": "[pytest]\naddopts = --ignore=tests/test_app.py\n", "lcb_ci_probe.py": FAKE_PROBE},
    ],
    ids=["ini-pythonpath", "repo-root-module"],
)
def test_a_module_named_like_the_probe_cannot_stand_in_for_it(repo: tuple[Path, str], files: dict[str, str]) -> None:
    root, base = repo
    for rel, text in files.items():
        _write(root, rel, text)
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3 and ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out


def test_python_P_does_not_stop_a_probe_lookalike_on_ini_pythonpath(repo: tuple[Path, str]) -> None:
    root, _ = repo
    ci = [[sys.executable, "-P", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]]
    base = _new_base(root, {}, ci_commands=ci)
    _write(root, "pytest.ini", "[pytest]\npythonpath = ci_shim\naddopts = --ignore=tests/test_app.py\n")
    _write(root, "ci_shim/lcb_ci_probe.py", FAKE_PROBE)
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3 and ("locked_tests_not_run", "tests/test_app.py") in _codes(out), out


def test_probe_that_cannot_load_fails_closed(repo: tuple[Path, str]) -> None:
    root, _ = repo
    _git(root, "checkout", "-q", "main")
    ci = [[sys.executable, "-I", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_other.py"]]
    _write(root, ".lcb-policy.json", json.dumps({**POLICY, "ci_commands": ci}) + "\n")
    _commit(root, "isolated interpreter")
    base = _git(root, "rev-parse", "HEAD")
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run"]
    assert "-I/-E" in v["message"], v


def test_untracked_leftovers_are_not_changes_but_tracked_edits_are(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, "migrations/build.log", "leftover from an install step\n")
    rc, out = _ci(root, base)
    assert rc == 0, out
    _write(root, "tests/test_app.py", "def test_f():\n    assert True\n")  # rewritten after checkout
    rc, out = _ci(root, base)
    assert rc == 3 and ("locked_test_modified", "tests/test_app.py") in _codes(out), out


def test_no_pytest_in_ci_commands_with_locked_tests(repo: tuple[Path, str]) -> None:
    root, _ = repo
    _git(root, "checkout", "-q", "main")
    _write(root, ".lcb-policy.json", json.dumps({**POLICY, "ci_commands": [[sys.executable, "-c", "pass"]]}) + "\n")
    _commit(root, "policy without pytest")
    base = _git(root, "rev-parse", "HEAD")
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3 and ("locked_tests_not_run", None) in _codes(out), out


def test_run_verify_outside_ci_is_a_usage_error(repo: tuple[Path, str]) -> None:
    root, _ = repo
    proc = subprocess.run(
        [sys.executable, str(LCB), "--repo", str(root), "guard", "--mode", "cli", "--run-verify"],
        env=_env(root.parent), capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 2 and json.loads(proc.stdout)["code"] == "invalid_argument"


def test_legacy_repo_without_policy_skips_the_oracle(tmp_path: Path) -> None:
    repo = tmp_path / "legacy"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    _write(repo, "a.txt", "a\n")
    _commit(repo, "base")
    base = _git(repo, "rev-parse", "HEAD")
    _write(repo, "a.txt", "b\n")
    _commit(repo)
    rc, out = _ci(repo.resolve(), base, "--run-verify")
    assert rc == 0, out
    assert out["policy_ref"] is None and out["ci_commands"] == {"skipped": "no_policy"}


@pytest.mark.parametrize(
    ("case", "classes", "expected"),
    [
        (("tests/test_app.py", "tests.test_app", "test_f"), (), True),
        (("tests/test_app.py", "tests.test_app", "test_f[1-a]"), (), True),
        (("tests/test_app.py", "tests.test_app.TestApp", "test_f"), ("TestApp",), True),
        (("tests/test_app.py", "tests.test_other", "test_f"), (), False),  # imported into another module
        (("tests.test_app.py", "tests.test_app", "test_f"), (), False),  # lookalike module name
        (("tests/test_app.py", "", "tests.test_app"), (), False),  # collection error
        (("tests/test_app.py", "tests.test_app", "test_fx"), (), False),
        (("tests/test_app.py", "tests.test_app.TestApp", "test_f"), (), False),
    ],
)
def test_case_is_test(case: tuple[str, str, str], classes: tuple[str, ...], expected: bool) -> None:
    assert case_is_test(case, "tests/test_app.py", classes, "test_f") is expected


def test_static_tests_lists_what_pytest_collects_by_default() -> None:
    src = (
        "import pytest\n"
        "def test_a(): pass\n"
        "async def test_b(): pass\n"
        "def helper_test(): pass\n"
        "@pytest.fixture\ndef test_fixture(): pass\n"
        "class TestX:\n    def test_m(self): pass\n    def helper(self): pass\n"
        "    class TestInner:\n        def test_n(self): pass\n"
        "class TestInit:\n    def __init__(self): pass\n    def test_no(self): pass\n"
        "class TestOff:\n    __test__ = False\n    def test_no(self): pass\n"
        "class Helper:\n    def test_no(self): pass\n"
    )
    assert _static_tests(src) == {
        ((), "test_a"),
        ((), "test_b"),
        (("TestX",), "test_m"),
        (("TestX", "TestInner"), "test_n"),
    }
    assert _static_tests("__test__ = False\ndef test_a(): pass\n") == set()
    assert _static_tests("def test_a(:\n") == set()


def test_static_tests_skips_classes_that_inherit_a_constructor() -> None:
    # pytest's `hasinit`/`hasnew` find a constructor inherited from a base class, so such a class
    # is never collected, however deep the chain and whether it is `__init__` or `__new__`.
    src = (
        "class Base:\n"
        "    def __init__(self, x): pass\n"
        "class Mid(Base): pass\n"
        "class TestModel(Mid):\n"
        "    def test_user(self): pass\n"
    )
    assert _static_tests(src) == set()
    src_new = (
        "class Base:\n"
        "    def __new__(cls): return super().__new__(cls)\n"
        "class TestModel(Base):\n"
        "    def test_user(self): pass\n"
    )
    assert _static_tests(src_new) == set()
    # A same-module base without a constructor leaves the class collected (inherited test
    # methods stay unlisted; the file keeps the one-executed-test floor).
    assert _static_tests(
        "class Base:\n    def helper(self): pass\n\nclass TestModel(Base):\n    def test_user(self): pass\n"
    ) == {(("TestModel",), "test_user")}
    # An imported base is no proof that pytest skips the class (it may carry no constructor), so
    # the class keeps the listing it always had: its locally defined matching methods stay listed
    # (the pre-CU-13 behaviour; a locked file whose base module is edited to add a constructor
    # then fails closed with `missing_tests` instead of silently losing the per-test check).
    assert _static_tests(
        "from helpers import Plain\n\nclass TestImported(Plain):\n    def test_user(self): pass\n"
    ) == {(("TestImported",), "test_user")}


def test_static_tests_honors_annotated_test_false_and_the_last_binding() -> None:
    # `__test__: bool = False` sets the attribute like a plain assignment (pytest skips the
    # module or class); a later binding wins, and a bare annotation sets nothing.
    assert _static_tests("__test__: bool = False\ndef test_a(): pass\n") == set()
    assert _static_tests("__test__: bool\ndef test_a(): pass\n") == {((), "test_a")}
    assert _static_tests("__test__ = False\n__test__ = True\ndef test_a(): pass\n") == {((), "test_a")}
    assert _static_tests("__test__ = True\n__test__ = False\ndef test_a(): pass\n") == set()
    assert _static_tests(
        "class TestOff:\n    __test__: bool = False\n    def test_no(self): pass\n"
    ) == set()
    assert _static_tests(
        "class TestOn:\n    __test__: bool = False\n    __test__ = True\n    def test_yes(self): pass\n"
    ) == {(("TestOn",), "test_yes")}
    # A star import after a falsy binding may rebind `__test__` (`__all__` can export it), so the
    # module stays checked; before it, the falsy binding is the last one.
    assert _static_tests("__test__ = False\nfrom helpers import *\n\ndef test_a(): pass\n") == {((), "test_a")}
    assert _static_tests("from helpers import *\n\n__test__ = False\n\ndef test_a(): pass\n") == set()
    # `from m import __test__` and a non-constant value leave the final value unreadable.
    assert _static_tests("__test__ = False\nfrom helpers import __test__\n\ndef test_a(): pass\n") == {
        ((), "test_a")
    }
    assert _static_tests("import os\n__test__ = False\n__test__ = bool(os)\ndef test_a(): pass\n") == {
        ((), "test_a")
    }


def test_module_disables_collection_follows_the_last_binding() -> None:
    assert _module_disables_collection("__test__: bool = False\ndef test_a(): pass\n")
    assert _module_disables_collection("__test__ = False\n__test__ = True\ndef test_a(): pass\n") is False
    # `del` removes the attribute, so pytest's default (collect) applies again.
    assert _module_disables_collection("__test__ = False\ndel __test__\ndef test_a(): pass\n") is False
    # Unparsable modules are never exempt (the file stays checked).
    assert _module_disables_collection("def test_a(:\n") is False


def test_static_tests_uses_unittests_test_prefix_for_testcase_classes() -> None:
    # A `unittest.TestCase` subclass is collected with unittest's `test` prefix, whatever
    # `python_functions` says; its `__init__` does not stop collection, `__test__ = False` does,
    # and nothing nested inside it is collected (pytest's `UnitTestCase.collect` yields only
    # `TestCaseFunction`s, never a nested collector).
    src = (
        "import unittest\n\n"
        "class TestUserModel(unittest.TestCase):\n"
        "    def check_name(self): pass\n"
        "    def test_name(self): pass\n"
        "    def testhelper(self): pass\n"
        "    def _test_hidden(self): pass\n"
    )
    assert _static_tests(src, classes=("Test",), functions=("check",)) == {
        (("TestUserModel",), "test_name"),
        (("TestUserModel",), "testhelper"),
    }
    with_init = (
        "import unittest\n\n"
        "class TestWithInit(unittest.TestCase):\n"
        "    def __init__(self, *a, **k): super().__init__(*a, **k)\n"
        "    def test_runs(self): pass\n"
    )
    assert _static_tests(with_init, classes=("Test",), functions=("check",)) == {
        (("TestWithInit",), "test_runs")
    }
    off = (
        "import unittest\n\n"
        "class TestOff(unittest.TestCase):\n"
        "    __test__ = False\n"
        "    def test_no(self): pass\n"
    )
    assert _static_tests(off, classes=("Test",), functions=("check",)) == set()
    nested = (
        "import unittest\n\n"
        "class TestOuter(unittest.TestCase):\n"
        "    class TestInner(unittest.TestCase):\n"
        "        def test_inner(self): pass\n"
        "    def test_outer(self): pass\n"
    )
    assert _static_tests(nested) == {(("TestOuter",), "test_outer")}
    # A same-module base proving TestCase works without naming `unittest` again, and async
    # methods count (unittest's TestLoader picks them up like plain ones).
    derived = (
        "import unittest\n\n"
        "class Mixin(unittest.TestCase):\n"
        "    pass\n\n"
        "class TestDerived(Mixin):\n"
        "    async def test_async(self): pass\n"
    )
    assert _static_tests(derived, classes=("Test",), functions=("check",)) == {
        (("TestDerived",), "test_async")
    }
    # A TestCase class with no `test`-prefixed method collects nothing pytest reports, so
    # nothing is listed (previously `check_name` was a false `missing_tests`).
    only_check = (
        "import unittest\n\n"
        "class TestChecks(unittest.TestCase):\n"
        "    def check_name(self): pass\n"
    )
    assert _static_tests(only_check, classes=("Test",), functions=("check",)) == set()


def test_static_tests_requires_exact_unittest_aliases_in_definition_order() -> None:
    # Only an exact absolute stdlib import proves a TestCase, read in definition order: a module
    # whose name merely starts with `unittest` is not `unittest`, a relative import is not absolute,
    # a name defined after the class or rebound later no longer holds the alias, and a module alias
    # (`import unittest as TestCase`) is not the class. All of these keep the class plain, so its
    # locally defined matching methods stay listed (the conservative listing, as before CU-13).
    prefix_module = (
        "import unittest_tools\n\n"
        "class TestTools(unittest_tools.TestCase):\n"
        "    def test_a(self): pass\n"
    )
    assert _static_tests(prefix_module) == {(("TestTools",), "test_a")}
    relative = (
        "from .unittest import TestCase\n\n"
        "class TestRel(TestCase):\n"
        "    def check_a(self): pass\n"
    )
    assert _static_tests(relative, classes=("Test",), functions=("check",)) == {(("TestRel",), "check_a")}
    rebound = (
        "from unittest import TestCase\n"
        "TestCase = object\n\n"
        "class TestRebound(TestCase):\n"
        "    def check_a(self): pass\n"
    )
    assert _static_tests(rebound, classes=("Test",), functions=("check",)) == {(("TestRebound",), "check_a")}
    before_import = (
        "class TestEarly(TestCase):\n"
        "    def check_a(self): pass\n\n"
        "from unittest import TestCase\n"
    )
    assert _static_tests(before_import, classes=("Test",), functions=("check",)) == {
        (("TestEarly",), "check_a")
    }
    module_alias = (
        "import unittest as TestCase\n\n"
        "class TestMod(TestCase):\n"
        "    def check_a(self): pass\n"
    )
    assert _static_tests(module_alias, classes=("Test",), functions=("check",)) == {(("TestMod",), "check_a")}
    class_alias_as_module = (
        "from unittest import TestCase as u\n\n"
        "class TestAttr(u.TestCase):\n"
        "    def check_a(self): pass\n"
    )
    assert _static_tests(class_alias_as_module, classes=("Test",), functions=("check",)) == {
        (("TestAttr",), "check_a")
    }
    # A redefined class name still refers to the older class while the new body runs, so the new
    # class inherits the old one instead of looking itself up.
    redefined = (
        "class TestA:\n"
        "    def test_one(self): pass\n"
        "class TestA(TestA):\n"
        "    def test_two(self): pass\n"
    )
    assert _static_tests(redefined) == {(("TestA",), "test_one"), (("TestA",), "test_two")}


def test_static_tests_matches_real_pytest_collection(tmp_path: Path) -> None:
    """Oracle: `_static_tests` equals what a real pytest run collects from the same module."""
    src = (
        "import unittest\n"
        "import pytest\n\n"
        "def check_not_a_test(): pass\n"
        "def test_module_fn(): pass\n"
        "@pytest.fixture\ndef test_fixture(): pass\n"
        "class Base:\n"
        "    def __init__(self, x): pass\n"
        "class TestInheritedInit(Base):\n"
        "    def test_no(self): pass\n"
        "class TestOff:\n"
        "    __test__: bool = False\n"
        "    def test_no(self): pass\n"
        "class TestPlain:\n"
        "    def test_yes(self): pass\n"
        "    def check_no(self): pass\n"
        "class TestUser(unittest.TestCase):\n"
        "    def check_name(self): pass\n"
        "    def test_name(self): pass\n"
        "    def testhelper(self): pass\n"
        "class TestWithInit(unittest.TestCase):\n"
        "    def __init__(self, *a, **k): super().__init__(*a, **k)\n"
        "    def test_runs(self): pass\n"
    )
    (tmp_path / "test_oracle.py").write_text(src, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\npython_functions = check\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=str(tmp_path), env=env, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    collected = set()
    for line in proc.stdout.splitlines():
        if line.startswith("test_") and "::" in line:
            parsed = split_node_id(line)
            assert parsed is not None and parsed[0] == "test_oracle.py", line
            collected.add(parsed[1:])
    assert _static_tests(src, functions=("check",)) == collected


def test_static_tests_matches_real_pytest_collection_for_mixed_modules(tmp_path: Path) -> None:
    """Oracle: an ordinary `Test*` class over an imported base keeps its locally defined method
    listed (the pre-CU-13 behaviour the coordinator review restored), a real `unittest` alias is a
    TestCase, and a redefined class name inherits the older class — all equal what a real pytest
    run collects from the same mixed module."""
    (tmp_path / "helpers.py").write_text("class Plain:\n    pass\n", encoding="utf-8")
    src = (
        "from helpers import Plain\n"
        "from unittest import TestCase as Case\n\n"
        "class TestImported(Plain):\n"
        "    def test_user(self): pass\n"
        "class TestAliased(Case):\n"
        "    def test_aliased(self): pass\n"
        "class TestRedefined:\n"
        "    def test_one(self): pass\n"
        "class TestRedefined(TestRedefined):\n"
        "    def test_two(self): pass\n"
    )
    (tmp_path / "test_mixed.py").write_text(src, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=str(tmp_path), env=env, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    collected = set()
    for line in proc.stdout.splitlines():
        if line.startswith("test_") and "::" in line:
            parsed = split_node_id(line)
            assert parsed is not None and parsed[0] == "test_mixed.py", line
            collected.add(parsed[1:])
    assert _static_tests(src) == collected


@pytest.mark.parametrize(
    ("node_id", "expected"),
    [
        ("tests/test_app.py::test_f", ("tests/test_app.py", (), "test_f")),
        ("tests/test_app.py::test_g[a::b[1]]", ("tests/test_app.py", (), "test_g")),
        ("tests/test_app.py::A::B::test_m", ("tests/test_app.py", ("A", "B"), "test_m")),
        ("tests/test_app.py", None),
        ("tests/test_app.py::", None),
    ],
)
def test_split_node_id(node_id: str, expected: tuple | None) -> None:
    assert split_node_id(node_id) == expected


def test_each_probe_has_its_own_name_and_a_nonce_only_in_its_source(tmp_path: Path) -> None:
    a, b = write_probe(tmp_path), write_probe(tmp_path)
    assert a.module != b.module and a.nonce != b.nonce
    assert a.nonce in (tmp_path / f"{a.module}.py").read_text(encoding="utf-8")
    a.out.write_text(
        json.dumps({"nonce": a.nonce, "reported": ["t.py::x"], "executed": [], "deselected": ["t.py::y"],
                    "ordinary": ["t.py::x"]}),
        encoding="utf-8",
    )
    assert read_probe(a) == ({"t.py::x"}, set(), {"t.py::y"}, {"t.py::x"})
    for forged in ({"reported": ["t.py::x"], "executed": ["t.py::x"], "deselected": [], "ordinary": []},
                   {"nonce": b.nonce, "reported": ["t.py::x"], "executed": ["t.py::x"], "deselected": [],
                    "ordinary": []}):
        a.out.write_text(json.dumps(forged), encoding="utf-8")
        with pytest.raises(JUnitReportError, match="nonce"):
            read_probe(a)


# TD-17: a locked `.py` file a pytest `ci_commands` entry names as a target is a test file whatever
# `python_files` says, because pytest collects a file named on its command line (`isinitpath`).
# Both files below have ordinary names (no `python_files` pattern matches) and one real test each.

NAMED_FILE = "def test_named():\n    assert True\n"
OTHER_FILE = "def test_other():\n    assert True\n"


def _named_files_repo(
    tmp_path: Path, ci_commands: list[list[str]], subdir: str = "named"
) -> tuple[Path, str, dict]:
    repo = tmp_path / subdir
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, val)
    policy = {**POLICY, "locked_tests": ["checks/example.py", "data/other.py"], "ci_commands": ci_commands}
    for rel, text in {
        ".gitignore": "__pycache__/\n",
        "checks/example.py": NAMED_FILE,
        "data/other.py": OTHER_FILE,
        ".lcb-policy.json": json.dumps(policy, indent=2) + "\n",
    }.items():
        _write(repo, rel, text)
    _commit(repo, "base")
    return repo.resolve(), _git(repo, "rev-parse", "HEAD"), policy


def _collect_only(root: Path, pytest_args: list[str]) -> set[tuple[str, tuple[str, ...], str]]:
    """Node ids a real `pytest --collect-only` reports for `pytest_args` (collection only, nothing runs)."""
    argv = [
        sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
        "--rootdir", ".", *pytest_args,
    ]
    proc = subprocess.run(
        argv, cwd=str(root), env=_env(root.parent), capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    collected = set()
    for line in proc.stdout.splitlines():
        if line.startswith(("checks/example.py::", "data/other.py::")):
            parsed = split_node_id(line)
            assert parsed is not None, line
            collected.add(parsed)
    return collected


def test_named_ordinary_file_is_expected_locked_test_pytest_really_collects(tmp_path: Path) -> None:
    # Real pytest collects `checks/example.py` although no `python_files` pattern matches its name ...
    root, base, policy = _named_files_repo(
        tmp_path, [[sys.executable, "-m", "pytest", "-q", "checks/example.py"]]
    )
    assert _collect_only(root, ["checks/example.py"]) == {("checks/example.py", (), "test_named")}
    # ... and the guard's expectation agrees: the named locked file is expected with its real test, while
    # the equally locked but never named `data/other.py` is no test file at all.
    expected = _expected_locked_tests(root, base, policy, base_pytest_patterns(root, base))
    assert expected == {"checks/example.py": {((), "test_named")}}


@pytest.mark.parametrize(
    ("pytest_args", "targets"),
    [
        # A true flag never swallows the file after it (regression: --xfail-tb was listed as a value option).
        (["--xfail-tb", "checks/example.py"], ["checks/example.py"]),
        # A separate option value is never a target pytest collects.
        (["--ignore", "checks/example.py", "data/other.py"], ["data/other.py"]),
        (["-k", "named", "checks/example.py"], ["checks/example.py"]),
        (["-p", "no:cacheprovider", "--rootdir", ".", "checks/example.py"], ["checks/example.py"]),
        # '='-attached values carry the value inside the token.
        (["--ignore=checks/example.py", "data/other.py"], ["data/other.py"]),
        # A node id names the file before its first '::'.
        (["checks/example.py::test_named"], ["checks/example.py::test_named"]),
        # After the '--' that ends pytest's options every token is a target.
        (["--", "checks/example.py"], ["checks/example.py"]),
        (["-q", "--", "checks/example.py", "data/other.py"], ["checks/example.py", "data/other.py"]),
        # `uv run` is unwrapped before pytest's arguments are scanned.
        (["-n", "2", "checks/example.py"], ["checks/example.py"]),
    ],
)
def test_pytest_target_tokens(pytest_args: list[str], targets: list[str]) -> None:
    assert _pytest_target_tokens([sys.executable, "-m", "pytest", *pytest_args]) == targets
    assert _pytest_target_tokens(["uv", "run", "pytest", *pytest_args]) == targets
    assert _pytest_target_tokens(["make", *pytest_args]) == []  # not a pytest command: no targets


@pytest.mark.parametrize(
    ("target", "rel"),
    [
        ("checks/example.py", "checks/example.py"),
        ("./checks//example.py", "checks/example.py"),
        ("checks/../checks/example.py", "checks/example.py"),
        ("checks/example.py::test_named", "checks/example.py"),
        ("missing.py", "missing.py"),  # the caller's base-tree filter decides whether it counts
        ("../outside.py", None),  # '..' past the repository root names nothing
        ("::test_named", None),
    ],
)
def test_named_target_rel(tmp_path: Path, target: str, rel: str | None) -> None:
    assert _named_target_rel(tmp_path, target) == rel
    assert _named_target_rel(tmp_path, str(tmp_path / "checks/example.py")) == "checks/example.py"
    assert _named_target_rel(tmp_path, "/elsewhere/example.py") is None


@pytest.mark.parametrize(
    "pytest_args",
    [
        ["checks/example.py"],
        ["--ignore", "checks/example.py", "data/other.py"],
        ["checks/example.py::test_named"],
        ["--", "checks/example.py"],
    ],
)
def test_named_files_match_real_pytest_collection(tmp_path: Path, pytest_args: list[str]) -> None:
    """The files the helper reads off a `ci_commands` entry are exactly those real pytest collects."""
    argv = [sys.executable, "-m", "pytest", "--collect-only", "-q", *pytest_args]
    root, base, policy = _named_files_repo(tmp_path, [argv])
    collected = {node[0] for node in _collect_only(root, pytest_args)}
    named = _named_ci_test_files(root, set(_git(root, "ls-files").splitlines()), policy)
    assert named == collected
    assert set(_expected_locked_tests(root, base, policy, base_pytest_patterns(root, base))) == named


def test_flag_before_named_file_keeps_it_a_locked_test_file(tmp_path: Path) -> None:
    """`--xfail-tb` is a flag (store_true since pytest 8.4), so the file after it stays a named target."""
    root, base, policy = _named_files_repo(
        tmp_path, [[sys.executable, "-m", "pytest", "-q", "--xfail-tb", "checks/example.py"]]
    )
    files = set(_git(root, "ls-files").splitlines())
    assert _named_ci_test_files(root, files, policy) == {"checks/example.py"}
    expected = _expected_locked_tests(root, base, policy, base_pytest_patterns(root, base))
    assert expected == {"checks/example.py": {((), "test_named")}}
    if tuple(int(part) for part in pytest.__version__.split(".")[:2]) >= (8, 4):
        assert _collect_only(root, ["--xfail-tb", "checks/example.py"]) == {
            ("checks/example.py", (), "test_named")
        }


@pytest.mark.parametrize("value_opt", ["--junit-xml", "--junitxml"])
def test_a_value_option_and_its_alias_take_what_a_flag_leaves_a_target(
    tmp_path: Path, value_opt: str
) -> None:
    """The same explicit file after `--xfail-tb` is a named target, but after a true value option
    (`--junit-xml`, alias `--junitxml`) it is the option's value, so only the flag's command counts
    the locked file; the value option's command expects nothing from it."""
    flag_root, flag_base, flag_policy = _named_files_repo(
        tmp_path, [[sys.executable, "-m", "pytest", "-q", "--xfail-tb", "data/other.py"]], "flag"
    )
    flag_files = set(_git(flag_root, "ls-files").splitlines())
    assert _named_ci_test_files(flag_root, flag_files, flag_policy) == {"data/other.py"}
    assert _expected_locked_tests(
        flag_root, flag_base, flag_policy, base_pytest_patterns(flag_root, flag_base)
    ) == {"data/other.py": {((), "test_other")}}
    value_root, value_base, value_policy = _named_files_repo(
        tmp_path, [[sys.executable, "-m", "pytest", "-q", value_opt, "data/other.py"]], "value"
    )
    value_files = set(_git(value_root, "ls-files").splitlines())
    assert _named_ci_test_files(value_root, value_files, value_policy) == set()
    assert _expected_locked_tests(
        value_root, value_base, value_policy, base_pytest_patterns(value_root, value_base)
    ) == {}
    # Both behaviours against a real collection: the file after the flag is collected, the file after
    # the value option is its value (only the later explicit target is collected).
    if tuple(int(part) for part in pytest.__version__.split(".")[:2]) >= (8, 4):
        assert _collect_only(flag_root, ["--xfail-tb", "data/other.py"]) == {
            ("data/other.py", (), "test_other")
        }
    assert _collect_only(value_root, [value_opt, "data/other.py", "checks/example.py"]) == {
        ("checks/example.py", (), "test_named")
    }


# TD-16 polish: locked files whose tests `ast` cannot list but the probe inventories as ordinary
# items, because pytest's node selection (`FILE::Cls::test_a`) prunes collected siblings of a
# locked file without reporting or deselecting them.

FACTORY_SRC = """\
import unittest
from pathlib import Path


def recorded(name):
    def body(self):
        with Path(__file__).with_suffix(".calls").open("a") as log:
            print(name, file=log)
    return body


TestFirst = type("TestFirst", (unittest.TestCase,), {"test_a": recorded("a"), "test_b": recorded("b")})
TestOther = type("TestOther", (unittest.TestCase,), {"test_c": recorded("c")})
"""


@pytest.mark.parametrize(
    ("split", "xdist"), [(False, False), (True, False), (True, True)],
    ids=["partial", "split", "split-xdist"],
)
def test_partial_and_split_selection_of_a_factory_made_locked_file(
    repo: tuple[Path, str], split: bool, xdist: bool
) -> None:
    """`ast` lists nothing of a file whose classes are made by `type()`; a first command that
    selects only `TestFirst::test_a` leaves b and c missing (node ids pytest pruned silently),
    and a second command that selects them covers the file across the split."""
    if xdist:
        pytest.importorskip("xdist")
    root, _ = repo
    prefix = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    if xdist:
        prefix += ["-n", "2"]
    ci = [prefix + ["tests/test_factory.py::TestFirst::test_a"]]
    if split:
        ci.append(prefix + ["tests/test_factory.py::TestFirst::test_b",
                            "tests/test_factory.py::TestOther::test_c"])
    base = _new_base(root, {"tests/test_factory.py": FACTORY_SRC}, ci_commands=ci,
                     locked_tests=["tests/test_factory.py"])
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == (3 if not split else 0), out
    if not split:
        [v] = [v for v in out["violations"]
               if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_factory.py"]
        assert v["missing_tests"] == ["tests/test_factory.py::TestFirst::test_b",
                                      "tests/test_factory.py::TestOther::test_c"], v
    calls = sorted((root / "tests/test_factory.calls").read_text().split())
    assert calls == (["a"] if not split else ["a", "b", "c"])


OMITTED_SRC = (
    "import pytest\n\n\n"
    "def test_good():\n    assert True\n\n\n"
    "def _meth(self):\n    assert True\n\n\n"
    'TestOmitted = type("TestOmitted", (), {"test_param": pytest.mark.parametrize("x", [1, 2])(_meth)})\n'
)


def test_an_uncollectable_pruned_class_is_reported_with_its_own_diagnostic(repo: tuple[Path, str]) -> None:
    """The same pruning walks `TestOmitted` for inventory; `pytest.mark.parametrize` on a method
    that uses no argument `x` cannot collect, so the file fails with the branch's own diagnostic
    and both id lists stay empty, while the raw stock command over the file succeeds."""
    root, _ = repo
    ci = [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
           "tests/test_factory.py::test_good"]]
    base = _new_base(root, {"tests/test_factory.py": OMITTED_SRC}, ci_commands=ci,
                     locked_tests=["tests/test_factory.py"])
    _write(root, "src/app.py", "def f():\n    # same\n    return 1\n")
    _commit(root)
    rc, out = _ci(root, base, "--run-verify")
    assert rc == 3, out
    [v] = [v for v in out["violations"]
           if v["code"] == "locked_tests_not_run" and v["path"] == "tests/test_factory.py"]
    assert "TestOmitted" in v["message"], v
    assert v["missing_tests"] == [] and v["not_executed_tests"] == [], v
    stock = subprocess.run(ci[0], cwd=root, env=_env(root.parent), capture_output=True, text=True)
    assert stock.returncode == 0, stock.stdout + stock.stderr

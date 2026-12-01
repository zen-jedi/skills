"""Unit tests for P0.U7: `guard --mode ci` cannot be passed by moving, retyping or deselecting guarded files."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from lib.guard import _static_tests
from lib.junit import PROBE_ENV, JUnitReportError, case_is_test, read_probe, split_node_id, write_probe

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
    assert v["path"] == "tests/test_extra.py" and v["missing_tests"] == [], v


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
    bindir = tmp_path / "bin"
    bindir.mkdir()
    real_git = shutil.which("git")
    (bindir / "git").write_text(f'#!/bin/sh\necho "git $*" >> "{log}"\nexec "{real_git}" "$@"\n', encoding="utf-8")
    (bindir / "git").chmod(0o755)
    rc, out = _ci(root, base, "--run-verify", env={"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
    assert rc == 0, out
    calls = log.read_text(encoding="utf-8").splitlines()
    first = calls.index("ci_command")
    assert any(c.startswith("git ") for c in calls[:first]), calls
    assert [c for c in calls[first:] if c.startswith("git ")] == [], calls[first:]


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
_OUT = os.environ.pop("LCB_CI_PROBE_OUT", "")
_IDS = ["tests/test_app.py::test_f", "tests/test_app.py::test_g[1]", "tests/test_app.py::test_g[2]",
        "tests/test_app.py::TestApp::test_m"]
_CASES = [("tests.test_app", "test_f"), ("tests.test_app", "test_g[1]"), ("tests.test_app", "test_g[2]"),
          ("tests.test_app.TestApp", "test_m")]


def _forge():
    if _OUT:
        with open(_OUT, "w") as fh:
            json.dump({"reported": _IDS, "executed": _IDS}, fh)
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
    assert PROBE_ENV not in os.environ
    a.out.write_text(json.dumps({"nonce": a.nonce, "reported": ["t.py::x"], "executed": []}), encoding="utf-8")
    assert read_probe(a) == ({"t.py::x"}, set())
    for forged in ({"reported": ["t.py::x"], "executed": ["t.py::x"]},
                   {"nonce": b.nonce, "reported": ["t.py::x"], "executed": ["t.py::x"]}):
        a.out.write_text(json.dumps(forged), encoding="utf-8")
        with pytest.raises(JUnitReportError, match="nonce"):
            read_probe(a)

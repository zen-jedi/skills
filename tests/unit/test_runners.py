"""Unit tests for P1.U5: `uv run` wrappers count as pytest, and CI reads test patterns from the base config.

The uv cases follow real uv argv (uv 0.13.10): global options before `run`, run options after it, values
in every form clap takes, `--` before the command, and `-m`/`--module`. The config cases are checked
against pytest itself (`config.getini`, `fnmatch_ex`), not against a copy of its rules.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from _pytest.pathlib import fnmatch_ex
from _pytest.python import PyCollector

from conftest import git_run, init_git_repo
from lib.guard import _pycache_argv
from lib.junit import (
    PytestConfigError,
    base_pytest_patterns,
    is_pytest_command,
    pytest_file_matches,
    pytest_name_matches,
    uv_run_command,
    with_pytest_flags,
)
from lib.policy import POLICY_PATH

Runner = Callable[..., subprocess.CompletedProcess[str]]
F = "--lcb-flag"

RECOGNISED = [
    ["uv", "run", "pytest"],
    ["/home/u/.local/bin/uv", "run", "py.test", "-q"],
    ["uv", "run", "--with", "pytest-cov", "pytest"],
    ["uv", "run", "--with=pytest-cov", "pytest"],
    ["uv", "run", "-w", "pytest-cov", "pytest"],
    ["uv", "run", "-wpytest-cov", "pytest"],
    ["uv", "run", "--python", "3.12", "pytest"],
    ["uv", "run", "--python=3.12", "pytest"],
    ["uv", "run", "-p", "3.12", "pytest"],
    ["uv", "run", "-p3.12", "pytest"],
    ["uv", "run", "-p=3.12", "pytest"],
    ["uv", "run", "-qp", "3.12", "pytest"],
    ["uv", "run", "--python", "python3", "pytest"],
    ["uv", "run", "--project", "sub", "pytest"],
    ["uv", "run", "--directory", "sub", "pytest"],
    ["uv", "run", "--env-file", ".env", "pytest"],
    ["uv", "run", "--with-requirements", "req.txt", "--with-editable", ".", "pytest"],
    ["uv", "run", "--frozen", "--no-sync", "--all-extras", "--group", "test", "pytest"],
    ["uv", "run", "--", "pytest", "-q"],
    ["uv", "run", "--with", "x", "--", "python", "-m", "pytest"],
    ["uv", "run", "python3.12", "-I", "-m", "pytest"],
    ["uv", "run", "-m", "pytest", "-q"],
    ["uv", "run", "--module", "pytest"],
    ["uv", "run", "-qm", "pytest"],
    ["uv", "run", "-m", "--", "pytest"],
    ["uv", "-q", "--directory", "sub", "run", "pytest"],
    ["uv", "--project=sub", "-n", "run", "-p", "3.12", "pytest"],
]
NOT_RECOGNISED = [
    ["uv", "run"],
    ["uv", "run", "--"],
    ["uv", "run", "--env-file"],
    ["uv", "run", "--with", "pytest"],  # `pytest` is the value of --with; no command
    ["uv", "run", "--with", "pytest", "python", "script.py"],
    ["uv", "run", "-p", "pytest", "python3"],
    ["uv", "--with", "x", "run", "pytest"],  # a run option before `run`: uv refuses it
    ["uv", "-p", "3.12", "run", "pytest"],
    ["uv", "run", "--no-such-option", "pytest"],
    ["uv", "run", "-X", "pytest"],
    ["uv", "run", "--no-project=1", "pytest"],
    ["uv", "run", "-s", "pytest"],
    ["uv", "run", "--script", "pytest"],
    ["uv", "run", "--gui-script", "pytest"],
    ["uv", "run", "-mpytest"],  # clap reads this as `-m -p ytest`: no command follows
    ["uv", "run", "-m", "unittest"],
    ["uv", "run", "--", "-m", "pytest"],  # after `--`, `-m` is the command
    ["uv", "pip", "install", "pytest"],
    ["uv", "tool", "run", "pytest"],
    ["uvx", "pytest"],
    ["tox", "-e", "py"],
]


@pytest.mark.parametrize("argv", RECOGNISED, ids=" ".join)
def test_uv_run_pytest_is_recognised(argv: list[str]) -> None:
    assert is_pytest_command(argv)


@pytest.mark.parametrize("argv", NOT_RECOGNISED, ids=" ".join)
def test_other_uv_commands_are_not_pytest(argv: list[str]) -> None:
    assert not is_pytest_command(argv)


@pytest.mark.parametrize("argv", RECOGNISED, ids=" ".join)
def test_lcb_flags_land_after_uv_options(argv: list[str]) -> None:
    command = uv_run_command(argv)
    assert command is not None
    flagged = with_pytest_flags(argv, [F])
    assert flagged.index(F) > command[0]
    assert [a for a in flagged if a != F] == argv


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["uv", "run", "--with", "x", "pytest", "-q", "tests"], ["uv", "run", "--with", "x", "pytest", "-q", "tests", F]),
        # uv's `--` is left alone; pytest's own `--` ends its options, so lcb's go before it.
        (["uv", "run", "--", "pytest", "-q", "--", "tests"], ["uv", "run", "--", "pytest", "-q", F, "--", "tests"]),
        (["uv", "run", "-m", "pytest", "--", "-x"], ["uv", "run", "-m", "pytest", F, "--", "-x"]),
        (["uv", "run", "python", "-m", "pytest", "--", "t"], ["uv", "run", "python", "-m", "pytest", F, "--", "t"]),
        (["pytest", "tests", "--", "x"], ["pytest", "tests", F, "--", "x"]),
        (["python3", "-mpytest", "-q"], ["python3", "-mpytest", "-q", F]),
    ],
)
def test_lcb_flags_go_into_the_pytest_part(argv: list[str], expected: list[str]) -> None:
    assert with_pytest_flags(argv, [F]) == expected


@pytest.mark.parametrize(
    ("argv", "python"),
    [
        (["python3", "-m", "pytest"], 0),
        (["uv", "run", "python", "-I", "-m", "pytest"], 2),
        (["uv", "run", "-p", "python3", "python", "-m", "pytest"], 4),
        (["uv", "-q", "run", "--with", "x", "--", "python3.12", "script.py"], 6),
        (["uv", "run", "--python", "python3.12", "pytest"], None),  # a value that looks like python
        (["uv", "run", "-m", "pytest"], None),  # uv starts the interpreter; the variable covers it
        (["uv", "run", "pytest"], None),
        (["uv", "--with", "x", "run", "python", "-m", "pytest"], None),  # uv refuses this argv
    ],
)
def test_pycache_flag_goes_after_the_python_executable(argv: list[str], python: int | None) -> None:
    out = _pycache_argv(argv, "/fresh")
    if python is None:
        assert out == argv
    else:
        assert out == [*argv[: python + 1], "-X", "pycache_prefix=/fresh", *argv[python + 1 :]]


# --- base pytest configuration -------------------------------------------------------------------

DEFAULTS = {"python_files": ["test_*.py", "*_test.py"], "python_classes": ["Test"], "python_functions": ["test"]}
CONFIGS: dict[str, dict[str, str]] = {
    "none": {},
    "empty_pytest_ini_wins": {"pytest.ini": "", "pyproject.toml": '[tool.pytest.ini_options]\npython_files = "x_*.py"\n'},
    "pytest_ini_multi": {"pytest.ini": "[pytest]\npython_files = check_*.py test_*.py\npython_classes = Check\n"},
    "pytest_ini_continuation": {
        "pytest.ini": "# c\n[pytest]  ; c\npython_files =\n    check_*.py\n    test_*.py\npython_functions = check # c\n"
    },
    "pytest_ini_quoted": {"pytest.ini": "[pytest]\npython_files = 'my tests_*.py' a_*.py\n"},
    "pyproject_ini_string": {
        "pyproject.toml": '[tool.pytest.ini_options]\npython_files = "check_*.py"\npython_classes = ["Check", "Suite*"]\n',
        "tox.ini": "[pytest]\npython_files = t_*.py\n",
    },
    "pyproject_native": {"pyproject.toml": '[tool.pytest]\npython_functions = ["check", "*_spec"]\n'},
    "pyproject_without_pytest_then_tox": {
        "pyproject.toml": "[project]\nname = 'x'\n",
        "tox.ini": "[tox]\nenv_list = py\n[pytest]\npython_files = t_*.py\n",
    },
    "tox_without_pytest_then_setup_cfg": {
        "tox.ini": "[tox]\n",
        "setup.cfg": "; c\n[metadata]\nname = x\n[tool:pytest]\npython_classes: Check\n",
    },
    "pytest_toml_beats_pytest_ini": {
        "pytest.toml": '[pytest]\npython_files = ["a_*.py"]\n',
        "pytest.ini": "[pytest]\npython_files = b_*.py\n",
    },
    "dot_pytest_ini_empty_wins": {".pytest.ini": "", "tox.ini": "[pytest]\npython_files = t_*.py\n"},
    "setup_cfg_pytest_section": {"setup.cfg": "[pytest]\npython_files = t_*.py\n"},
    "pyproject_both_tables": {"pyproject.toml": '[tool.pytest]\nx = ["a"]\n[tool.pytest.ini_options]\ny = "b"\n'},
    "pytest_toml_top_level": {"pytest.toml": 'python_files = ["a_*.py"]\n'},
    "pytest_toml_string_value": {"pytest.toml": '[pytest]\npython_files = "a_*.py"\n'},
    "ini_bad_line": {"pytest.ini": "[pytest]\npython_files\n"},
    "ini_duplicate_name": {"pytest.ini": "[pytest]\npython_files = a\npython_files = b\n"},
    "ini_unbalanced_quote": {"tox.ini": "[pytest]\npython_files = 'a_*.py\n"},
}

_GETINI_PLUGIN = """import json, os
def pytest_configure(config):
    keys = ("python_files", "python_classes", "python_functions")
    with open(os.environ["LCB_GETINI_OUT"], "w") as fh:
        json.dump({k: list(config.getini(k)) for k in keys}, fh)
"""


def _pytest_getini(repo: Path, tmp_path: Path) -> dict[str, list[str]] | None:
    """What pytest itself reads from `repo`'s config, or None when pytest refuses the config."""
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    (plugin_dir / "lcb_getini.py").write_text(_GETINI_PLUGIN, encoding="utf-8")
    out = tmp_path / "getini.json"
    env = {"PYTHONPATH": str(plugin_dir), "LCB_GETINI_OUT": str(out), "PYTEST_ADDOPTS": "", "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "lcb_getini", "-p", "no:cacheprovider", "--co", "-q"],
        cwd=repo, env={**os.environ, **env}, capture_output=True, text=True, check=False,
    )
    return json.loads(out.read_text(encoding="utf-8")) if out.exists() else None


# pytest 9 added pytest.toml, .pytest.toml and [tool.pytest], and takes an empty .pytest.ini; lcb follows
# pytest 9, so these cases only agree with pytest 9 or newer.
PYTEST9_ONLY = {"pytest_toml_beats_pytest_ini", "pyproject_native", "pyproject_both_tables", "pytest_toml_top_level",
                "pytest_toml_string_value", "dot_pytest_ini_empty_wins"}
PYTEST_MAJOR = int(pytest.__version__.split(".")[0])


@pytest.mark.parametrize("name", list(CONFIGS))
def test_base_patterns_match_what_pytest_reads(tmp_path: Path, name: str) -> None:
    if name in PYTEST9_ONLY and PYTEST_MAJOR < 9:
        pytest.skip(f"pytest {pytest.__version__} predates the pytest 9 config lookup lcb follows")
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "x\n", **CONFIGS[name]})
    expected = _pytest_getini(repo, tmp_path)
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    if expected is None:
        with pytest.raises(PytestConfigError):
            base_pytest_patterns(repo, base)
        return
    assert {k: list(v) for k, v in base_pytest_patterns(repo, base).items()} == expected
    if name in ("none", "empty_pytest_ini_wins", "dot_pytest_ini_empty_wins"):
        assert expected == DEFAULTS


def test_base_patterns_come_from_the_base_commit_not_the_tree(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"pytest.ini": "[pytest]\npython_files = check_*.py\n"})
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "pytest.ini").write_text("[pytest]\npython_files = nothing_*.py\n", encoding="utf-8")
    assert base_pytest_patterns(repo, base)["python_files"] == ("check_*.py",)


def test_a_symlinked_base_config_is_refused(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"cfg/real.ini": "[pytest]\npython_files = a_*.py\n"})
    (repo / "pytest.ini").symlink_to("cfg/real.ini")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", "link")
    with pytest.raises(PytestConfigError):
        base_pytest_patterns(repo, git_run(repo, "rev-parse", "HEAD").stdout.strip())


@pytest.mark.parametrize("pattern", ["check_*.py", "test_*.py", "*_test.py", "tests/*.py", "*/sub/check_*.py",
                                     "test_[ab].py", "Test_*.py", "/abs/repo/tests/*.py", "*.py"])
@pytest.mark.parametrize("rel", ["tests/check_a.py", "tests/sub/check_b.py", "test_a.py", "tests/test_b.py",
                                 "a_test.py", "Test_a.py", "other/tests/x.py"])
def test_file_patterns_match_like_pytest(pattern: str, rel: str) -> None:
    path = Path("/abs/repo") / rel
    assert pytest_file_matches(path, (pattern,)) is fnmatch_ex(pattern, path)


@pytest.mark.parametrize("options", [("test",), ("check",), ("*_spec",), ("Check", "Suite*"), ("t?",), ("[ab]x",)])
@pytest.mark.parametrize("name", ["test_x", "testx", "check_x", "x_spec", "x_spec_y", "CheckThing", "MySuite",
                                  "Test", "t?", "tx", "ax", "cx"])
def test_class_and_function_options_match_like_pytest(name: str, options: tuple[str, ...]) -> None:
    collector = SimpleNamespace(config=SimpleNamespace(getini=lambda _key: list(options)))
    expected = PyCollector._matches_prefix_or_glob_option(collector, "python_functions", name)  # type: ignore[arg-type]
    assert pytest_name_matches(name, options) is expected


# --- end to end ----------------------------------------------------------------------------------

PYTEST = [sys.executable, "-m", "pytest"]
CHECK_FILE = (
    "from src.app import f\n\n\n"
    "def check_f():\n    assert f() == 1\n\n\n"
    "def check_g():\n    assert f()\n\n\n"
    "class SuiteApp:\n    def check_m(self):\n        assert f()\n"
)


def _repo(tmp_path: Path, policy: dict[str, Any], files: dict[str, str]) -> tuple[Path, str]:
    base_files = {
        ".gitignore": "__pycache__/\n",
        "src/__init__.py": "",
        "src/app.py": "def f():\n    return 1\n",
        "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
        POLICY_PATH: json.dumps({"schema_version": "1.0", "protected_paths": [], "approvers": [], **policy}) + "\n",
        **files,
    }
    repo = init_git_repo(tmp_path / "repo", files=base_files)
    return repo, git_run(repo, "rev-parse", "HEAD").stdout.strip()


def _commit(repo: Path, rel: str, text: str) -> None:
    (repo / rel).write_text(text, encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", "change")


def _ci(run_lcb: Runner, repo: Path, base: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base, "--run-verify",
                  env={"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_ADDOPTS": ""})
    return res.returncode, json.loads(res.stdout)


CI_POLICY = {
    "verify_commands": [PYTEST],
    "ci_commands": [[*PYTEST, "-q", "-p", "no:cacheprovider", "tests"]],
    "locked_tests": ["tests/check_app.py"],
}
PYPROJECT = (
    '[tool.pytest.ini_options]\npython_files = "check_*.py test_*.py"\n'
    'python_classes = ["Suite"]\npython_functions = "check test"\npythonpath = "."\n'
)


def test_ci_checks_locked_tests_by_base_class_and_function_patterns(tmp_path: Path, run_lcb: Runner) -> None:
    repo, base = _repo(tmp_path, CI_POLICY, {"pyproject.toml": PYPROJECT, "tests/check_app.py": CHECK_FILE})
    rc, out = _ci(run_lcb, repo, base)
    assert rc == 0, out
    assert out["tests_executed"] == 4, out

    _commit(repo, "tests/conftest.py", "def pytest_collection_modifyitems(config, items):\n"
                                       '    items[:] = [i for i in items if "check_m" not in i.nodeid]\n')
    rc, out = _ci(run_lcb, repo, base)
    assert rc == 3, out
    [viol] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run"]
    assert viol["missing_tests"] == ["tests/check_app.py::SuiteApp::check_m"], viol


def test_ci_keeps_the_base_patterns_when_the_change_edits_the_config(tmp_path: Path, run_lcb: Runner) -> None:
    repo, base = _repo(tmp_path, CI_POLICY, {"pyproject.toml": PYPROJECT, "tests/check_app.py": CHECK_FILE})
    _commit(repo, "pyproject.toml", PYPROJECT.replace("check_*.py ", ""))
    rc, out = _ci(run_lcb, repo, base)
    assert rc == 3, out
    [viol] = [v for v in out["violations"] if v["code"] == "locked_tests_not_run"]
    assert viol["path"] == "tests/check_app.py" and len(viol["missing_tests"]) == 3, viol


def test_ci_fails_closed_on_an_unreadable_base_config(tmp_path: Path, run_lcb: Runner) -> None:
    policy = {**CI_POLICY, "locked_tests": ["tests/test_app.py"]}
    repo, base = _repo(tmp_path, policy, {"setup.cfg": "[pytest]\npython_files = test_*.py\n"})
    _commit(repo, "setup.cfg", "[tool:pytest]\n")
    rc, out = _ci(run_lcb, repo, base)
    assert rc == 3, out
    assert any(v["code"] == "locked_tests_not_run" and v["path"] is None and "setup.cfg" in v["message"]
               for v in out["violations"]), out


def test_ci_ignores_locked_files_pytest_would_not_collect(tmp_path: Path, run_lcb: Runner) -> None:
    """`python_files = test_*` also names `tests/test_data.json`; pytest only collects `.py` files."""
    policy = {**CI_POLICY, "locked_tests": ["tests/**"]}
    repo, base = _repo(tmp_path, policy, {"pytest.ini": "[pytest]\npython_files = test_*\npythonpath = .\n",
                                          "tests/test_data.json": "{}\n"})
    rc, out = _ci(run_lcb, repo, base)
    assert rc == 0, out


# A stand-in for `uv run` that needs no uv: like real uv (0.13.10), `--env-file` fills only variables
# that are unset, then the command runs. Real uv is checked below when it is installed.
FAKE_UV_ENV_FILE = """import os, sys
args = sys.argv[1:]
assert args[0] == "run", args
args = args[1:]
while args[0] == "--env-file":
    for line in open(args[1], encoding="utf-8").read().splitlines():
        key, _, value = line.partition("=")
        os.environ.setdefault(key, value)
    args = args[2:]
os.execvp(args[0], args)
"""


def test_an_env_file_cannot_bring_back_pytest_addopts(tmp_path: Path, run_lcb: Runner) -> None:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "uv"
    fake.write_text(f"#!{sys.executable}\n{FAKE_UV_ENV_FILE}", encoding="utf-8")
    fake.chmod(0o755)
    cmd = [str(fake), "run", "--env-file", ".env", sys.executable, "-m", "pytest"]
    repo, _ = _repo(tmp_path, {"verify_commands": [cmd], "ci_commands": [], "locked_tests": []},
                    {".env": "PYTEST_ADDOPTS=--collect-only\nPYTEST_PLUGINS=no_such_plugin\n", "conftest.py": ""})
    res = run_lcb("--repo", str(repo), "verify", "--", *cmd, "-q", "-p", "no:cacheprovider", "tests",
                  env={"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_ADDOPTS": "-x"})
    receipt = json.loads((repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    assert res.returncode == 0, res.stdout
    assert receipt["tests_executed"] == 1 and receipt["env_removed"] == ["PYTEST_ADDOPTS"], receipt


# --- real uv -------------------------------------------------------------------------------------

UV = shutil.which("uv")
needs_uv = pytest.mark.skipif(UV is None, reason="uv is not installed")


def _uv_cmd(*middle: str) -> list[str]:
    """A real `uv run` that needs no network: no project, this interpreter (it has pytest)."""
    assert UV is not None
    return [UV, "run", "--no-project", "--offline", "-p", sys.executable, *middle]


@needs_uv
@pytest.mark.parametrize(
    "cmd",
    [
        _uv_cmd("--env-file", ".env", "--", "python", "-m", "pytest") if UV else [],
        _uv_cmd("--env-file", ".env", "-m", "pytest") if UV else [],
        _uv_cmd("--env-file=.env", "python", "-I", "-m", "pytest") if UV else [],
    ],
    ids=["python-m", "uv-m", "python-I"],
)
def test_real_uv_run_counts_and_ignores_an_env_file_addopts(tmp_path: Path, run_lcb: Runner, cmd: list[str]) -> None:
    """`.env` sets PYTEST_ADDOPTS=--collect-only; uv would load it if lcb had only removed the variable."""
    repo, _ = _repo(
        tmp_path,
        {"verify_commands": [cmd], "ci_commands": [], "locked_tests": []},
        {".env": "PYTEST_ADDOPTS=--collect-only\n", "conftest.py": ""},
    )
    res = run_lcb("--repo", str(repo), "verify", "--", *cmd, "-q", "-p", "no:cacheprovider", "--", "tests",
                  env={"PYTHONDONTWRITEBYTECODE": ""})
    receipt = json.loads((repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    assert res.returncode == 0, res.stdout
    assert receipt["tests_executed"] == 1 and receipt["passed"] is True, receipt
    assert not list(repo.rglob("*.pyc")), "bytecode written into the tree"

    res = run_lcb("--repo", str(repo), "verify", "--", *cmd, "-q", "-p", "no:cacheprovider", "--collect-only",
                  "tests", env={"PYTHONDONTWRITEBYTECODE": "1"})
    assert res.returncode == 3 and json.loads(res.stdout)["code"] == "empty_oracle", res.stdout


@needs_uv
def test_real_uv_run_in_ci_runs_locked_tests(tmp_path: Path, run_lcb: Runner) -> None:
    cmd = [*_uv_cmd("-m", "pytest"), "-q", "-p", "no:cacheprovider", "tests"]
    repo, base = _repo(tmp_path, {"verify_commands": [], "ci_commands": [cmd], "locked_tests": ["tests/test_app.py"]},
                       {"pytest.ini": "[pytest]\npythonpath = .\n"})
    rc, out = _ci(run_lcb, repo, base)
    assert rc == 0, out
    _commit(repo, "tests/conftest.py", "import pytest\n\n\n@pytest.fixture(autouse=True)\n"
                                       "def _skip():\n    pytest.skip('no')\n")
    rc, out = _ci(run_lcb, repo, base)
    assert rc == 3 and "locked_tests_not_run" in {v["code"] for v in out["violations"]}, out

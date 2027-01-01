"""Unit tests for P11.U1 `scope_rules`: scope validation, the one command matcher and the oracle rule."""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib.git_ops import EXIT_CLI_ERROR, LcbError, is_test_path
from lib.junit import PytestConfigError
from lib.scope_rules import (
    allowed_by_scope,
    commands_match,
    executed_node_ids,
    executed_test_files,
    is_locked_non_python_test,
    locked_files,
    oracle_problem,
    resolve_audit_base,
    validate_scope,
)

FILES = {
    "src/app.py": "x = 1\n",
    "tests/test_app.py": "def test_x():\n    pass\n",
    "tests/test_other.py": "def test_y():\n    pass\n",
}


def _scope(**fields: Any) -> dict[str, Any]:
    scope = {
        "lane": "direct",
        "allowed_paths": ["src/**"],
        "locked_test_paths": [],
        "base_ref": "HEAD",
        "verification_cmd": None,
    }
    scope.update(fields)
    return scope


def _receipt(**fields: Any) -> dict[str, Any]:
    receipt = {
        "cmd": ["pytest", "-q"],
        "tests_executed": 2,
        "executed_test_files": ["tests/test_app.py"],
        "executed_tests": ["tests/test_app.py::test_x"],
    }
    receipt.update(fields)
    return receipt


@pytest.mark.parametrize(
    ("field", "value"),
    [("lane", "stop-for-human"), ("lane", "Direct"), ("lane", None)],
)
def test_validate_scope_enforces_the_schema_enum(field: str, value: Any) -> None:
    with pytest.raises(LcbError) as caught:
        validate_scope(_scope(**{field: value}))
    assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_scope")
    assert caught.value.details == {"field": field, "value": value}


def test_validate_scope_accepts_every_schema_lane_and_ignores_the_old_cap_field() -> None:
    for lane in ("direct", "plan", "wave", "stop_for_human"):
        assert validate_scope(_scope(lane=lane))["lane"] == lane
    for old in (0, 10, -1, "3", None):  # scope files written before the file cap was removed
        assert validate_scope(_scope(max_nontest_files=old))["lane"] == "direct"
    with pytest.raises(LcbError) as caught:
        validate_scope({"lane": "direct"})
    assert caught.value.code == "invalid_scope"
    assert "allowed_paths" in caught.value.details["missing"]


def test_validate_scope_refuses_a_glob_the_matcher_cannot_compile() -> None:
    """P11.U2 line (FOLLOWUPS:249): a reversed bracket range in allowed_paths or locked_test_paths is exit 2
    `invalid_scope` at load, not a runtime `re.error` that denies every guard call; valid bracket globs pass."""
    for field in ("allowed_paths", "locked_test_paths"):
        with pytest.raises(LcbError) as caught:
            validate_scope(_scope(**{field: ["src/[z-a].ts"]}))
        assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_scope")
        assert caught.value.details == {"field": field, "pattern": "src/[z-a].ts"}, caught.value.details
    ok = _scope(allowed_paths=["app/[id]/**", "src/[...slug].ts"], locked_test_paths=["tests/[a-z]*.py"])
    assert validate_scope(ok)["lane"] == "direct"


def test_guard_refuses_a_scope_whose_globs_cannot_compile(tmp_path: Path, run_lcb) -> None:
    """A scope holding a reversed bracket range never reaches matching: guard refuses it at load."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    scope = _scope(allowed_paths=["src/[z-a].ts"])
    (repo / ".lcb").mkdir()
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope), encoding="utf-8")
    res = run_lcb("--repo", str(repo), "guard")
    assert res.returncode == EXIT_CLI_ERROR, res.stdout + res.stderr
    out = json.loads(res.stdout)
    assert out["code"] == "invalid_scope" and "src/[z-a].ts" in out["error"], out


@pytest.mark.parametrize(
    "receipt_cmd",
    [
        "pytest -q tests",
        ["pytest", "-q", "tests"],
        ["bash", "-c", "pytest -q tests"],
        ["sh", "-c", " pytest -q tests "],
    ],
)
def test_commands_match_accepts_the_same_command(receipt_cmd: Any) -> None:
    assert commands_match(receipt_cmd, "pytest -q tests")


@pytest.mark.parametrize(
    "receipt_cmd",
    [
        "pytest -q",
        ["pytest", "-q"],
        ["bash", "-c", "pytest -q"],
        ["bash", "-lc", "pytest -q tests"],
        ["zsh", "-c", "pytest -q tests"],
        None,
    ],
)
def test_commands_match_refuses_another_command(receipt_cmd: Any) -> None:
    assert not commands_match(receipt_cmd, "pytest -q tests")


def test_commands_match_without_a_scope_command_accepts_anything() -> None:
    assert commands_match(["true"], None)
    assert commands_match(["true"], "  ")


def test_executed_test_files_takes_the_file_attribute_matching_its_classname(tmp_path: Path) -> None:
    files = {**FILES, "tests/test_app.d/test_y.py": "def test_y():\n    pass\n"}
    repo = init_git_repo(tmp_path / "repo", files=files)
    cases = {
        ("tests/test_app.py", "tests.test_app", "test_x"),
        ("tests/test_other.py", "tests.test_other.TestThing", "test_y"),
        ("tests/test_app.d/test_y.py", "tests.test_app.d.test_y", "test_y"),
        ("tests/test_missing.py", "tests.test_missing", "test_z"),
        ("", "", "test_w"),
    }
    assert executed_test_files(repo, cases) == ["tests/test_app.d/test_y.py", "tests/test_app.py", "tests/test_other.py"]


@pytest.mark.parametrize(
    "case",
    [
        ("", "tests.test_app", "test_x"),  # xunit2 (no file): never mapped from the classname
        ("", "tests.test_app.tests.test_trivial", "test_x"),  # a --junit-prefix the command set
        ("", "tests.test_app.d.test_y", "test_y"),  # a dotted directory beside the locked file
        ("tests/test_app.py", "tests.test_trivial", "test_x"),  # defined in test_app.py, collected elsewhere
        ("tests/test_app.py", "tests.test_appx", "test_x"),
        ("tests/../tests/test_app.py", "tests.test_app", "test_x"),
        (str(Path("/abs/tests/test_app.py")), "tests.test_app", "test_x"),
    ],
)
def test_executed_test_files_never_maps_a_classname_to_another_file(tmp_path: Path, case: tuple) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    assert executed_test_files(repo, {case}) == []


def test_executed_node_ids_builds_the_pytest_node_id_from_file_classname_and_name(tmp_path: Path) -> None:
    """P13.U8: `<file>::<classes>::<name>`, classes from the classname without its module prefix, parameters
    kept; only the cases `executed_test_files` accepts count (same file attribute, same classname rule)."""
    files = {
        **FILES,
        "tests/test_app.d/test_y.py": "def test_y():\n    pass\n",
        "tests/test_classes.py": "class TestA:\n    class TestB:\n        def test_m(self):\n            pass\n",
    }
    repo = init_git_repo(tmp_path / "repo", files=files)
    cases = {
        ("tests/test_app.py", "tests.test_app", "test_x"),
        ("tests/test_app.py", "tests.test_app", "test_g[1]"),  # parameters are kept
        ("tests/test_classes.py", "tests.test_classes.TestA.TestB", "test_m"),
        ("tests/test_app.d/test_y.py", "tests.test_app.d.test_y", "test_y"),
        ("tests/test_missing.py", "tests.test_missing", "test_z"),  # not an existing file
        ("tests/test_app.py", "tests.test_other", "test_w"),  # classname of another module
        ("", "", "test_v"),  # no file attribute
    }
    assert executed_node_ids(repo, cases) == [
        "tests/test_app.d/test_y.py::test_y",
        "tests/test_app.py::test_g[1]",
        "tests/test_app.py::test_x",
        "tests/test_classes.py::TestA::TestB::test_m",
    ]
    assert executed_node_ids(repo, set()) == []


def test_oracle_problem_needs_every_locked_test_the_static_inventory_lists(tmp_path: Path) -> None:
    """P13.U8: under `tests/**` with both files executed, a receipt missing one listed node id is refused with
    that id named; any parametrized instance satisfies its function; a receipt without the key executes none."""
    files = {
        **FILES,
        "tests/test_g.py": (
            "import pytest\n\n\n@pytest.mark.parametrize('n', [1, 2])\ndef test_g(n):\n    assert n\n"
        ),
    }
    repo = init_git_repo(tmp_path / "repo", files=files)
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["tests/**"])
    both = ["tests/test_app.py", "tests/test_g.py", "tests/test_other.py"]
    full = [
        "tests/test_app.py::test_x",
        "tests/test_g.py::test_g[1]",
        "tests/test_g.py::test_g[2]",
        "tests/test_other.py::test_y",
    ]
    assert oracle_problem(repo, _receipt(executed_test_files=both, executed_tests=full), scope) is None
    # one parametrized instance is enough for its function; the other tests stay covered
    assert oracle_problem(repo, _receipt(executed_test_files=both, executed_tests=full[:1] + full[2:]), scope) is None
    problem = oracle_problem(repo, _receipt(executed_test_files=both, executed_tests=full[:2]), scope)
    assert problem is not None and "tests/test_other.py::test_y" in problem, problem
    assert "without -k/--deselect/--ignore" in problem, problem
    # a receipt written before P13.U8 (no executed_tests key) counts as having executed none
    problem = oracle_problem(repo, _receipt(executed_test_files=both, executed_tests=None), scope)
    assert problem is not None and "tests/test_app.py::test_x" in problem, problem


def test_oracle_problem_names_the_first_five_missing_node_ids_then_counts_the_rest(tmp_path: Path) -> None:
    files = {**FILES, **{f"tests/test_{i:02d}.py": f"def test_{i:02d}():\n    pass\n" for i in range(7)}}
    repo = init_git_repo(tmp_path / "repo", files=files)
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["tests/**"])
    ran = sorted(f"tests/test_{i:02d}.py" for i in range(7)) + ["tests/test_app.py", "tests/test_other.py"]
    problem = oracle_problem(repo, _receipt(executed_test_files=ran, executed_tests=[]), scope)
    assert problem is not None and "and 4 more" in problem, problem
    assert problem.count("::") == 5, problem  # only the first five node ids are listed


def test_oracle_problem_lists_the_locked_tests_from_the_locked_base_copy(tmp_path: Path) -> None:
    """The inventory reads the blob at `locked_tests_base_ref` (else `base_ref`), never the working tree: a
    test added to the working tree after the base is not required, one removed there still is."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    base = git_head(repo)
    (repo / "tests" / "test_app.py").write_text(
        "def test_x():\n    pass\n\n\ndef test_added():\n    pass\n", encoding="utf-8"
    )
    scope = _scope(base_ref=base, locked_test_paths=["tests/test_app.py"])
    assert oracle_problem(repo, _receipt(executed_tests=["tests/test_app.py::test_x"]), scope) is None
    assert oracle_problem(repo, _receipt(executed_tests=["tests/test_app.py::test_added"]), scope) is not None


def test_oracle_problem_keeps_a_disabled_or_unreadable_base_module_on_the_per_file_rule(tmp_path: Path) -> None:
    """A base copy `_module_disables_collection` exempts lists nothing (the file is not required at all), and
    a locked file that is no blob at the base keeps the per-file rule only."""
    disabled = "__test__ = False\n\n\ndef test_d():\n    pass\n"
    repo = init_git_repo(tmp_path / "repo", files={**FILES, "tests/test_disabled.py": disabled})
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["tests/**"])
    both = ["tests/test_app.py", "tests/test_disabled.py", "tests/test_other.py"]
    ids = ["tests/test_app.py::test_x", "tests/test_other.py::test_y"]
    assert oracle_problem(repo, _receipt(executed_test_files=both, executed_tests=ids), scope) is None
    # a file added after the base (not a blob there) keeps the per-file rule, not a per-test one
    (repo / "tests" / "test_new.py").write_text("def test_n():\n    pass\n", encoding="utf-8")
    ran = [*both, "tests/test_new.py"]
    assert oracle_problem(repo, _receipt(executed_test_files=ran, executed_tests=ids), scope) is None


def test_oracle_problem_with_verification_cmd_only_matches_the_command(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    scope = _scope(verification_cmd="pytest -q", locked_test_paths=["tests/test_other.py"])
    assert oracle_problem(repo, _receipt(tests_executed=None), scope) is None
    problem = oracle_problem(repo, _receipt(cmd=["true"]), scope)
    assert problem is not None and "does not match" in problem


@pytest.mark.parametrize("executed", [None, 0, True, "3"])
def test_oracle_problem_needs_a_counted_test_without_verification_cmd(tmp_path: Path, executed: Any) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    problem = oracle_problem(repo, _receipt(tests_executed=executed), _scope())
    assert problem is not None and "executed no test" in problem


def test_oracle_problem_needs_every_tracked_locked_file_executed(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    scope = _scope(locked_test_paths=["tests/test_*.py", "tests/test_untracked.py"])
    (repo / "tests" / "test_untracked.py").write_text("def test_u():\n    pass\n", encoding="utf-8")
    problem = oracle_problem(repo, _receipt(), scope)
    assert problem is not None and "tests/test_other.py" in problem and "tests/test_untracked.py" not in problem
    assert oracle_problem(repo, _receipt(executed_test_files=None), scope) is not None
    both = ["tests/test_app.py", "tests/test_other.py"]
    ids = ["tests/test_app.py::test_x", "tests/test_other.py::test_y"]
    assert oracle_problem(repo, _receipt(executed_test_files=both, executed_tests=ids), scope) is None
    (repo / "tests" / "test_other.py").unlink()  # a locked file deleted from the working tree is not required
    assert oracle_problem(repo, _receipt(), scope) is None


# --- the receipt's executed files come from pytest's `file` attribute, not a classname the command controls --

E2E_FILES = {
    ".gitignore": "__pycache__/\n.pytest_cache/\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": (
        "import unittest\n\nfrom src.app import f\n\n\n"
        "class TestF(unittest.TestCase):\n    def test_f(self):\n        self.assertEqual(f(), 1)\n"
    ),
}
TRIVIAL = "def test_trivial():\n    assert True\n"
PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def _locked_repo(tmp_path: Path, run_lcb, src: str) -> Path:
    """A policy-less repo whose scope locks tests/test_app.py, without verification_cmd, src/app.py edited."""
    repo = init_git_repo(tmp_path / "repo", files=E2E_FILES)
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--locked-tests", "tests/test_app.py",
    )
    assert res.returncode == 0, res.stdout + res.stderr
    (repo / "src" / "app.py").write_text(src, encoding="utf-8")
    return repo


def _verify_then_guard(repo: Path, run_lcb, cmd: list[str], env: dict[str, str] | None = None) -> dict[str, Any]:
    res = run_lcb("--repo", str(repo), "verify", "--", *cmd, env=env)
    receipt = json.loads(res.stdout)
    assert res.returncode == 0 and receipt["passed"] is True and receipt["tests_executed"] >= 1, res.stdout + res.stderr
    guard = run_lcb("--repo", str(repo), "guard")
    out = json.loads(guard.stdout)
    out["_rc"], out["_receipt"] = guard.returncode, receipt
    return out


@pytest.mark.parametrize(
    ("trivial_rel", "args", "env"),
    [
        ("tests/test_trivial.py", ["--junit-prefix=tests.test_app", "tests/test_trivial.py"], None),
        ("tests/test_trivial.py", ["tests/test_trivial.py"], {"PYTEST_ADDOPTS": "--junit-prefix=tests.test_app"}),
        ("tests/test_trivial.py", ["-o", "junit_family=xunit2", "--junit-prefix=tests.test_app",
                                   "tests/test_trivial.py"], None),
        ("tests/test_app.d/test_y.py", ["tests/test_app.d"], None),
    ],
    ids=["junit_prefix", "pytest_addopts", "xunit2_prefix", "dotted_dir"],
)
def test_planted_classname_bypass_does_not_cover_the_locked_file(
    tmp_path: Path, run_lcb, trivial_rel: str, args: list[str], env: dict[str, str] | None
) -> None:
    repo = _locked_repo(tmp_path, run_lcb, "def f():\n    return 2\n")  # the locked test would now fail
    (repo / trivial_rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / trivial_rel).write_text(TRIVIAL, encoding="utf-8")
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, *args], env)
    codes = {v.get("code") for v in out.get("violations", [])}
    assert out["_rc"] == 3 and "stale_or_missing_verify_receipt" in codes, out
    assert "tests/test_app.py" in json.dumps(out.get("violations")), out
    assert out["_receipt"]["executed_test_files"] == [trivial_rel], out["_receipt"]
    assert out["_receipt"]["cmd"] == [*PYTEST, *args], "the receipt keeps the command as given"


def test_running_the_locked_file_passes_whatever_prefix_the_command_sets(tmp_path: Path, run_lcb) -> None:
    """Control: lcb's own options follow the command's, so a prefix or addopts cannot hide an honest run."""
    repo = _locked_repo(tmp_path, run_lcb, "def f():\n    return 1  # edited\n")
    env = {"PYTEST_ADDOPTS": "--junit-prefix=elsewhere -o junit_family=xunit2"}
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, "--junit-prefix=x.y", "tests/test_app.py"], env)
    assert out["_receipt"]["executed_test_files"] == ["tests/test_app.py"], out["_receipt"]
    assert out["_rc"] == 0 and out.get("verify_fresh") is True, out


def test_unittest_receipt_cannot_cover_a_locked_file(tmp_path: Path, run_lcb) -> None:
    """unittest gives no per-file attribution, so under locked files without verification_cmd it fails closed."""
    repo = _locked_repo(tmp_path, run_lcb, "def f():\n    return 1  # edited\n")
    (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
    out = _verify_then_guard(repo, run_lcb, [sys.executable, "-m", "unittest", "tests.test_app"])
    assert out["_receipt"]["executed_test_files"] is None, out["_receipt"]
    codes = {v.get("code") for v in out.get("violations", [])}
    assert out["_rc"] == 3 and "stale_or_missing_verify_receipt" in codes, out


# --- a directory lock requires only the files pytest collects as test modules, by the base's python_files --

DIR_LOCK_FILES = {
    ".gitignore": "__pycache__/\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/__init__.py": "",
    "tests/conftest.py": "import pytest\n",
    "tests/helpers.py": "def one():\n    return 1\n",
    "tests/data/fixture.json": '{"a": 1}\n',
    "tests/test_one.py": "from src.app import f\nfrom tests.helpers import one\n\n\ndef test_one():\n    assert f() == one()\n",
    "tests/test_two.py": "from src.app import f\n\n\ndef test_two():\n    assert f() == 1\n",
}


def _dir_locked_repo(tmp_path: Path, run_lcb) -> Path:
    """A policy-less repo whose scope locks `tests/**` without verification_cmd, src/app.py edited."""
    repo = init_git_repo(tmp_path / "repo", files=DIR_LOCK_FILES)
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "pytest.ini",
        "--locked-tests", "tests/**",
    )
    assert res.returncode == 0, res.stdout + res.stderr
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # edited\n", encoding="utf-8")
    return repo


def test_directory_lock_passes_when_every_test_module_ran(tmp_path: Path, run_lcb) -> None:
    """`__init__.py`, `conftest.py`, a helper and a data file under the lock are never executed: not required."""
    repo = _dir_locked_repo(tmp_path, run_lcb)
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, "tests"])
    assert out["_receipt"]["executed_test_files"] == ["tests/test_one.py", "tests/test_two.py"], out["_receipt"]
    assert out["_rc"] == 0 and out.get("verify_fresh") is True, out


@pytest.mark.parametrize(
    "skip", [["--deselect", "tests/test_two.py::test_two"], ["--ignore", "tests/test_two.py"]], ids=["deselect", "ignore"]
)
def test_directory_lock_refuses_a_skipped_test_module(tmp_path: Path, run_lcb, skip: list[str]) -> None:
    repo = _dir_locked_repo(tmp_path, run_lcb)
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, *skip, "tests"])
    assert out["_receipt"]["executed_test_files"] == ["tests/test_one.py"], out["_receipt"]
    refusals = [v for v in out.get("violations", []) if v.get("code") == "stale_or_missing_verify_receipt"]
    assert out["_rc"] == 3 and refusals, out
    assert "['tests/test_two.py']" in refusals[0]["message"], refusals


def test_editing_python_files_in_the_change_cannot_drop_a_locked_module(tmp_path: Path, run_lcb) -> None:
    """The change narrows pytest's `python_files` so test_two.py is no longer collected; the base's still is."""
    repo = _dir_locked_repo(tmp_path, run_lcb)
    (repo / "pytest.ini").write_text("[pytest]\npython_files = test_one.py\n", encoding="utf-8")
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, "tests"])
    assert out["_receipt"]["executed_test_files"] == ["tests/test_one.py"], out["_receipt"]
    refusals = [v for v in out.get("violations", []) if v.get("code") == "stale_or_missing_verify_receipt"]
    assert out["_rc"] == 3 and refusals, out
    assert "['tests/test_two.py']" in refusals[0]["message"], refusals


def git_head(repo: Path) -> str:
    return git_run(repo, "rev-parse", "HEAD").stdout.strip()


def test_oracle_problem_takes_python_files_from_the_base_commit(tmp_path: Path) -> None:
    files = {
        **FILES,
        "pytest.ini": "[pytest]\npython_files = check_*.py\n",
        "tests/check_a.py": "def test_a():\n    pass\n",
        "web/a.test.ts": "test('a', () => {});\n",
        "web/fixture.json": "{}\n",
    }
    repo = init_git_repo(tmp_path / "repo", files=files)
    base = git_head(repo)
    scope = _scope(base_ref=base, locked_test_paths=["tests/**", "web/**"])
    # check_a.py matches only the base's python_files; test_app.py/test_other.py match pytest's defaults, which
    # a configuration can only add to, never remove from.
    problem = oracle_problem(repo, _receipt(executed_test_files=[]), scope)
    expected = "['tests/check_a.py', 'tests/test_app.py', 'tests/test_other.py', 'web/a.test.ts']"
    assert problem is not None and expected in problem, problem
    # A non-Python test file stays required: a pytest receipt can never cover it (verification_cmd can).
    assert oracle_problem(repo, _receipt(executed_test_files=["tests/check_a.py"]), scope) is not None
    # The working tree's python_files does not count, only the base's.
    (repo / "pytest.ini").write_text("[pytest]\npython_files = test_*.py\n", encoding="utf-8")
    problem = oracle_problem(repo, _receipt(executed_test_files=["tests/test_app.py", "tests/test_other.py"]), scope)
    assert problem is not None and "['tests/check_a.py', 'web/a.test.ts']" in problem, problem


def test_oracle_problem_refuses_an_unreadable_base_pytest_configuration(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={**FILES, "pytest.ini": "[pytest]\n[pytest]\n"})
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["tests/**"])
    both = ["tests/test_app.py", "tests/test_other.py"]
    problem = oracle_problem(repo, _receipt(executed_test_files=both), scope)
    assert problem is not None and "Cannot read the pytest configuration" in problem, problem


# --- pytest configuration can only add locked modules to the requirement, never remove one --------------------


def _refusal(out: dict[str, Any]) -> str:
    refusals = [v for v in out.get("violations", []) if v.get("code") == "stale_or_missing_verify_receipt"]
    assert out["_rc"] == 3 and refusals, out
    return refusals[0]["message"]


def test_committed_python_files_and_re_triage_cannot_drop_a_default_named_locked_module(
    tmp_path: Path, run_lcb
) -> None:
    """A re-triage moves base_ref to HEAD, so a committed `python_files` is the base's; test_two.py still counts."""
    repo = _dir_locked_repo(tmp_path, run_lcb)
    (repo / "pytest.ini").write_text("[pytest]\npython_files = test_one.py\n", encoding="utf-8")
    git_run(repo, "add", "pytest.ini", "src/app.py")
    git_run(repo, "commit", "-q", "-m", "narrow python_files")
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "pytest.ini",
        "--locked-tests", "tests/**",
    )
    assert res.returncode == 0, res.stdout + res.stderr
    scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    assert scope["base_ref"] == git_head(repo), scope
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, "tests"])
    assert out["_receipt"]["executed_test_files"] == ["tests/test_one.py"], out["_receipt"]
    assert "['tests/test_two.py']" in _refusal(out)


def test_exact_named_lock_is_required_whatever_python_files_says(tmp_path: Path, run_lcb) -> None:
    """`--locked-tests tests/smoke.py` names a module pytest runs when given, though `python_files` misses it."""
    files = {**DIR_LOCK_FILES, "tests/smoke.py": "def test_smoke():\n    assert True\n"}
    repo = init_git_repo(tmp_path / "repo", files=files)
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**",
        "--locked-tests", "tests/smoke.py",
    )
    assert res.returncode == 0, res.stdout + res.stderr
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # edited\n", encoding="utf-8")
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, "tests/test_one.py"])
    assert out["_receipt"]["executed_test_files"] == ["tests/test_one.py"], out["_receipt"]
    assert "['tests/smoke.py']" in _refusal(out)
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, "tests/smoke.py", "tests/test_one.py"])
    assert out["_receipt"]["executed_test_files"] == ["tests/smoke.py", "tests/test_one.py"], out["_receipt"]
    assert out["_rc"] == 0 and out.get("verify_fresh") is True, out


def test_oracle_problem_never_requires_package_files_conftest_helpers_or_data(tmp_path: Path) -> None:
    """Exact-named `conftest.py`/`__init__.py` and a glob-free directory lock add no non-test file."""
    repo = init_git_repo(tmp_path / "repo", files=DIR_LOCK_FILES)
    locks = ["tests/**", "tests", "tests/conftest.py", "tests/__init__.py", "tests/data/fixture.json"]
    scope = _scope(base_ref=git_head(repo), locked_test_paths=locks)
    both = ["tests/test_one.py", "tests/test_two.py"]
    ids = ["tests/test_one.py::test_one", "tests/test_two.py::test_two"]
    assert oracle_problem(repo, _receipt(executed_test_files=both, executed_tests=ids), scope) is None
    problem = oracle_problem(repo, _receipt(executed_test_files=["tests/test_one.py"]), scope)
    assert problem is not None and "['tests/test_two.py']" in problem, problem


def _check_config_repo(tmp_path: Path, run_lcb) -> Path:
    """`_dir_locked_repo` whose base pytest.ini collects `check_*.py`; tests/check_a.py is a locked module."""
    files = {
        **DIR_LOCK_FILES,
        "pytest.ini": "[pytest]\npython_files = check_*.py\n",
        "tests/check_a.py": "def test_a():\n    assert True\n",
    }
    repo = init_git_repo(tmp_path / "repo", files=files)
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "pytest.ini",
        "--locked-tests", "tests/**",
    )
    assert res.returncode == 0, res.stdout + res.stderr
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # edited\n", encoding="utf-8")
    return repo


def _commit_config_and_re_triage(repo: Path, run_lcb) -> None:
    """Commit `python_files = test_*.py`, re-triage: base_ref moves to HEAD, locked_tests_base_ref stays."""
    pinned = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))["locked_tests_base_ref"]
    (repo / "pytest.ini").write_text("[pytest]\npython_files = test_*.py\n", encoding="utf-8")
    git_run(repo, "add", "pytest.ini", "src/app.py")
    git_run(repo, "commit", "-q", "-m", "collect test_*.py only")
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "pytest.ini",
        "--locked-tests", "tests/**",
    )
    assert res.returncode == 0, res.stdout + res.stderr
    scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    assert scope["base_ref"] == git_head(repo) and scope["locked_tests_base_ref"] == pinned != scope["base_ref"], scope
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # edited again\n", encoding="utf-8")


def test_committed_python_files_and_re_triage_cannot_drop_a_module_of_the_pinned_config(
    tmp_path: Path, run_lcb
) -> None:
    """base_ref's config no longer collects check_a.py; locked_tests_base_ref's still does, so it stays required."""
    repo = _check_config_repo(tmp_path, run_lcb)
    _commit_config_and_re_triage(repo, run_lcb)
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, "tests"])
    assert out["_receipt"]["executed_test_files"] == ["tests/test_one.py", "tests/test_two.py"], out["_receipt"]
    assert "['tests/check_a.py']" in _refusal(out)


def test_re_triaged_scope_passes_when_every_locked_module_ran(tmp_path: Path, run_lcb) -> None:
    repo = _check_config_repo(tmp_path, run_lcb)
    _commit_config_and_re_triage(repo, run_lcb)
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, "tests/check_a.py", "tests/test_one.py", "tests/test_two.py"])
    expected = ["tests/check_a.py", "tests/test_one.py", "tests/test_two.py"]
    assert out["_receipt"]["executed_test_files"] == expected, out["_receipt"]
    assert out["_rc"] == 0 and out.get("verify_fresh") is True, out


def test_oracle_problem_refuses_an_unreadable_pinned_pytest_configuration(tmp_path: Path) -> None:
    """A readable base_ref does not pass around an unreadable config at locked_tests_base_ref; an unresolvable
    locked_tests_base_ref refuses the same way instead of falling back to base_ref alone."""
    repo = init_git_repo(tmp_path / "repo", files={**FILES, "pytest.ini": "[pytest]\n[pytest]\n"})
    pinned = git_head(repo)
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    git_run(repo, "add", "pytest.ini")
    git_run(repo, "commit", "-q", "-m", "fix config")
    both = ["tests/test_app.py", "tests/test_other.py"]
    scope = _scope(base_ref=git_head(repo), locked_tests_base_ref=pinned, locked_test_paths=["tests/**"])
    problem = oracle_problem(repo, _receipt(executed_test_files=both), scope)
    assert problem is not None and "Cannot read the pytest configuration" in problem, problem
    scope["locked_tests_base_ref"] = "0" * 40
    problem = oracle_problem(repo, _receipt(executed_test_files=both), scope)
    assert problem is not None and "Cannot read the pytest configuration" in problem, problem
    assert "0" * 40 in problem, problem


def test_an_unresolvable_locked_tests_base_ref_never_drops_pinned_coverage(tmp_path: Path) -> None:
    """P11.U1 review round 5: a pinned base that no longer resolves raises the same fail-closed
    `PytestConfigError` as an unreadable configuration, so `oracle_problem` refuses the receipt; a scope
    with no locked test paths has nothing to waive, and a resolvable pinned base keeps its behaviour."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    gone = "0" * 40
    both = ["tests/test_app.py", "tests/test_other.py"]
    scope = _scope(base_ref=git_head(repo), locked_tests_base_ref=gone, locked_test_paths=["tests/**"])
    with pytest.raises(PytestConfigError) as caught:
        locked_files(repo, scope)
    assert gone in str(caught.value), caught.value
    problem = oracle_problem(repo, _receipt(executed_test_files=both), scope)
    assert problem is not None and "Cannot read the pytest configuration" in problem and gone in problem, problem
    # An empty configured lock set is distinguished from an unresolvable base: nothing is waived, no
    # base is read, and an honest receipt still passes (a fresh scope stays valid).
    assert locked_files(repo, dict(scope, locked_test_paths=[])) == []
    assert oracle_problem(repo, _receipt(), dict(scope, locked_test_paths=[])) is None
    # Control: a pinned base that resolves is still read exactly as before.
    assert locked_files(repo, dict(scope, base_ref="HEAD", locked_tests_base_ref=git_head(repo))) == both


def test_guard_fails_closed_on_an_unresolvable_locked_base(tmp_path: Path, run_lcb) -> None:
    """The guard's own diff against the locked base refuses a scope whose locked_tests_base_ref no longer
    resolves (exit 2 invalid_base_ref), so the receipt-oracle refusal is never the only lock on it."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    gone = "0" * 40
    scope = _scope(base_ref="HEAD", locked_tests_base_ref=gone, locked_test_paths=["tests/**"])
    (repo / ".lcb").mkdir()
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope), encoding="utf-8")
    res = run_lcb("--repo", str(repo), "guard")
    assert res.returncode == EXIT_CLI_ERROR, res.stdout + res.stderr
    out = json.loads(res.stdout)
    assert out["code"] == "invalid_base_ref" and gone in out["error"], out


# --- a locked non-Python test is classified by its name: a Ruby spec stays required, data does not ------------

POLYGLOT_FILES = {
    **DIR_LOCK_FILES,
    "spec/models/user_spec.rb": "describe 'User' do\n  it { expect(1).to eq(1) }\nend\n",
    "spec/fixtures/users.yml": "- name: a\n",
    "src/test/java/com/acme/FooTest.java": "class FooTest {}\n",
    "src/test/resources/app.properties": "a=1\n",
}


def test_locked_non_python_source_under_a_test_directory_stays_required(tmp_path: Path) -> None:
    """`user_spec.rb` and `FooTest.java` read as tests by name (`_TEST_NAME_PATTERNS`); their data does not."""
    repo = init_git_repo(tmp_path / "repo", files=POLYGLOT_FILES)
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["spec/**", "src/test/**", "tests/**"])
    both = ["tests/test_one.py", "tests/test_two.py"]
    problem = oracle_problem(repo, _receipt(executed_test_files=both), scope)
    expected = "['spec/models/user_spec.rb', 'src/test/java/com/acme/FooTest.java']"
    assert problem is not None and expected in problem, problem
    # The data and resource files under the same locks are not required, nor is tests/data/fixture.json.
    for rel in ("spec/fixtures/users.yml", "src/test/resources/app.properties", "tests/data/fixture.json"):
        assert rel not in problem, (rel, problem)
    exact = _scope(base_ref=git_head(repo), locked_test_paths=["spec/models/user_spec.rb"])
    problem = oracle_problem(repo, _receipt(executed_test_files=both), exact)
    assert problem is not None and "['spec/models/user_spec.rb']" in problem, problem
    data_only = _scope(base_ref=git_head(repo), locked_test_paths=["spec/fixtures/**", "src/test/resources/**"])
    assert oracle_problem(repo, _receipt(executed_test_files=both), data_only) is None


def test_guard_refuses_a_pytest_receipt_beside_a_locked_ruby_spec(tmp_path: Path, run_lcb) -> None:
    """End to end: `executed_test_files` only ever lists pytest's `.py` files (None for rspec or any other
    runner), so a receipt without `verification_cmd` can never cover the locked spec and guard refuses it."""
    repo = init_git_repo(tmp_path / "repo", files=POLYGLOT_FILES)
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**",
        "--locked-tests", "spec/models/user_spec.rb",
    )
    assert res.returncode == 0, res.stdout + res.stderr
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # edited\n", encoding="utf-8")
    out = _verify_then_guard(repo, run_lcb, [*PYTEST, "tests"])
    assert out["_receipt"]["executed_test_files"] == ["tests/test_one.py", "tests/test_two.py"], out["_receipt"]
    assert "['spec/models/user_spec.rb']" in _refusal(out)


# --- every explicitly named locked file counts; under a glob, any test-directory file but data and helpers ---

NAMED_FILES = {
    **DIR_LOCK_FILES,
    "t/basic.t": "use Test::More;\nok(1);\ndone_testing;\n",
    "test/Counter.t.sol": "contract CounterTest {}\n",
    "features/login.feature": "Feature: login\n",
    "integration/login_check.js": "test('login', () => {});\n",
}


def test_explicitly_named_non_python_locks_are_required(tmp_path: Path) -> None:
    """A glob-free lock names a file someone runs, whatever its language; named data stays unrequired."""
    repo = init_git_repo(tmp_path / "repo", files=NAMED_FILES)
    locks = ["t/basic.t", "test/Counter.t.sol", "features/login.feature", "integration/login_check.js",
             "tests/data/fixture.json", "tests/conftest.py"]
    scope = _scope(base_ref=git_head(repo), locked_test_paths=locks)
    problem = oracle_problem(repo, _receipt(executed_test_files=["tests/test_one.py"]), scope)
    expected = "['features/login.feature', 'integration/login_check.js', 't/basic.t', 'test/Counter.t.sol']"
    assert problem is not None and expected in problem, problem
    assert "fixture.json" not in problem and "conftest.py" not in problem, problem


GLOB_FILES = {
    **DIR_LOCK_FILES,
    "spec/models/user_spec.cr": "describe User do\nend\n",
    "spec/support/helpers.rb": "module Helpers; end\n",
    "spec/spec_helper.rb": "require 'rspec'\n",
    "tests/Foo.Tests.ps1": "Describe 'Foo' { It 'works' { 1 | Should -Be 1 } }\n",
    "tests/fixtures/sample.js": "module.exports = {};\n",
    "tests/data/input.c": "int main(void) { return 0; }\n",
    "tests/.gitkeep": "",
    "test/test_foo.ml": "let () = assert true\n",
    "test/setupTests.js": "global.x = 1;\n",
}


def test_glob_lock_requires_tests_in_any_language_but_not_data_fixtures_or_helpers(tmp_path: Path) -> None:
    """Under a glob only the name counts: `setupTests.js` reads as a test (`*Tests.*`), so it is required."""
    repo = init_git_repo(tmp_path / "repo", files=GLOB_FILES)
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["spec/**", "tests/**", "test/**"])
    both = ["tests/test_one.py", "tests/test_two.py"]
    problem = oracle_problem(repo, _receipt(executed_test_files=both), scope)
    expected = "['spec/models/user_spec.cr', 'test/setupTests.js', 'test/test_foo.ml', 'tests/Foo.Tests.ps1']"
    assert problem is not None and expected in problem, problem
    for rel in ("tests/fixtures/sample.js", "tests/data/input.c", "spec/support/helpers.rb", "spec/spec_helper.rb",
                "tests/data/fixture.json", "tests/.gitkeep"):
        assert rel not in problem, (rel, problem)


def test_refusal_names_the_verification_cmd_way_out_only_for_a_non_python_lock(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=GLOB_FILES)
    receipt = _receipt(executed_test_files=["tests/test_one.py"])
    python_only = oracle_problem(repo, receipt, _scope(base_ref=git_head(repo), locked_test_paths=["tests/*.py"]))
    assert python_only is not None and "['tests/test_two.py']" in python_only, python_only
    assert "--verification-cmd" not in python_only and "without -k/--deselect/--ignore" in python_only
    mixed = _scope(base_ref=git_head(repo), locked_test_paths=["tests/*.py", "spec/**"])
    problem = oracle_problem(repo, receipt, mixed)
    assert problem is not None and "['spec/models/user_spec.cr', 'tests/test_two.py']" in problem, problem
    assert "['spec/models/user_spec.cr'] never appear" in problem and "--verification-cmd" in problem, problem


def test_guard_refusal_for_a_locked_ruby_spec_names_the_verification_cmd_way_out(tmp_path: Path, run_lcb) -> None:
    """End to end under `spec/**`: no pytest receipt covers the spec, the refusal (F9: a scope cannot gain
    `--verification-cmd`) says to release the scope on a clean tree and triage again, and doing so (a pytest
    command stands in for rspec) lets guard pass."""
    repo = init_git_repo(tmp_path / "repo", files=POLYGLOT_FILES)
    triage = ["--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**",
              "--locked-tests", "spec/**"]
    res = run_lcb(*triage)
    assert res.returncode == 0, res.stdout + res.stderr
    (repo / "src" / "app.py").write_text("def f():\n    return 1  # edited\n", encoding="utf-8")
    cmd = [*PYTEST, "tests"]
    message = _refusal(_verify_then_guard(repo, run_lcb, cmd))
    assert "['spec/models/user_spec.rb']" in message and "spec/fixtures/users.yml" not in message, message
    assert "release the scope" in message and "--verification-cmd" in message, message
    assert "commit or stash" in message and "including untracked files (`git stash -u`)" in message, message
    git_run(repo, "stash", "-q")
    res = run_lcb(*["--repo", str(repo), "scope", "release"])
    assert res.returncode == 0, res.stdout + res.stderr
    res = run_lcb(*triage, "--verification-cmd", shlex.join(cmd))
    assert res.returncode == 0, res.stdout + res.stderr
    git_run(repo, "stash", "pop", "-q")
    out = _verify_then_guard(repo, run_lcb, cmd)
    assert out["_rc"] == 0 and out.get("verify_fresh") is True, out


# --- a locked non-Python file is required by its NAME or because a glob-free lock names it; never by its directory


def _pre_hotfix_is_test(rel: str) -> bool:
    """The whole non-`.py` branch of `locked_files` before the P11.U1 hotfix (b5153c6)."""
    return is_test_path(PurePosixPath(rel).name)


# (path, named by a glob-free lock, required): every case the P11.U1 hotfix reviews raised.
NAME_RULE_CASES = [
    ("spec/models/user_spec.rb", False, True),
    ("spec/models/user_spec.cr", False, True),
    ("test/Counter.t.sol", False, True),
    ("t/basic.t", True, True),
    ("tests/Foo.Tests.ps1", False, True),
    ("src/helpers/format.spec.ts", False, True),  # a helpers directory no longer exempts it
    ("internal/data/store_test.go", False, True),  # nor a data directory
    ("packages/shared/src/button.test.tsx", False, True),  # nor a shared directory
    ("src/test/java/FooTest.java", False, True),
    ("db/users_test.sql", False, True),  # nor a data suffix
    ("tests/data/fixture.test.json", False, True),  # required before the hotfix: the set only grows
    ("tests/FooTests.cs", False, True),
    ("test/FooSpec.scala", False, True),
    ("features/login.feature", False, True),
    ("test/test_foo.ml", False, True),
    ("test/setupTests.js", False, True),  # `*Tests.*`: the name reads as a test
    ("integration/login_check.js", True, True),  # named: required in any language
    ("tests/Makefile", False, False),
    ("tests/README", False, False),
    ("tests/run.sh", False, False),
    ("tests/common/mod.rs", False, False),
    ("tests/TestCase.php", False, False),  # `Test` not right before the dot
    ("tests/TestUtils.java", False, False),
    ("src/test/java/com/acme/TestUtils.java", False, False),
    ("src/Contest.java", False, False),  # case-sensitive: `*Test.*` needs an uppercase T
    ("tests/fixtures/sample.js", False, False),
    ("tests/data/input.c", False, False),
    ("spec/spec_helper.rb", False, False),
    ("spec/support/helpers.rb", False, False),
    ("spec/factories/users.rb", False, False),
    ("tests/data/fixture.json", False, False),
    ("tests/data/expected.json", True, False),  # named data stays unrequired
    ("tests/.gitkeep", False, False),
    ("src/test/resources/app.properties", False, False),
]


@pytest.mark.parametrize(("rel", "named", "required"), NAME_RULE_CASES)
def test_locked_non_python_test_is_required_by_name_or_explicit_lock(rel: str, named: bool, required: bool) -> None:
    got = is_locked_non_python_test(rel, {rel} if named else set())
    assert got is required, rel
    assert got or not _pre_hotfix_is_test(rel), f"{rel} was required before the hotfix and must stay required"


def test_locked_files_by_name_is_a_superset_of_the_pre_hotfix_set(tmp_path: Path) -> None:
    """End to end under `**`: exactly the files the table requires, and every file b5153c6 required."""
    repo = init_git_repo(tmp_path / "repo", files={rel: "x\n" for rel, _, _ in NAME_RULE_CASES})
    named = [rel for rel, is_named, _ in NAME_RULE_CASES if is_named]
    got = set(locked_files(repo, _scope(base_ref=git_head(repo), locked_test_paths=["**", *named])))
    assert got == {rel for rel, _, required in NAME_RULE_CASES if required}
    assert {rel for rel, _, _ in NAME_RULE_CASES if _pre_hotfix_is_test(rel)} <= got
    glob_only = set(locked_files(repo, _scope(base_ref=git_head(repo), locked_test_paths=["**"])))
    assert got - glob_only == {"integration/login_check.js"}, "only an explicit lock adds a file the name does not"


# --- a list receipt matches by tokens (`shlex.split`), never by its space-joined text ---------------------------


@pytest.mark.parametrize(
    ("receipt_cmd", "scope_cmd"),
    [
        (["pytest", "-k", "a b"], "pytest -k a b"),  # 3 tokens vs 4: another -k expression
        (["pytest", "-q tests"], "pytest -q tests"),
        (["pytest -q", "tests"], "pytest -q tests"),
        (["pytest", "-q", "tests", ""], "pytest -q tests"),  # a trailing empty argument
        (["pytest", "'-q'", "tests"], "pytest '-q' tests"),  # literal quotes the shell would have removed
    ],
)
def test_commands_match_refuses_other_argument_boundaries(receipt_cmd: list[str], scope_cmd: str) -> None:
    assert " ".join(receipt_cmd).strip() == scope_cmd.strip(), "the joined text alone matches"
    assert not commands_match(receipt_cmd, scope_cmd)


@pytest.mark.parametrize(
    ("receipt_cmd", "scope_cmd"),
    [
        (["pytest", "-k", "a b"], 'pytest -k "a b"'),
        (["pytest", "-k", "a b"], "pytest -k 'a b'"),
        (["pytest", "-q", "tests"], "  pytest   -q  tests "),
        (["bash", "-c", "pytest -k a b"], "pytest -k a b"),  # the explicit shell wrapper still unwraps
    ],
)
def test_commands_match_accepts_the_same_tokens(receipt_cmd: list[str], scope_cmd: str) -> None:
    assert commands_match(receipt_cmd, scope_cmd)


def test_guard_refuses_a_receipt_whose_arguments_only_join_to_verification_cmd(tmp_path: Path, run_lcb) -> None:
    """End to end: `-c "import sys; sys.exit(0)"` (3 tokens) is not `-c import sys; sys.exit(0)` (5 tokens)."""
    argv = [sys.executable, "-c", "import sys; sys.exit(0)"]
    for scope_cmd, rc in ((" ".join(argv), 3), (shlex.join(argv), 0)):
        repo = init_git_repo(tmp_path / f"repo{rc}", files=E2E_FILES)
        res = run_lcb(
            "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**",
            "--verification-cmd", scope_cmd,
        )
        assert res.returncode == 0, res.stdout + res.stderr
        (repo / "src" / "app.py").write_text("def f():\n    return 1  # edited\n", encoding="utf-8")
        verify = run_lcb("--repo", str(repo), "verify", "--", *argv)
        receipt = json.loads(verify.stdout)
        assert verify.returncode == 0 and receipt["passed"] is True and receipt["cmd"] == argv, verify.stdout
        guard = run_lcb("--repo", str(repo), "guard")
        out = json.loads(guard.stdout)
        codes = {v.get("code") for v in out.get("violations", [])}
        assert guard.returncode == rc, (scope_cmd, out)
        assert ("stale_or_missing_verify_receipt" in codes) is (rc == 3), (scope_cmd, out)


# --- resolve_audit_base (TD24): the immutable baseline every guard mode shares -------------------------


def _commit(repo: Path, message: str, files: dict[str, str]) -> str:
    from conftest import git_run

    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", message)
    return git_run(repo, "rev-parse", "HEAD").stdout.strip()


def _repo_with_history(tmp_path: Path) -> tuple[Path, str, str]:
    """A repo whose scope-stored `base_ref` is the literal `HEAD` written before the first commit, plus a
    later commit: the legacy scope's baseline must pin to the unique root, not follow HEAD."""
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    gd = repo / ".git" / "lcb"
    gd.mkdir(parents=True)
    (gd / "scope.json").write_text(json.dumps(_scope()), encoding="utf-8")
    root = _commit(repo, "initial", {"src/app.py": "x = 1\n", "tests/test_a.py": "def test_a():\n    assert 1\n"})
    later = _commit(repo, "later", {"src/other.py": "y = 2\n"})
    return repo, root, later


def test_audit_base_pins_a_scope_stored_head_to_the_unique_root(tmp_path: Path) -> None:
    repo, root, later = _repo_with_history(tmp_path)
    diff_spec, audit = resolve_audit_base(repo, "HEAD")
    assert audit == root and audit != later, (audit, root, later)
    assert diff_spec == f"{root}..HEAD"


def test_audit_base_an_explicit_head_override_resolves_the_current_head(tmp_path: Path) -> None:
    repo, _root, later = _repo_with_history(tmp_path)
    diff_spec, audit = resolve_audit_base(repo, "HEAD", explicit=True)
    assert audit == later
    assert diff_spec == f"{later}..HEAD"


def test_audit_base_of_an_unborn_repository_has_no_baseline(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    assert resolve_audit_base(repo, "HEAD") == ("", None)
    assert resolve_audit_base(repo, "HEAD", explicit=True) == ("", None)
    assert resolve_audit_base(repo, None) == ("", None)


def test_audit_base_refuses_a_scope_head_with_several_roots(tmp_path: Path) -> None:
    # Two roots joined by a merge (like a repo that pulled unrelated history): HEAD reaches both.
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    first = _commit(repo, "first", {"a.txt": "a\n"})
    git_run(repo, "checkout", "-q", "--orphan", "other")
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    git_run(repo, "rm", "-q", "--cached", "a.txt")
    (repo / "a.txt").unlink()
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", "second root")
    git_run(repo, "merge", "-q", "--no-edit", "--allow-unrelated-histories", first)
    assert len(git_run(repo, "rev-list", "--max-parents=0", "HEAD").stdout.split()) == 2
    with pytest.raises(LcbError) as caught:
        resolve_audit_base(repo, "HEAD")
    assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_base_ref")
    # An explicit `--base-ref HEAD` still names a commit: it never reads as the unborn legacy form.
    assert resolve_audit_base(repo, "HEAD", explicit=True)[1] is not None
    assert first


def test_audit_base_resolves_a_plain_ref_and_refuses_an_unresolvable_one(tmp_path: Path) -> None:
    repo, root, _later = _repo_with_history(tmp_path)
    diff_spec, audit = resolve_audit_base(repo, root)
    assert (diff_spec, audit) == (f"{root}..HEAD", root)
    with pytest.raises(LcbError) as caught:
        resolve_audit_base(repo, "does-not-exist")
    assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_base_ref")


def test_audit_base_keeps_the_antecedent_of_a_two_dot_range(tmp_path: Path) -> None:
    repo, root, later = _repo_with_history(tmp_path)
    diff_spec, audit = resolve_audit_base(repo, f"{root}..{later}")
    assert diff_spec == f"{root}..{later}" and audit == root


def test_audit_base_of_a_three_dot_range_is_the_unique_merge_base(tmp_path: Path) -> None:
    repo, root, _later = _repo_with_history(tmp_path)
    git_run(repo, "checkout", "-q", "-b", "side", root)
    side = _commit(repo, "side", {"src/side.py": "s = 1\n"})
    git_run(repo, "checkout", "-q", "main")
    diff_spec, audit = resolve_audit_base(repo, f"{side}...main")
    assert audit == root and diff_spec == f"{side}...main"


def test_audit_base_refuses_a_three_dot_range_with_several_merge_bases(tmp_path: Path) -> None:
    # A criss-cross: each merge commit is a common ancestor of the other, so `merge-base --all` names two.
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    base = _commit(repo, "base", {"f.txt": "b\n"})
    git_run(repo, "checkout", "-q", "-b", "l1")
    left = _commit(repo, "l1", {"l1.txt": "1\n"})
    git_run(repo, "checkout", "-q", "main")
    git_run(repo, "checkout", "-q", "-b", "l2")
    right = _commit(repo, "l2", {"l2.txt": "2\n"})
    git_run(repo, "merge", "-q", "--no-edit", left)
    m1 = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(repo, "checkout", "-q", right)
    git_run(repo, "merge", "-q", "--no-edit", base)
    git_run(repo, "merge", "-q", "--no-edit", left)
    m2 = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(repo, "checkout", "-q", m1)
    git_run(repo, "merge", "-q", "--no-edit", right)
    m1 = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    bases = git_run(repo, "merge-base", "--all", m1, m2).stdout.split()
    assert len(bases) == 2, bases  # the fixture really is ambiguous
    with pytest.raises(LcbError) as caught:
        resolve_audit_base(repo, f"{m1}...{m2}")
    assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_base_ref")
    assert caught.value.details["merge_bases"] == bases


def test_audit_base_refuses_unrelated_and_malformed_ranges(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo")
    orphan = init_git_repo(tmp_path / "orphan")
    other = git_run(orphan, "commit", "--allow-empty", "-m", "orphan").stdout.strip() or \
        git_run(orphan, "rev-parse", "HEAD").stdout.strip()
    with pytest.raises(LcbError) as caught:  # no shared history: no merge base, and B does not resolve here
        resolve_audit_base(repo, f"HEAD...{other}")
    assert caught.value.code == "invalid_base_ref"
    for bad in ("..HEAD", "HEAD..", "...", "HEAD..."):
        with pytest.raises(LcbError) as caught:
            resolve_audit_base(repo, bad)
        assert caught.value.code == "invalid_base_ref"


# --- P13.U9: `literal_paths` and the one scope matcher -------------------------------------------


def test_validate_scope_refuses_a_malformed_literal_paths() -> None:
    for bad in ("app/[id].ts", 7, {"a": 1}, [1, 2], ["a", None]):
        with pytest.raises(LcbError) as caught:
            validate_scope(_scope(allowed_paths=["app/[id].ts"], literal_paths=bad))
        assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_scope"), bad
        assert caught.value.details == {"field": "literal_paths"}, bad


def test_validate_scope_accepts_a_list_of_strings_and_an_absent_literal_paths() -> None:
    assert validate_scope(_scope(allowed_paths=["app/[id].ts"], literal_paths=["app/[id].ts"]))["lane"] == "direct"
    assert "literal_paths" not in validate_scope(_scope())


def test_allowed_by_scope_admits_a_literal_entry_only_for_itself_and_what_lies_below() -> None:
    scope = _scope(allowed_paths=["app/users/[id]/page.tsx", "src/**"], literal_paths=["app/users/[id]/page.tsx"])
    assert allowed_by_scope("app/users/[id]/page.tsx", scope) is True  # the target itself
    assert allowed_by_scope("app/users/[id]/page.tsx/nested.ts", scope) is True  # below it
    for sibling in ("app/users/i/page.tsx", "app/users/d/page.tsx", "app/users/[ix]/page.tsx"):
        assert allowed_by_scope(sibling, scope) is False, sibling  # the class the glob used to admit
    assert allowed_by_scope("src/a.py", scope) is True  # an ordinary entry keeps _matches_glob


def test_allowed_by_scope_keeps_p11_u2_reading_without_literal_paths() -> None:
    scope = _scope(allowed_paths=["app/users/[id]/page.tsx"])  # a scope written before P13.U9
    assert allowed_by_scope("app/users/i/page.tsx", scope) is True
    assert allowed_by_scope("app/users/[id]/page.tsx", scope) is True


def test_allowed_by_scope_ignores_a_literal_entry_missing_from_allowed_paths() -> None:
    scope = _scope(allowed_paths=["src/**"], literal_paths=["app/users/[id]/page.tsx"])
    assert allowed_by_scope("app/users/i/page.tsx", scope) is False
    assert allowed_by_scope("app/users/[id]/page.tsx", scope) is False

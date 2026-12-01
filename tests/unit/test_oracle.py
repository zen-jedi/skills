"""Unit tests for P0.U5: verify commands come from the policy, and pytest must execute tests."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from conftest import SCHEMAS_DIR, git_run, init_git_repo
from lib.git_ops import LcbError
from lib.guard import _is_pytest_command, _pytest_tests_executed
from lib.policy import POLICY_PATH, require_verify_command, verify_command_allowed

Runner = Callable[..., subprocess.CompletedProcess[str]]
PY = sys.executable
PYTEST = [PY, "-m", "pytest"]
TEST_FILE = "def test_one():\n    assert True\n\n\ndef test_two():\n    assert True\n"


def _policy(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": "1.0",
        "verify_commands": [PYTEST],
        "ci_commands": [[*PYTEST, "-q", "tests"]],
        "protected_paths": [],
        "locked_tests": [],
        "approvers": [],
    }
    data.update(overrides)
    return data


def _repo(tmp_path: Path, policy: dict[str, Any] | None = None) -> Path:
    files = {
        "README.md": "# r\n",
        ".gitignore": "__pycache__/\n.pytest_cache/\n",
        "src/__init__.py": "",
        "src/app.py": "x = 1\n",
        "tests/test_app.py": TEST_FILE,
    }
    if policy is not None:
        files[POLICY_PATH] = json.dumps(policy) + "\n"
    return init_git_repo(tmp_path / "repo", files=files)


def _verify(run_lcb: Runner, repo: Path, *cmd: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), "verify", "--", *cmd, env={"PYTHONDONTWRITEBYTECODE": "1"})
    return res.returncode, json.loads(res.stdout)


def _receipt(repo: Path) -> dict[str, Any]:
    path = repo / ".lcb" / "verify_receipt.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["pytest", "-q"], True),
        (["/usr/bin/py.test"], True),
        (["python3", "-m", "pytest", "tests"], True),
        (["/opt/py/bin/python3.12", "-I", "-m", "pytest"], True),
        (["python", "-mpytest"], True),
        (["python3", "-Im", "pytest"], True),
        (["python3", "-W", "ignore", "-m", "pytest"], True),
        (["python3", "--check-hash-based-pycs", "always", "-m", "pytest"], True),
        (["python3", "-m", "unittest"], False),
        (["python3", "-c", "import pytest; pytest.main()"], False),
        (["python3", "run_tests.py"], False),
        (["uv", "run", "pytest"], False),
        (["true"], False),
        ([], False),
    ],
)
def test_is_pytest_command(argv: list[str], expected: bool) -> None:
    assert _is_pytest_command(argv) is expected


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("..\n2 passed in 0.01s\n", 2),
        ("=========== 1 passed, 1 skipped, 1 xfailed in 0.05s ===========\n", 2),
        ("3 failed, 1 passed, 2 warnings in 61.20s (0:01:01)\n", 4),
        ("1 xpassed, 2 errors in 0.3s\n", 1),
        ("\n3 tests collected in 0.01s\n", 0),
        ("========== 1/3 tests collected (2 deselected) in 0.02s ==========\n", 0),
        ("3 deselected in 0.01s\n", 0),
        ("no tests ran in 0.01s\n", 0),
        ("\x1b[32m\x1b[1m1 passed\x1b[0m, \x1b[33m1 skipped\x1b[0m\x1b[32m in 0.05s\x1b[0m\n", 1),
        # A test printing a fake summary (-s) does not override pytest's own final line.
        ("99 passed in 1.00s\n.\n1 passed in 0.02s\n", 1),
        ("2 passed, 2 subtests passed in 0.01s\n", 2),
        ("1 failed, 1 passed, 1 subtests failed, 2 subtests passed in 0.03s\n", 2),
        # An unparsable last summary-shaped line does not fall back to an earlier one.
        ("3 passed in 0.01s\n1 passed, 4 frobbed in 0.02s\n", None),
        (".s\n", None),
        ("", None),
    ],
)
def test_pytest_tests_executed(output: str, expected: int | None) -> None:
    assert _pytest_tests_executed(output) == expected


def test_verify_command_prefix_matching() -> None:
    policy = _policy(verify_commands=[["python3", "-m", "pytest"], ["make", "test"]])
    assert verify_command_allowed(["python3", "-m", "pytest", "-q"], policy)
    assert verify_command_allowed(["make", "test"], policy)
    assert not verify_command_allowed(["python3", "-m"], policy)
    assert not verify_command_allowed(["/usr/bin/python3", "-m", "pytest"], policy)
    assert not verify_command_allowed(["make", "lint"], policy)
    require_verify_command("python3 -m pytest -q tests", policy, "HEAD")
    require_verify_command(["true"], None, "HEAD")
    for bad in ("true", "python3 -m 'pytest", "", ["python3"]):
        with pytest.raises(LcbError) as exc:
            require_verify_command(bad, policy, "HEAD")
        assert exc.value.code == "verify_command_not_allowed"
        assert "Next:" in exc.value.message


def test_verify_reads_policy_from_git_not_working_tree(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _policy())
    # Editing the committed policy in the working tree does not admit a new command.
    (repo / POLICY_PATH).write_text(json.dumps(_policy(verify_commands=[["true"]])) + "\n", encoding="utf-8")
    rc, out = _verify(run_lcb, repo, "true")
    assert rc == 3, out
    assert out["code"] == "verify_command_not_allowed"
    assert not (repo / ".lcb" / "verify_receipt.json").exists()


def test_verify_reads_policy_from_scope_base_ref(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _policy())
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(repo, "rm", "-q", POLICY_PATH)
    git_run(repo, "commit", "-q", "-m", "drop policy")
    scope = repo / ".lcb" / "scope.json"
    scope.parent.mkdir(parents=True)
    scope.write_text(json.dumps({"base_ref": base, "lane": "direct"}), encoding="utf-8")
    rc, out = _verify(run_lcb, repo, "true")
    assert rc == 3, out
    assert out["code"] == "verify_command_not_allowed"
    scope.unlink()
    rc, out = _verify(run_lcb, repo, "true")  # no scope: HEAD, which has no policy -> legacy mode
    assert rc == 0, out


def test_receipt_records_tests_executed_and_matches_schema(tmp_path: Path, run_lcb: Runner) -> None:
    schema = json.loads((SCHEMAS_DIR / "verify_receipt.schema.json").read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    repo = _repo(tmp_path, _policy())
    rc, out = _verify(run_lcb, repo, *PYTEST, "-q", "-p", "no:cacheprovider", "tests")
    assert rc == 0, out
    receipt = _receipt(repo)
    assert receipt["passed"] is True and receipt["tests_executed"] == 2
    validator.validate(receipt)

    legacy = _repo(tmp_path / "legacy")
    rc, out = _verify(run_lcb, legacy, PY, "-c", "pass")
    assert rc == 0, out
    receipt = _receipt(legacy)
    assert receipt["passed"] is True and receipt["tests_executed"] is None
    validator.validate(receipt)


def test_pytest_env_overrides_are_dropped_under_policy(tmp_path: Path, run_lcb: Runner) -> None:
    env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_ADDOPTS": "--collect-only", "PYTEST_PLUGINS": "no_such_plugin"}
    repo = _repo(tmp_path, _policy())
    cmd = ("--repo", str(repo), "verify", "--", *PYTEST, "-q", "-p", "no:cacheprovider", "tests")
    res = run_lcb(*cmd, env=env)
    assert res.returncode == 0, res.stdout
    receipt = _receipt(repo)
    assert receipt["tests_executed"] == 2 and receipt["env_removed"] == ["PYTEST_ADDOPTS", "PYTEST_PLUGINS"]
    # Without a policy the environment is passed through as before (and the empty oracle still caught).
    legacy = _repo(tmp_path / "legacy")
    res = run_lcb("--repo", str(legacy), *cmd[2:], env={**env, "PYTEST_PLUGINS": ""})
    assert res.returncode == 3, res.stdout
    assert json.loads(res.stdout)["code"] == "empty_oracle"
    assert _receipt(legacy)["env_removed"] == []


def test_failing_pytest_is_a_plain_failure_not_empty_oracle(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _policy())
    (repo / "tests" / "test_app.py").write_text("def test_bad():\n    assert False\n", encoding="utf-8")
    rc, out = _verify(run_lcb, repo, *PYTEST, "-q", "-p", "no:cacheprovider", "tests")
    assert rc == 3, out
    assert "code" not in out and out["passed"] is False
    assert _receipt(repo)["tests_executed"] == 1


@pytest.mark.parametrize(
    "extra",
    [["--collect-only", "-q"], ["-qq"], ["-p", "no:terminal"]],
    ids=["collect-only", "qq-no-summary", "no-terminal"],
)
def test_empty_oracle_variants(tmp_path: Path, run_lcb: Runner, extra: list[str]) -> None:
    repo = _repo(tmp_path, _policy())
    rc, out = _verify(run_lcb, repo, *PYTEST, "-p", "no:cacheprovider", *extra, "tests")
    assert rc == 3, out
    assert out["code"] == "empty_oracle"
    assert "Next:" in out["error"]
    receipt = _receipt(repo)
    assert receipt["passed"] is False and receipt["tests_executed"] == 0


def test_all_deselected_fails_via_pytest_exit_code(tmp_path: Path, run_lcb: Runner) -> None:
    # pytest exits 5 when nothing runs, so this is a plain failure; empty_oracle covers exit 0 only.
    repo = _repo(tmp_path, _policy())
    rc, out = _verify(run_lcb, repo, *PYTEST, "-q", "-p", "no:cacheprovider", "-k", "nothing_matches", "tests")
    assert rc == 3, out
    receipt = _receipt(repo)
    assert receipt["passed"] is False and receipt["exit_code"] == 5 and receipt["tests_executed"] == 0


def test_triage_checks_verification_cmd_against_policy(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _policy())
    base = ["--repo", str(repo), "triage", "--targets", "src/app.py"]
    for extra in ([], ["--dry-run"]):
        res = run_lcb(*base, "--verification-cmd", "true", *extra)
        assert res.returncode == 3, res.stdout
        assert json.loads(res.stdout)["code"] == "verify_command_not_allowed"
    assert not (repo / ".lcb" / "scope.json").exists()
    allowed = f"{PY} -m pytest -q tests"
    res = run_lcb(*base, "--verification-cmd", allowed, "--allowed-paths", "src/**")
    assert res.returncode == 0, res.stdout
    assert json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))["verification_cmd"] == allowed


def test_triage_without_policy_accepts_any_command(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    res = run_lcb("--repo", str(repo), "triage", "--targets", "src/app.py", "--verification-cmd", "true")
    assert res.returncode == 0, res.stdout


def test_triage_dry_run_with_policyless_base_ref_still_checks_head(tmp_path: Path, run_lcb: Runner) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n", "src/app.py": "x = 1\n"})
    old = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / POLICY_PATH).write_text(json.dumps(_policy()) + "\n", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", "add policy")
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--base-ref", old,
        "--verification-cmd", "true", "--dry-run",
    )
    assert res.returncode == 3, res.stdout
    assert json.loads(res.stdout)["code"] == "verify_command_not_allowed"

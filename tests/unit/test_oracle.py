"""Unit tests for P0.U5/P0.U10: verify commands come from the policy, and pytest must execute tests.

The executed-test count comes from a JUnit report lcb owns (U10); report parsing is in test_junit.py.
"""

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
from lib.junit import is_pytest_command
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
        (["uv", "run", "pytest"], True),
        (["tox", "-e", "py"], False),
        (["true"], False),
        ([], False),
    ],
)
def test_is_pytest_command(argv: list[str], expected: bool) -> None:
    assert is_pytest_command(argv) is expected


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
    assert receipt["passed"] is True and receipt["tests_executed"] is None and receipt["test_report_error"] is None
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


def test_collect_only_is_empty_oracle(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _policy())
    rc, out = _verify(run_lcb, repo, *PYTEST, "-p", "no:cacheprovider", "--collect-only", "-q", "tests")
    assert rc == 3, out
    assert out["code"] == "empty_oracle"
    assert "Next:" in out["error"]
    receipt = _receipt(repo)
    assert receipt["passed"] is False and receipt["tests_executed"] == 0 and receipt["test_report_error"] is None


@pytest.mark.parametrize("extra", [["-qq"], ["-p", "no:terminal"]], ids=["qq-no-summary", "no-terminal"])
def test_quiet_stdout_does_not_matter(tmp_path: Path, run_lcb: Runner, extra: list[str]) -> None:
    # U10 changed this from empty_oracle: the count comes from the JUnit report, not the summary line.
    repo = _repo(tmp_path, _policy())
    rc, out = _verify(run_lcb, repo, *PYTEST, "-p", "no:cacheprovider", *extra, "tests")
    assert rc == 0, out
    assert _receipt(repo)["tests_executed"] == 2


# A test module that rewrites lcb's report at process exit (after pytest wrote it).
_TAMPER = (
    "import atexit, os, sys\n\n\n"
    "def _tamper():\n"
    "    for arg in sys.argv:\n"
    "        if arg.startswith('--junitxml='):\n"
    "            path = arg.split('=', 1)[1]\n"
    "            {action}\n\n\n"
    "atexit.register(_tamper)\n\n\n"
    "def test_one():\n"
    "    assert True\n"
)


@pytest.mark.parametrize(
    "action",
    ["os.remove(path)", "open(path, 'w').write('<testsuites><testsuite tests=')"],
    ids=["deleted", "malformed"],
)
def test_missing_or_bad_report_fails_closed(tmp_path: Path, run_lcb: Runner, action: str) -> None:
    repo = _repo(tmp_path, _policy())
    (repo / "tests" / "test_app.py").write_text(_TAMPER.format(action=action), encoding="utf-8")
    rc, out = _verify(run_lcb, repo, *PYTEST, "-q", "-p", "no:cacheprovider", "tests")
    assert rc == 3, out
    assert out["code"] == "empty_oracle" and "JUnit report" in out["error"]
    receipt = _receipt(repo)
    assert receipt["passed"] is False and receipt["exit_code"] == 0
    assert receipt["tests_executed"] is None and receipt["test_report_error"]


def test_report_lives_outside_repo_and_overrides_user_junitxml(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _policy())
    fake = repo / "fake.xml"
    fake.write_text('<testsuite tests="99" skipped="0"/>', encoding="utf-8")
    rc, out = _verify(run_lcb, repo, *PYTEST, "-q", "-p", "no:cacheprovider", f"--junitxml={fake}", "tests")
    assert rc == 0, out
    receipt = _receipt(repo)
    assert receipt["tests_executed"] == 2
    assert receipt["cmd"][-1] == "tests"  # the receipt records the command as given, without lcb's flag
    assert fake.read_text(encoding="utf-8") == '<testsuite tests="99" skipped="0"/>'
    assert not receipt["tree_mutated"]


def test_tmpdir_inside_repo_is_refused(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _policy())
    inside = repo / "tmp"
    inside.mkdir()
    res = run_lcb("--repo", str(repo), "verify", "--", *PYTEST, "-q", "tests", env={"TMPDIR": str(inside)})
    assert res.returncode == 2, res.stdout
    out = json.loads(res.stdout)
    assert out["code"] == "invalid_tmpdir" and "Next:" in out["error"]
    assert list(inside.iterdir()) == []
    assert not (repo / ".lcb" / "verify_receipt.json").exists()
    # P1.U4: every runner, pytest or not, needs a bytecode cache outside the tree, so TMPDIR stops it too.
    legacy = _repo(tmp_path / "legacy")
    (legacy / "tmp").mkdir()
    res = run_lcb("--repo", str(legacy), "verify", "--", PY, "-c", "pass", env={"TMPDIR": str(legacy / "tmp")})
    assert res.returncode == 2, res.stdout
    out = json.loads(res.stdout)
    assert out["code"] == "invalid_tmpdir" and "Next:" in out["error"]
    assert list((legacy / "tmp").iterdir()) == []
    assert not (legacy / ".lcb" / "verify_receipt.json").exists()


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

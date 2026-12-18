"""P0.U11: Git's legacy option prefix can select the configuration editor."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import LCB_ENTRYPOINT, git_run, init_git_repo
from lib import guard
from lib.shell_guard import _check_run_command

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-m", "pytest"]],
    "ci_commands": [[sys.executable, "-m", "pytest"]],
    "protected_paths": ["db/**"],
    "locked_tests": [],
    "approvers": [],
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return init_git_repo(tmp_path_factory.mktemp("config") / "repo", files={
        "src/app.py": "x = 1\n", ".lcb-policy.json": json.dumps(POLICY),
    })


def _check(repo: Path, args: str, scoped: bool = True) -> str | None:
    scope = {
        "lane": "direct", "allowed_paths": ["src/**"], "locked_test_paths": [],
        "max_nontest_files": 10, "tampered": None,
    } if scoped else None
    return _check_run_command(repo, repo, scope, "git config " + args, set(), POLICY,
                              check_write=guard._check_proposed_write)


@pytest.mark.parametrize("args", [
    "--ed user.name", "--edi user.name", "-e name", "-e -- name", "--ed -- key",
    "--ed get user.name", "-e -f cfg get", "--ed --local name", "--global -e name",
    "-ef cfg", "-ze name", "-ez name", "-zf cfg -e name", "--fil cfg --ed name",
])
def test_editor_selection_survives_trailing_operands(repo: Path, args: str) -> None:
    reason = _check(repo, args)
    assert reason and "editor" in reason and "Next:" in reason, (args, reason)


@pytest.mark.parametrize("args", [
    "-zf cfg include.path local", "-zf cfg core.hooksPath local",
    "-zt path include.path local", "-zzf cfg includeif.gitdir:foo/.path local",
    "--fil cfg -zt path include.path local",
])
def test_clustered_file_and_type_options_do_not_hide_the_key(repo: Path, args: str) -> None:
    reason = _check(repo, args)
    assert reason and "Next:" in reason, (args, reason)


@pytest.mark.parametrize("args", [
    "user.name -e", "user.name --ed", "set user.name --edi", "-- user.name -e",
    "--file -e user.name x", "--fil --ed user.name x", "-f -e user.name x",
    "-fe user.name x", "-feditor user.name x", "-zf -e user.name x",
    "--file=--ed user.name x", "-zf cfg --get include.path", "-z --get core.hooksPath",
    "--ed= user.name", "--e name", "-- --edi key", "get --default -e user.name",
])
def test_operands_and_option_values_do_not_open_an_editor(repo: Path, args: str) -> None:
    assert _check(repo, args) is None, args


@pytest.mark.parametrize("args", [
    "--add core.hooksPath local",
    "--fil cfg -zf include.path user.name x",
    "--fil cfg -zt core.hooksPath user.name x",
])
def test_earlier_key_and_filename_refusals_are_preserved(repo: Path, args: str) -> None:
    reason = _check(repo, args)
    assert reason and "Next:" in reason, (args, reason)


def test_policy_without_a_scope_keeps_its_own_boundary(repo: Path) -> None:
    for args in ("--ed user.name", "-ef cfg", "-zf cfg include.path local"):
        assert _check(repo, args, scoped=False) is None, args


def test_public_hook_refuses_editor_but_allows_literal_value(tmp_path: Path) -> None:
    work = init_git_repo(tmp_path / "repo", files={"src/app.py": "x = 1\n", ".lcb-policy.json": json.dumps(POLICY)})
    scope = {
        "schema_version": "1.0", "allowed_paths": ["src/**"], "locked_test_paths": [],
        "locked_tests_base_ref": None, "max_nontest_files": 10, "lane": "direct",
        "base_ref": git_run(work, "rev-parse", "HEAD").stdout.strip(),
        "verification_cmd": f"{sys.executable} -m pytest -q", "created_at": "2026-12-18T00:00:00Z",
        "stop_criteria_triggered": [], "wave_id": None, "targets": ["src/app.py"],
    }
    (work / ".lcb").mkdir()
    (work / ".lcb/scope.json").write_text(json.dumps(scope), encoding="utf-8")
    for args, decision in [(["--ed", "user.name"], "deny"), (["user.name", "--ed"], "allow")]:
        payload = {"cwd": str(work), "tool_name": "Bash", "tool_input": {"command": shlex.join(["git", "config", *args])}}
        proc = subprocess.run(
            [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(work), "guard", "--mode", "hook-zcode-pretool"],
            cwd=work, input=json.dumps(payload), text=True, capture_output=True, timeout=30, check=True,
            env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
        )
        output = json.loads(proc.stdout)["hookSpecificOutput"]
        assert output["permissionDecision"] == decision, output
        if decision == "deny":
            assert "editor" in output["permissionDecisionReason"], output

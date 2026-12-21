"""Owner-approved P13.U4 additions. Only classify argv, never run an installer."""

from __future__ import annotations

from pathlib import Path

import pytest

from lib.ci_install import ci_install_violations, installer_problem

FLAGS = ["--no-deps", "--no-index", "--no-build-isolation"]


@pytest.mark.parametrize(
    "command",
    [
        "pip lock .",
        "pip3.11 --no-input lock -r deps.txt",
        "python -I -m pip lock .",
        "python -Impip.__pip-runner__ install .",
        "python -m pip.__pip-runner__ wheel .",
        "python3 -I -m runpy pip install .",
        "python3 -mrunpy pip download local",
        "python3 -m uv pip install .",
        "python3 -Bmuv --offline sync",
        "python -I -m uv add foo",
        "python -m uv --project demo pip sync deps",
        "python -m uv run --no-sync pip install .",
        "uv run -m uv pip install .",
        "uv run -m runpy pip install .",
        "uv run python -m uv sync",
        "python -m uv run -- python -m pip lock .",
    ],
)
def test_classifies_explicit_installers(tmp_path: Path, command: str) -> None:
    argv = command.split()
    result = installer_problem(argv, tmp_path)
    assert result and result["cmd"] == argv and result["code"] == "ci_install_not_isolated"


@pytest.mark.parametrize(
    "prefix",
    [
        ["python", "-I", "-m", "pip.__pip-runner__"],
        ["python", "-I", "-m", "runpy", "pip"],
        ["python", "-m", "uv", "run", "python", "-I", "-m", "pip"],
    ],
)
def test_aliases_do_not_inherit_the_single_exception(tmp_path: Path, prefix: list[str]) -> None:
    assert installer_problem([*prefix, "install", *FLAGS, "."], tmp_path)
    assert installer_problem(["python", "-I", "-m", "pip", "install", *FLAGS, "."], tmp_path) is None


@pytest.mark.parametrize(
    "command",
    [
        "pip list lock",
        "pip --log lock list",
        "python -m runpy pip list",
        "python -m runpy pytest install",
        "python -m pip.__pip-runner__ check",
        "python -m uv --version",
        "python -m uv run pytest install",
        "python -m uv run --with pip pytest lock",
        "python -m uv --project sync pip list",
        "uv run pytest install",
        "uv run --no-sync -m unittest",
        "uv run --script tools.py install",
        "python -m tests pip lock",
        "python -W -muv script.py sync",
        "python -m uv tool run pytest",
        "python -m uv run -- python -m pytest",
    ],
)
def test_preserves_non_installer_and_argument_boundaries(tmp_path: Path, command: str) -> None:
    assert installer_problem(command.split(), tmp_path) is None


def test_mixed_policy_reports_only_installers_in_policy_order(tmp_path):
    commands = [["pip", "lock", "."], ["uv", "run", "pytest"], ["python", "-m", "uv", "sync"]]
    assert [v["cmd"] for v in ci_install_violations({"ci_commands": commands}, tmp_path)] == commands[::2]


def test_ci_preflights_the_whole_list_before_any_program_runs(tmp_path, run_lcb):
    import json

    from conftest import git_run, init_git_repo

    fake = tmp_path / "python3"
    fake.write_text("#!/bin/sh\ntouch invoked\n")
    fake.chmod(0o755)
    rejected = [str(fake), "-m", "uv", "sync"]
    policy = {
        "schema_version": "1.0",
        "verify_commands": [["python", "-m", "pytest"]],
        "ci_commands": [[str(fake), "-m", "unittest"], rejected],
        "protected_paths": [],
        "locked_tests": [],
        "approvers": [],
    }
    repo = init_git_repo(tmp_path / "r", files={".lcb-policy.json": json.dumps(policy)})
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    result = run_lcb("--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base, "--run-verify")
    assert result.returncode == 3, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["ci_commands"] == {"skipped": "ci_install_not_isolated"}
    assert [v["cmd"] for v in report["violations"] if v["code"] == "ci_install_not_isolated"] == [rejected]
    assert "tests_executed" not in report
    assert not (repo / "invoked").exists()

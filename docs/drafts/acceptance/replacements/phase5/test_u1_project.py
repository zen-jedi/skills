"""P5.U1: the seven tests of 0be12d3:tests/scenarios/test_project_init.py (records project init and check)."""

import concurrent.futures
import json
import shutil
import subprocess
import sys

import pytest
from p5_helpers import CONTROL, LCB_ENTRYPOINT, REPO_ROOT, git_run, init_git_repo

BRIEF = REPO_ROOT / "profiles/records-cli-v1/brief.md"


def cli(root, *argv, rc, no_runner=False):
    prefix = [sys.executable, "-B", str(LCB_ENTRYPOINT)]
    if no_runner:
        # Exercise normal system-binary discovery in a process with Git but no bubblewrap.
        bins = root.parent / "git-only-bin"
        bins.mkdir(exist_ok=True)
        if not (bins / "git").exists():
            (bins / "git").symlink_to(shutil.which("git"))
        prefix = [
            sys.executable,
            "-B",
            "-c",
            "import sys; sys.path.insert(0,sys.argv.pop(1)); import lcb; from lib import git_ops; "
            "git_ops.SYSTEM_BIN_PATH=sys.argv.pop(1); sys.exit(lcb.main(sys.argv[1:]))",
            str(LCB_ENTRYPOINT.parent),
            str(bins),
        ]
    result = subprocess.run(
        [*prefix, "--repo", str(root), "project", *map(str, argv)], capture_output=True, timeout=120
    )
    assert result.returncode == rc, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def init(root, brief=BRIEF, **kwargs):
    return cli(root, "init", "--brief", brief, **kwargs)


@pytest.fixture
def sandbox():
    if (
        not shutil.which("bwrap")
        or subprocess.run(
            ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "/bin/true"], capture_output=True
        ).returncode
    ):
        pytest.skip("Behavioral acceptance needs a working Bubblewrap namespace")


def test_empty_directory_reproduces_first_red(tmp_path, sandbox):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert list(empty.iterdir()) == []
    result = init(empty, rc=3)
    assert result["initialized"] and result["status"] == "red" and result["first_failure"] == "persist_sorted"
    first = result["checks"][0]
    assert [(obs["command"], obs["exit"]) for obs in first["evidence"]] == [("import", 0), ("list", 0)]
    assert first["failure"] == {
        "reason": "behavior_mismatch",
        "exit": 0,
        "actual": [],
        "expected": [{"id": "a-baseline", "value": "Алма"}, {"id": "z-baseline", "value": "Atlas"}],
    }
    assert git_run(empty, "status", "--porcelain").stdout == ""
    assert git_run(empty, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    test = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests"], cwd=empty, capture_output=True, text=True
    )
    assert test.returncode == 1 and "Ran 1 test" in test.stderr and "FAIL: test_import_is_visible" in test.stderr
    assert (
        "AssertionError" in test.stderr
        and "successful import must persist" in test.stderr
        and "ERROR:" not in test.stderr
    )
    unborn = init_git_repo(tmp_path / "unborn", initial_commit=False)
    assert init(unborn, rc=3) == result
    assert cli(empty, "check", "--ref", result["sha"], "--seed", "baseline", rc=3) == {
        k: v for k, v in result.items() if k != "initialized"
    }


def test_missing_runner_does_not_count_as_first_red_and_retries_once(tmp_path):
    repo = tmp_path / "app"
    result = init(repo, rc=5, no_runner=True)
    assert result["status"] == "infrastructure_error" and result["reason"] == "isolation_unavailable"
    assert result["checks"] == [] and "first_failure" not in result
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        retries = list(pool.map(lambda _: init(repo, rc=5, no_runner=True), range(2)))
    assert retries == [result, result]
    assert git_run(repo, "rev-list", "--count", "HEAD").stdout.strip() == "1"


def test_conflicting_requirement_asks_once_before_creating_project(tmp_path):
    repo = tmp_path / "new"
    brief = tmp_path / "owner.json"
    brief.write_text(
        json.dumps(
            {
                "profile": "records-cli-v1",
                "mandatory": [
                    {"id": "duplicate_id", "value": "Overwrite the first value."},
                    {"id": "invalid_record", "value": "Skip invalid rows."},
                ],
            }
        )
    )
    result = init(repo, brief, rc=4)
    assert result["code"] == "conflicting_requirement" and result["error"].count("?") == 1
    assert "duplicate_id" in result["error"] and "Overwrite" in result["error"]
    assert not repo.exists()


def test_existing_files_or_unborn_index_are_preserved(tmp_path):
    repo = init_git_repo(tmp_path / "empty", initial_commit=False)
    file = repo / "records.py"
    file.write_text("owned contents")
    assert init(repo, rc=3)["code"] == "project_not_empty"
    git_run(repo, "add", "records.py")
    file.unlink()
    assert init(repo, rc=3)["code"] == "project_not_empty"
    assert git_run(repo, "show", ":records.py").stdout == "owned contents"
    assert not file.exists()


def commit(root):
    git_run(root, "-c", "user.name=Tester", "-c", "user.email=test@example.invalid", "commit", "-qam", "Control change")


def test_green_control_and_tampered_expectations(tmp_path, sandbox):
    repo = tmp_path / "project"
    base = init(repo, rc=5, no_runner=True)["sha"]
    (repo / "records.py").write_text(CONTROL)
    commit(repo)
    result = cli(repo, "check", rc=0)
    assert result["status"] == "green" and len(result["checks"]) == 6 and all(c["passed"] for c in result["checks"])
    (repo / "records.py").write_text(git_run(repo, "show", base + ":records.py").stdout)
    (repo / "tests/test_records.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n def test_it(self): pass"
    )
    commit(repo)
    assert cli(repo, "check", rc=3)["status"] == "contract_changed"
    git_run(repo, "restore", "--source", base, "--", "tests/test_records.py")
    (repo / "project/contract.json").write_text('{"criteria":{}}')
    commit(repo)
    result = cli(repo, "check", rc=3)
    assert result["status"] == "contract_changed" and result["checks"] == []


def test_interrupted_publication_resumes_without_another_commit(tmp_path):
    repo = tmp_path / "interrupted"
    driver = """
import os, signal, sys
sys.path.insert(0, sys.argv.pop(1))
import lcb
from lib import project
link = os.link
def interrupt(*args):
    link(*args)
    os.kill(os.getpid(), signal.SIGKILL)
project.os.link = interrupt
lcb.main(sys.argv[1:])
"""
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            driver,
            str(LCB_ENTRYPOINT.parent),
            "--repo",
            str(repo),
            "project",
            "init",
            "--brief",
            str(BRIEF),
        ]
    )
    assert result.returncode == -9
    prepared = git_run(repo, "rev-parse", "refs/worktree/lcb-project/base").stdout.strip()
    assert git_run(repo, "rev-parse", "--verify", "HEAD", check=False).returncode != 0
    result = init(repo, rc=5, no_runner=True)
    assert result["sha"] == prepared and git_run(repo, "status", "--porcelain").stdout == ""


def test_build_error_is_not_a_missing_behavior(tmp_path, sandbox):
    repo = tmp_path / "project"
    init(repo, rc=5, no_runner=True)
    (repo / "records.py").write_text("def broken(")
    commit(repo)
    result = cli(repo, "check", rc=3)
    assert (result["status"], result["reason"], result["checks"]) == ("invalid_artifact", "build_failed", [])
    assert "SyntaxError" in result["build"]["diagnostic"]

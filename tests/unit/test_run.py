"""Public run CLI recovery tests. All subprocesses and commits use throwaway repositories."""

import concurrent.futures
import json
import shlex
import signal
import subprocess
import sys
from datetime import datetime
from types import SimpleNamespace

import jsonschema
import pytest

import lcb
from conftest import REPO_ROOT, git_run, init_git_repo
from lib import guard
from lib import run as run_mod
from lib.git_ops import compute_tree_hash, head_sha

VERIFY = [sys.executable, "-c", "from pathlib import Path; assert Path('value').read_text() == 'one'"]


def cli(repo, *args, rc=0):
    p = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/lcb.py"), "--repo", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=30,
    )
    result = json.loads(p.stdout)
    assert p.returncode in ((rc,) if isinstance(rc, int) else rc), (p.returncode, result)
    return result


def start(tmp_path, *, mode="build", budget=2, unborn=False):
    repo = init_git_repo(tmp_path / "repo", initial_commit=not unborn)
    plan = {
        "goal": "Deliver the two verified waves",
        "mode": mode,
        "budget": budget,
        "tasks": [{"id": "second", "depends_on": ["first"], "verify": VERIFY}, {"id": "first", "verify": VERIFY}],
    }
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    result = cli(repo, "run", "start", "--plan", str(path), rc=(0, 4))
    schema = json.loads((REPO_ROOT / "schemas/run.schema.json").read_text())
    jsonschema.validate(result["run"], schema)
    return repo, result


def claim(repo):
    result = cli(repo, "run", "resume", "--worker", "alice")
    assert result["event"] == "claimed"
    return result["run"]["claim"]["token"]


def commit(repo, token, *, name="value", value="one"):
    (repo / name).write_text(value)
    git_run(repo, "add", name)
    git_run(repo, "commit", "-qm", "Wave", "-m", f"LCB-Wave: {token}")
    return git_run(repo, "rev-parse", "HEAD").stdout.strip()


def verify(repo):
    return cli(repo, "verify", "--", *VERIFY)


def test_host_verification_mismatch_names_a_command_that_passed_while_head_or_tree_moved(tmp_path):
    """CU-06/L176: the coordinator raises host_verification_failed for a receipt it just watched pass.
    When only HEAD or the working tree moved after that, the refusal must say the command passed and what
    moved, not that it 'did not pass for this commit'."""
    repo = init_git_repo(tmp_path / "repo")
    head, tree = head_sha(repo), compute_tree_hash(repo)
    passed = {
        "cmd": ["pytest", "-q"],
        "passed": True,
        "exit_code": 0,
        "tests_executed": 3,
        "head_sha": head,
        "tree_hash": tree,
        "pre_tree_hash": tree,
        "tree_mutated": False,
        "cwd": str(repo),
    }

    stale_head = run_mod._host_verification_mismatch("w1", {**passed, "head_sha": "0" * 40}, repo)
    assert (stale_head.code, stale_head.exit_code) == ("host_verification_failed", 3)
    assert "it passed" in str(stale_head) and "did not pass" not in str(stale_head), str(stale_head)
    assert "HEAD" in str(stale_head) and "0" * 40 in str(stale_head), str(stale_head)
    assert stale_head.details["host_receipt"]["passed"] is True and stale_head.details["task"] == "w1"

    stale_tree = run_mod._host_verification_mismatch("w1", {**passed, "tree_hash": "4" * 40}, repo)
    assert "it passed" in str(stale_tree) and "working tree changed" in str(stale_tree), str(stale_tree)

    # A passing receipt whose head and tree still match (another receipt check failed) keeps the wording.
    other = run_mod._host_verification_mismatch("w1", passed, repo)
    assert "did not pass" in str(other), str(other)


def test_host_verification_mismatch_keeps_the_generic_wording_for_a_failed_command(tmp_path):
    repo = init_git_repo(tmp_path / "repo")
    failed = {
        "cmd": ["pytest", "-q"],
        "passed": False,
        "exit_code": 1,
        "head_sha": head_sha(repo),
        "tree_hash": compute_tree_hash(repo),
    }
    err = run_mod._host_verification_mismatch("w1", failed, repo)
    assert "did not pass" in str(err) and "it passed" not in str(err), str(err)


def test_restart_before_commit_keeps_the_claim_and_staged_work(tmp_path):
    repo, initial = start(tmp_path)
    token = claim(repo)
    ref = initial["journal_ref"]
    checkpoint = git_run(repo, "rev-parse", ref).stdout
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os, signal, subprocess
from pathlib import Path
Path("value").write_text("one")
subprocess.run(["git", "add", "value"], check=True)
os.kill(os.getpid(), signal.SIGKILL)
""",
        ],
        cwd=repo,
    )
    assert child.returncode == -signal.SIGKILL
    recovered = cli(repo, "run", "resume", "--worker", "alice")
    assert recovered["next"] == {"action": "commit", "task": "first", "trailer": f"LCB-Wave: {token}"}
    assert recovered["run"]["remaining_budget"] == 1 and recovered["event"] == "unchanged"
    assert git_run(repo, "rev-parse", ref).stdout == checkpoint
    assert git_run(repo, "diff", "--cached", "--name-only").stdout.strip() == "value"
    assert git_run(repo, "rev-parse", "HEAD").stdout.strip() == initial["run"]["base_sha"]


def test_restart_after_worker_dies_immediately_after_commit(tmp_path):
    repo, initial = start(tmp_path)
    ref = initial["journal_ref"]
    assert initial["next"] == {"action": "claim", "task": "first"}
    token = claim(repo)
    claimed_ref = git_run(repo, "rev-parse", ref).stdout
    (repo / "value").write_text("one")
    git_run(repo, "add", "value")
    assert cli(repo, "run", "resume", "--worker", "alice")["next"]["action"] == "commit"
    assert cli(repo, "run", "resume", "--worker", "claude")["next"]["action"] == "wait"

    # No callback or graceful shutdown: git has returned, but the worker never updates LCB.
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os, signal, subprocess, sys
subprocess.run(["git", "commit", "-qm", "Wave one", "-m", "LCB-Wave: " + sys.argv[1]], check=True)
os.kill(os.getpid(), signal.SIGKILL)
""",
            token,
        ],
        cwd=repo,
    )
    assert child.returncode == -signal.SIGKILL
    original_head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    assert git_run(repo, "rev-parse", ref).stdout == claimed_ref
    assert cli(repo, "run", "resume")["next"] == {"action": "verify", "task": "first", "argv": VERIFY}
    verify(repo)
    assert cli(repo, "run", "status")["next"]["action"] == "integrate"
    assert git_run(repo, "rev-parse", ref).stdout == claimed_ref

    accepted = cli(repo, "run", "resume", "--token", token)
    assert accepted["event"] == "integrated"
    assert accepted["next"] == {"action": "claim", "task": "second"}
    assert accepted["run"]["completed"]["first"]["commit"] == original_head
    assert accepted["run"]["remaining_budget"] == 1
    assert git_run(repo, "rev-parse", accepted["integration_revision"]).stdout.strip() == original_head
    integrated_ref = git_run(repo, "rev-parse", ref).stdout
    replay = cli(repo, "run", "resume", "--worker", "alice", "--token", token)
    assert replay["event"] == "already_integrated"
    assert git_run(repo, "rev-parse", ref).stdout == integrated_ref

    second = claim(repo)
    assert second != token
    assert cli(repo, "run", "resume", "--token", token)["run"]["claim"]["token"] == second
    commit(repo, second, name="second.txt")
    verify(repo)
    final = cli(repo, "run", "resume")
    assert final["status"] == "accepted" and final["run"]["remaining_budget"] == 0
    assert final["stale_evidence"] == ["first"]
    assert final["run"]["completed"]["first"]["verification"]["cmd"] == VERIFY
    assert set(final["run"]["completed"]) == {"first", "second"}
    assert git_run(repo, "rev-list", "--count", initial["run"]["base_sha"] + "..HEAD").stdout.strip() == "2"
    jsonschema.validate(final["run"], json.loads((REPO_ROOT / "schemas/run.schema.json").read_text()))


@pytest.mark.parametrize("after_publication", [False, True])
def test_crash_on_either_side_of_checkpoint_publication(tmp_path, after_publication):
    repo, initial = start(tmp_path)
    token = claim(repo)
    sha = commit(repo, token)
    verify(repo)
    driver = """
import os, signal, sys
sys.path.insert(0, sys.argv[1])
import lcb
from lib import run
save = run._save
def crash(*args):
    if sys.argv[3] == "after":
        save(*args)
    os.kill(os.getpid(), signal.SIGKILL)
run._save = crash
lcb.main(["--repo", sys.argv[2], "run", "resume"])
"""
    p = subprocess.run(
        [
            sys.executable,
            "-c",
            driver,
            str(REPO_ROOT / "scripts"),
            str(repo),
            "after" if after_publication else "before",
        ]
    )
    assert p.returncode == -signal.SIGKILL
    seen = cli(repo, "run", "status")
    assert seen["run"]["integrated_sha"] == (sha if after_publication else initial["run"]["base_sha"])
    assert ("first" in seen["run"]["completed"]) == after_publication
    recovered = cli(repo, "run", "resume", "--token", token)
    assert recovered["event"] == ("already_integrated" if after_publication else "integrated")
    assert recovered["next"]["task"] == "second"


def test_racing_workers_have_one_claim_and_one_integration(tmp_path):
    repo, initial = start(tmp_path)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        results = list(
            pool.map(
                lambda name: cli(repo, "run", "resume", "--worker", name, rc=(0, 3)), ["one", "two", "three", "four"]
            )
        )
    assert sum(r.get("event") == "claimed" for r in results) == 1
    assert all(
        r.get("event") == "claimed" or r.get("next", {}).get("action") == "wait" or r.get("code") == "run_changed"
        for r in results
    )
    state = cli(repo, "run", "status")["run"]
    token = state["claim"]["token"]
    assert state["remaining_budget"] == 1
    sha = commit(repo, token)
    verify(repo)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: cli(repo, "run", "resume", "--token", token, rc=(0, 3)), range(4)))
    assert sum(r.get("event") == "integrated" for r in results) == 1
    assert all(
        r.get("event") in {"integrated", "already_integrated"} or r.get("code") == "run_changed" for r in results
    )
    final = cli(repo, "run", "status")
    assert list(final["run"]["completed"]) == ["first"]
    assert git_run(repo, "rev-parse", final["integration_revision"]).stdout.strip() == sha
    assert git_run(repo, "rev-list", "--count", initial["run"]["base_sha"] + "..HEAD").stdout.strip() == "1"


def test_foreign_commit_or_branch_is_never_taken_for_a_wave(tmp_path):
    repo, initial = start(tmp_path)
    token = claim(repo)
    base = initial["run"]["base_sha"]
    commit(repo, "someone-elses-token")
    blocked = cli(repo, "run", "resume", rc=4)
    assert blocked["next"]["reason"] == "head_diverged"
    assert blocked["run"]["completed"] == {} and blocked["run"]["integrated_sha"] == base
    git_run(repo, "switch", "-qc", "claude", base)
    blocked = cli(repo, "run", "resume", rc=4)
    assert blocked["reason"] == "branch_changed" and blocked["run"]["claim"]["token"] == token


def test_receipt_matches_command_commit_and_live_tree(tmp_path):
    repo, _ = start(tmp_path, budget=1)
    token = claim(repo)
    (repo / "value").write_text("one")
    verify(repo)  # correct tree but created on the parent
    commit(repo, token)
    assert cli(repo, "run", "resume")["next"]["action"] == "verify"
    cli(repo, "verify", "--", sys.executable, "-V")
    assert cli(repo, "run", "resume")["next"]["action"] == "verify"
    verify(repo)
    (repo / "value").write_text("unverified change")
    assert cli(repo, "run", "resume", rc=4)["reason"] == "working_tree_changed"
    (repo / "value").write_text("one")
    final = cli(repo, "run", "resume", rc=4)
    assert final["reason"] == "budget_exhausted" and final["status"] == "partial"
    assert final["run"]["stop_reason"] == "budget_exhausted"
    assert "first" in final["run"]["completed"]


def test_review_requires_a_new_receipt_for_each_task(tmp_path):
    repo, initial = start(tmp_path, mode="review")
    # Use the immutable snapshot in two read-only checks.
    oracle = [sys.executable, "-V"]
    plan = tmp_path / "plan.json"
    data = json.loads(plan.read_text())
    for task in data["tasks"]:
        task["verify"] = oracle
    plan.write_text(json.dumps(data))

    def review(*args):
        return cli(repo, "run", args[0], "--id", "snapshot", *args[1:])

    review("start", "--plan", str(plan))
    for _ in range(2):
        assert review("resume", "--worker", "reader")["next"]["action"] == "verify"
        cli(repo, "verify", "--", *oracle)
        response = review("resume")
        assert response["event"] == "integrated"
    assert response["status"] == "accepted"
    assert git_run(repo, "rev-parse", "HEAD").stdout.strip() == initial["run"]["base_sha"]


def test_review_distinguishes_verifications_with_identical_clocks(tmp_path, monkeypatch):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz):
            return cls(2026, 12, 4, tzinfo=tz)

    monkeypatch.setattr(guard, "datetime", FixedClock)
    monkeypatch.setattr(guard, "time", SimpleNamespace(monotonic=lambda: 1.0))
    repo = init_git_repo(tmp_path / "repo")
    oracle = [sys.executable, "-V"]
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "goal": "Check one snapshot twice",
                "mode": "review",
                "tasks": [{"id": name, "verify": oracle} for name in ("first", "second")],
            }
        )
    )
    cli(repo, "run", "start", "--plan", str(plan))
    path = repo / ".lcb/verify_receipt.json"
    receipts = []
    for task in ("first", "second"):
        claim(repo)
        # The previous task's receipt is still on disk when the second task is claimed.
        assert cli(repo, "run", "resume")["next"] == {"action": "verify", "task": task, "argv": oracle}
        assert lcb.main(["--repo", str(repo), "verify", "--", *oracle]) == 0
        receipts.append(json.loads(path.read_bytes()))
        result = cli(repo, "run", "resume")
        assert result["event"] == "integrated"

    assert result["status"] == "accepted"
    first, second = receipts
    assert first.pop("receipt_id") != second.pop("receipt_id")
    assert first == second


def test_first_commit_of_an_unborn_build(tmp_path):
    repo, result = start(tmp_path, unborn=True)
    assert result["run"]["base_sha"] is None
    token = claim(repo)
    commit(repo, token)
    verify(repo)
    assert cli(repo, "run", "resume")["event"] == "integrated"


def test_scope_and_staged_only_edits_are_checked_when_integrating(tmp_path):
    repo, _ = start(tmp_path)
    token = claim(repo)
    cli(repo, "triage", "--targets", "value", "--verification-cmd", shlex.join(VERIFY))
    commit(repo, token)
    verify(repo)
    (repo / "value").write_text("someone else's staged edit")
    git_run(repo, "add", "value")
    (repo / "value").write_text("one")
    assert cli(repo, "run", "resume", rc=4)["reason"] == "index_changed"
    git_run(repo, "restore", "--staged", "value")
    assert cli(repo, "run", "resume")["event"] == "integrated"


def test_passing_mutating_receipt_does_not_verify_the_committed_tree(tmp_path):
    repo = init_git_repo(tmp_path / "repo")
    command = [sys.executable, "-c", "from pathlib import Path; Path('value').write_text('one')"]
    path = tmp_path / "plan.json"
    path.write_text(
        json.dumps({"goal": "check exact tree", "mode": "build", "tasks": [{"id": "one", "verify": command}]})
    )
    cli(repo, "run", "start", "--plan", str(path))
    commit(repo, claim(repo))
    (repo / "value").write_text("different input to the oracle")
    receipt = cli(repo, "verify", "--allow-tree-mutation", "--", *command)
    assert receipt["tree_mutated"] and receipt["passed"]
    assert cli(repo, "run", "resume")["next"]["action"] == "verify"


def test_same_run_id_in_two_worktrees_keeps_both_sessions_independent(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    repo, initial = start(tmp_path)
    token = claim(repo)
    other = tmp_path / "claude"
    cli(repo, "worktree", "create", "claude", "--path", str(other))
    assert cli(other, "run", "status", rc=2)["code"] == "run_not_found"
    cli(other, "run", "start", "--plan", str(tmp_path / "plan.json"))
    other_token = claim(other)
    assert token != other_token
    commit(other, other_token)
    verify(other)
    assert cli(other, "run", "resume")["event"] == "integrated"
    original = cli(repo, "run", "status")
    assert original["run"]["claim"]["token"] == token
    assert original["run"]["completed"] == {}
    assert git_run(repo, "rev-parse", "HEAD").stdout.strip() == initial["run"]["base_sha"]


def test_policy_change_and_active_scope_block_progress(tmp_path):
    repo, _ = start(tmp_path)
    token = claim(repo)
    policy = {
        "schema_version": "1.0",
        "verify_commands": [VERIFY],
        "ci_commands": [VERIFY],
        "locked_tests": [],
        "protected_paths": [],
        "approvers": [],
    }
    commit(repo, token, name=".lcb-policy.json", value=json.dumps(policy))
    assert cli(repo, "run", "resume", rc=4)["reason"] == "policy_changed"
    cli(repo, "run", "start", "--id", "scoped", "--plan", str(tmp_path / "plan.json"))
    cli(repo, "triage", "--targets", "value", "--verification-cmd", shlex.join(VERIFY), "--pre-pmf", rc=4)
    assert cli(repo, "run", "resume", "--id", "scoped", "--worker", "alice", rc=4)["reason"] == "stop_for_human"


@pytest.mark.parametrize(
    "tasks",
    [
        [{"id": "a", "depends_on": ["b"], "verify": VERIFY}],
        [{"id": "a", "depends_on": ["a"], "verify": VERIFY}],
        [{"id": "a", "verify": VERIFY}, {"id": "a", "verify": VERIFY}],
    ],
)
def test_bad_dependencies_never_publish_a_run(tmp_path, tasks):
    repo = init_git_repo(tmp_path / "repo")
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"goal": "demo", "mode": "build", "tasks": tasks}))
    assert cli(repo, "run", "start", "--plan", str(path), rc=2)["code"] == "invalid_run_plan"
    assert cli(repo, "run", "status", rc=2)["code"] == "run_not_found"


@pytest.mark.parametrize(
    ("step", "completed", "status"),
    [
        ({"action": "claim", "task": "a"}, {}, "running"),
        ({"action": "wait", "worker": "w", "task": "a"}, {}, "running"),
        ({"action": "stop", "reason": "head_diverged"}, {}, "waiting_for_input"),
        ({"action": "stop", "reason": "budget_exhausted"}, {"a": {}}, "partial"),
        ({"action": "stop", "reason": "budget_exhausted"}, {}, "failed"),
        ({"action": "done"}, {"a": {}}, "accepted"),
    ],
)
def test_status_is_derived_from_the_next_step_and_the_evidence(step, completed, status):
    from lib import run

    assert run._status(step, {"completed": completed}) == status


@pytest.mark.parametrize(("gate", "fires"), [("1", True), (None, False), ("0", False), ("yes", False)])
def test_crash_point_needs_the_test_hooks_gate(monkeypatch, gate, fires):
    from lib import git_ops

    kills = []
    monkeypatch.setattr(git_ops.os, "kill", lambda pid, sig: kills.append(sig))
    monkeypatch.setenv("LCB_CRASH_AT", "run-before-publish")
    if gate is None:
        monkeypatch.delenv("LCB_TEST_HOOKS", raising=False)
    else:
        monkeypatch.setenv("LCB_TEST_HOOKS", gate)
    git_ops.crash_point("run-after-publish")
    git_ops.crash_point("run-before-publish")
    assert kills == ([signal.SIGKILL] if fires else [])
    env = git_ops.without_crash_hook({"LCB_CRASH_AT": "x", "LCB_TEST_HOOKS": "1", "KEEP": "1"})
    assert env == {"KEEP": "1"}

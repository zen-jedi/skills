"""P3.U2: `run start/status/resume` keep one crash-safe record of verified waves per worktree."""

from __future__ import annotations

import concurrent.futures
import json
import shlex
import signal
import subprocess
from pathlib import Path
from typing import Any

import jsonschema
import p3_helpers as h
import pytest

VERIFY = [h.PY, "-c", "from pathlib import Path; assert Path('value').read_text() == 'one'"]
REF = "refs/worktree/lcb-runs/default"


def _plan(tmp_path: Path, *, mode: str = "build", budget: int | None = 2, tasks: list[Any] | None = None,
          **extra: Any) -> Path:
    plan: dict[str, Any] = {"goal": "Deliver two verified waves", "mode": mode, **extra}
    if budget is not None:
        plan["budget"] = budget
    # `second` is listed first: the order of claims follows the dependencies, not the list.
    plan["tasks"] = tasks if tasks is not None else [
        {"id": "second", "depends_on": ["first"], "verify": VERIFY},
        {"id": "first", "verify": VERIFY},
    ]
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path


def _run(repo: Path, *args: str, rc: int | tuple[int, ...] = 0) -> dict[str, Any]:
    code, out = h.lcb(repo, "run", *args)
    assert code in ((rc,) if isinstance(rc, int) else rc), (code, out)
    out.pop("_stderr", None)
    return out


def _ref(repo: Path, ref: str = REF) -> str | None:
    res = h.git(repo, "rev-parse", "--verify", "-q", ref, check=False)
    return res.stdout.strip() or None


def _head(repo: Path) -> str:
    return h.git(repo, "rev-parse", "HEAD").stdout.strip()


def _start(tmp_path: Path, **plan: Any) -> tuple[Path, dict[str, Any]]:
    repo = h.make_repo(tmp_path)
    out = _run(repo, "start", "--plan", str(_plan(tmp_path, **plan)))
    jsonschema.validate(out["run"], h.schema("run.schema.json"))
    return repo, out


def _claim(repo: Path, worker: str = "alice") -> str:
    out = _run(repo, "resume", "--worker", worker)
    assert out["event"] == "claimed", out
    return str(out["run"]["claim"]["token"])


def _commit_wave(repo: Path, token: str, *, name: str = "value", text: str = "one") -> str:
    h.write(repo, name, text)
    h.git(repo, "add", name)
    h.git(repo, "commit", "-q", "-m", "Wave", "-m", f"LCB-Wave: {token}")
    return _head(repo)


def _verify(repo: Path, argv: list[str] = VERIFY) -> None:
    rc, out = h.lcb(repo, "verify", "--", *argv)
    assert rc == 0, out


def _die(repo: Path, script: str, *args: str) -> None:
    """Run `script` as a worker that is killed with SIGKILL when it is done: no cleanup, no report to lcb."""
    tail = "\nimport os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
    proc = subprocess.run([h.PY, "-c", script + tail, *args], cwd=repo, env=h.clean_env(repo.parent / "home"),
                          capture_output=True, text=True, check=False)
    assert proc.returncode == -signal.SIGKILL, proc.stderr


def test_start_publishes_one_checkpoint_and_status_never_writes(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    head = _head(repo)
    out = _run(repo, "start", "--plan", str(_plan(tmp_path)))
    assert (out["ok"], out["status"], out["event"]) == (True, "running", "started")
    assert out["next"] == {"action": "claim", "task": "first"}
    assert out["journal_ref"] == REF and out["integration_revision"] == REF + "^1"
    run = out["run"]
    jsonschema.validate(run, h.schema("run.schema.json"))
    assert run["branch"] == "refs/heads/main" and run["base_sha"] == run["integrated_sha"] == head
    assert run["remaining_budget"] == 2 and run["claim"] is None and run["completed"] == {}
    assert out["stale_evidence"] == []

    journal = _ref(repo)
    assert journal is not None
    assert h.git(repo, "ls-tree", "--name-only", journal).stdout.split() == ["state.json"]
    assert json.loads(h.git(repo, "show", f"{journal}:state.json").stdout) == run
    assert h.git(repo, "rev-parse", f"{journal}^1").stdout.strip() == head
    for _ in range(2):
        assert _run(repo, "status")["run"] == run
        assert _ref(repo) == journal, "status never writes"
    assert h.git(repo, "status", "--porcelain").stdout == "" and _head(repo) == head
    assert _run(repo, "start", "--plan", str(_plan(tmp_path)), rc=3)["code"] == "run_exists"


BAD_PLANS: list[dict[str, Any]] = [
    {"tasks": [{"id": "a", "depends_on": ["b"], "verify": VERIFY}]},
    {"tasks": [{"id": "a", "depends_on": ["a"], "verify": VERIFY}]},
    {"tasks": [{"id": "a", "verify": VERIFY}, {"id": "a", "verify": VERIFY}]},
    {"tasks": []},
    {"tasks": [{"id": "a", "verify": []}]},
    {"tasks": [{"id": "a b", "verify": VERIFY}]},
    {"mode": "deploy"},
    {"budget": -1},
    {"owner": "someone"},
]


@pytest.mark.parametrize("change", BAD_PLANS)
def test_a_bad_plan_publishes_nothing(tmp_path: Path, change: dict[str, Any]) -> None:
    repo = h.make_repo(tmp_path)
    path = _plan(tmp_path, **change)
    assert _run(repo, "start", "--plan", str(path), rc=2)["code"] == "invalid_run_plan"
    assert _run(repo, "status", rc=2)["code"] == "run_not_found"
    assert h.git(repo, "for-each-ref", "refs/worktree/").stdout == ""


def test_start_refusals(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path / "a")
    assert _run(repo, "start", "--id", "../x", "--plan", str(_plan(tmp_path)), rc=2)["code"] == "invalid_run_id"
    h.git(repo, "switch", "-q", "--detach")
    assert _run(repo, "start", "--plan", str(_plan(tmp_path)), rc=3)["code"] == "run_requires_branch"

    gated = h.make_repo(tmp_path / "b", with_policy=h.policy())
    out = _run(gated, "start", "--plan", str(_plan(tmp_path)), rc=3)
    assert out["code"] == "verify_command_not_allowed", "every task's verify argv must be allowed by the policy"
    assert _ref(gated) is None

    unborn = tmp_path / "c" / "repo"
    unborn.mkdir(parents=True)
    h.git(unborn, "init", "-q", "-b", "main")
    assert _run(unborn, "start", "--plan", str(_plan(tmp_path, mode="review")), rc=3)["code"] == "missing_snapshot"


def test_worker_killed_after_staging_resumes_at_the_commit(tmp_path: Path) -> None:
    repo, initial = _start(tmp_path)
    token = _claim(repo)
    claimed = _ref(repo)
    _die(repo, "import subprocess\nfrom pathlib import Path\nPath('value').write_text('one')\n"
               "subprocess.run(['git', 'add', 'value'], check=True)")
    for _ in range(2):  # every restart names the same single next step and changes nothing
        out = _run(repo, "resume", "--worker", "alice")
        assert out["next"] == {"action": "commit", "task": "first", "trailer": f"LCB-Wave: {token}"}
        assert out["event"] == "unchanged" and out["run"]["remaining_budget"] == 1
        assert _ref(repo) == claimed
    assert h.git(repo, "diff", "--cached", "--name-only").stdout.split() == ["value"], "staged work is kept"
    assert _head(repo) == initial["run"]["base_sha"]
    other = _run(repo, "resume", "--worker", "bob")
    assert other["next"] == {"action": "wait", "worker": "alice", "task": "first"}


def test_worker_killed_after_its_commit_is_verified_and_integrated_once(tmp_path: Path) -> None:
    repo, initial = _start(tmp_path)
    token = _claim(repo)
    claimed = _ref(repo)
    h.write(repo, "value", "one")
    h.git(repo, "add", "value")
    _die(repo, "import subprocess, sys\n"
               "subprocess.run(['git', 'commit', '-qm', 'Wave one', '-m', 'LCB-Wave: ' + sys.argv[1]], check=True)",
         token)
    wave = _head(repo)
    assert _ref(repo) == claimed
    assert _run(repo, "resume")["next"] == {"action": "verify", "task": "first", "argv": VERIFY}
    _verify(repo)
    status = _run(repo, "status")
    assert status["next"]["action"] == "integrate" and status["next"]["commit"] == wave
    assert _ref(repo) == claimed, "status describes the integration but never performs it"

    done = _run(repo, "resume", "--token", token)
    assert done["event"] == "integrated" and done["next"] == {"action": "claim", "task": "second"}
    proof = done["run"]["completed"]["first"]
    assert proof["commit"] == wave and proof["token"] == token and proof["worker"] == "alice"
    assert proof["verification"]["cmd"] == VERIFY and proof["verification"]["passed"] is True
    assert done["run"]["integrated_sha"] == wave and done["run"]["claim"] is None
    assert h.git(repo, "rev-parse", done["integration_revision"]).stdout.strip() == wave
    integrated = _ref(repo)
    again = _run(repo, "resume", "--worker", "alice", "--token", token)
    assert again["event"] == "already_integrated" and _ref(repo) == integrated, "a redelivery changes nothing"

    second = _claim(repo)
    assert second != token
    assert _run(repo, "resume", "--token", token)["event"] == "already_integrated"
    assert _run(repo, "resume", "--token", "f" * 32, rc=3)["code"] == "unknown_claim"
    _commit_wave(repo, second, name="second.txt")
    _verify(repo)
    final = _run(repo, "resume")
    assert final["status"] == "accepted" and final["next"] == {"action": "done"}
    assert set(final["run"]["completed"]) == {"first", "second"} and final["run"]["remaining_budget"] == 0
    assert final["stale_evidence"] == ["first"], "evidence for an older commit is reported as stale"
    assert h.git(repo, "rev-list", "--count", f"{initial['run']['base_sha']}..HEAD").stdout.strip() == "2"
    jsonschema.validate(final["run"], h.schema("run.schema.json"))
    assert "status" not in final["run"], "the status is derived each time, never stored"

    h.write(repo, "value", "changed after acceptance")
    later = _run(repo, "status", rc=4)
    assert (later["status"], later["reason"]) == ("waiting_for_input", "working_tree_changed"), (
        "accepted only while the acceptance conditions hold")
    h.write(repo, "value", "one")
    assert _run(repo, "status")["status"] == "accepted"


def test_a_budget_spent_before_any_evidence_fails_the_run(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    out = _run(repo, "start", "--plan", str(_plan(tmp_path, budget=0)), rc=4)
    assert (out["ok"], out["status"], out["reason"]) == (False, "failed", "budget_exhausted")
    assert out["event"] == "started" and out["run"]["completed"] == {}
    assert _run(repo, "resume", "--worker", "alice", rc=4)["status"] == "failed", "nothing can be claimed"


def _crash(repo: Path, point: str, *args: str) -> None:
    """Run one lcb command with the contract's crash hook (`LCB_CRASH_AT` plus `LCB_TEST_HOOKS=1`), in its own
    process."""
    proc = h.lcb_raw(repo, *args, extra_env={"LCB_CRASH_AT": point, "LCB_TEST_HOOKS": "1"})
    assert proc.returncode == -signal.SIGKILL, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])


def _one_wave_integrated(repo: Path, wave: str, token: str) -> None:
    """Exactly one valid next step, one completed task and one integrated commit."""
    out = _run(repo, "status")
    assert out["next"] == {"action": "claim", "task": "second"}
    assert list(out["run"]["completed"]) == ["first"]
    assert out["run"]["completed"]["first"]["commit"] == wave and out["run"]["completed"]["first"]["token"] == token
    assert out["run"]["integrated_sha"] == wave
    assert h.git(repo, "rev-parse", out["integration_revision"]).stdout.strip() == wave


@pytest.mark.parametrize("point", ["run-before-publish", "run-after-publish"])
def test_lcb_killed_while_publishing_the_checkpoint(tmp_path: Path, point: str) -> None:
    repo, initial = _start(tmp_path)
    token = _claim(repo)
    wave = _commit_wave(repo, token)
    _verify(repo)
    before = _ref(repo)
    _crash(repo, point, "run", "resume")
    published = point == "run-after-publish"
    assert (_ref(repo) != before) is published, "a checkpoint is published whole or not at all"
    seen = _run(repo, "status")
    assert seen["run"]["integrated_sha"] == (wave if published else initial["run"]["base_sha"])
    assert ("first" in seen["run"]["completed"]) is published
    assert seen["next"]["action"] == ("claim" if published else "integrate")
    recovered = _run(repo, "resume", "--token", token)
    assert recovered["event"] == ("already_integrated" if published else "integrated")
    after = _ref(repo)
    assert _run(repo, "resume", "--token", token)["event"] == "already_integrated" and _ref(repo) == after
    _one_wave_integrated(repo, wave, token)


def test_verify_killed_before_its_receipt_is_written(tmp_path: Path) -> None:
    repo, _ = _start(tmp_path)
    token = _claim(repo)
    wave = _commit_wave(repo, token)
    _crash(repo, "verify-before-receipt", "verify", "--", *VERIFY)
    assert h.read_receipt(repo) == {}, "no receipt after the crash"
    assert _run(repo, "resume")["next"] == {"action": "verify", "task": "first", "argv": VERIFY}
    _verify(repo)
    assert _run(repo, "resume", "--token", token)["event"] == "integrated"
    _one_wave_integrated(repo, wave, token)


def test_the_crash_hook_reaches_no_command_lcb_runs(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    probe = [h.PY, "-c", "import os, sys; sys.exit(1 if {'LCB_CRASH_AT', 'LCB_TEST_HOOKS'} & set(os.environ) else 0)"]
    hooks = {"LCB_CRASH_AT": "run-before-publish", "LCB_TEST_HOOKS": "1"}
    proc = h.lcb_raw(repo, "verify", "--", *probe, extra_env=hooks)
    assert proc.returncode == 0, proc.stdout[-2000:]
    unknown = {"LCB_CRASH_AT": "no-such-point", "LCB_TEST_HOOKS": "1"}
    assert h.lcb_raw(repo, "run", "status", extra_env=unknown).returncode == 2


@pytest.mark.parametrize("gate", [None, "0", "yes"])
def test_the_crash_point_alone_does_nothing(tmp_path: Path, gate: str | None) -> None:
    """Without `LCB_TEST_HOOKS=1`, `LCB_CRASH_AT` is ignored: nothing is killed and every step completes."""
    hook = {"LCB_TEST_HOOKS": gate} if gate is not None else {}
    repo, _ = _start(tmp_path)
    token = _claim(repo)
    wave = _commit_wave(repo, token)
    proc = h.lcb_raw(repo, "verify", "--", *VERIFY, extra_env={"LCB_CRASH_AT": "verify-before-receipt", **hook})
    assert proc.returncode == 0, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
    assert h.read_receipt(repo)["cmd"] == VERIFY, "the receipt is written"
    before = _ref(repo)
    proc = h.lcb_raw(repo, "run", "resume", extra_env={"LCB_CRASH_AT": "run-before-publish", **hook})
    assert proc.returncode == 0, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
    assert json.loads(proc.stdout)["event"] == "integrated" and _ref(repo) != before
    _one_wave_integrated(repo, wave, token)


def test_racing_workers_get_one_claim_and_one_integration(tmp_path: Path) -> None:
    repo, initial = _start(tmp_path)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda w: _run(repo, "resume", "--worker", w, rc=(0, 3)), ["w1", "w2", "w3", "w4"]))
    assert sum(r.get("event") == "claimed" for r in results) == 1
    for r in results:
        assert r.get("event") == "claimed" or r.get("next", {}).get("action") == "wait" or r.get("code") == (
            "run_changed"), r
    state = _run(repo, "status")["run"]
    assert state["remaining_budget"] == 1
    wave = _commit_wave(repo, state["claim"]["token"])
    _verify(repo)
    token = state["claim"]["token"]
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: _run(repo, "resume", "--token", token, rc=(0, 3)), range(4)))
    assert sum(r.get("event") == "integrated" for r in results) == 1
    assert all(r.get("event") in {"integrated", "already_integrated"} or r.get("code") == "run_changed"
               for r in results), results
    final = _run(repo, "status")
    assert list(final["run"]["completed"]) == ["first"]
    assert h.git(repo, "rev-parse", final["integration_revision"]).stdout.strip() == wave
    assert h.git(repo, "rev-list", "--count", f"{initial['run']['base_sha']}..HEAD").stdout.strip() == "1"


def test_a_foreign_commit_or_another_branch_is_never_taken_for_the_wave(tmp_path: Path) -> None:
    repo, initial = _start(tmp_path)
    token = _claim(repo)
    _commit_wave(repo, "not-the-issued-token")
    out = _run(repo, "resume", rc=4)
    assert (out["ok"], out["status"], out["reason"]) == (False, "waiting_for_input", "head_diverged")
    assert out["run"]["completed"] == {} and out["run"]["integrated_sha"] == initial["run"]["base_sha"]
    assert out["run"]["stop_reason"] == "head_diverged"
    h.git(repo, "switch", "-q", "-c", "elsewhere", initial["run"]["base_sha"])
    out = _run(repo, "resume", rc=4)
    assert out["reason"] == "branch_changed" and out["run"]["claim"]["token"] == token
    assert out["status"] == "waiting_for_input"


def test_the_receipt_must_match_command_commit_and_live_tree(tmp_path: Path) -> None:
    repo, _ = _start(tmp_path, budget=1)
    token = _claim(repo)
    h.write(repo, "value", "one")
    _verify(repo)  # right content, but verified before the wave commit existed
    _commit_wave(repo, token)
    assert _run(repo, "resume")["next"]["action"] == "verify"
    _verify(repo, [h.PY, "-c", "pass"])  # a passing receipt for another command
    assert _run(repo, "resume")["next"]["action"] == "verify"
    _verify(repo)
    h.write(repo, "value", "unverified")
    blocked = _run(repo, "resume", rc=4)
    assert (blocked["reason"], blocked["status"]) == ("working_tree_changed", "waiting_for_input")
    h.write(repo, "value", "one")
    final = _run(repo, "resume", rc=4)
    assert (final["reason"], final["status"]) == ("budget_exhausted", "partial"), "work left, with evidence"
    assert "first" in final["run"]["completed"] and final["run"]["stop_reason"] == "budget_exhausted"


def test_a_mutating_receipt_never_verifies_the_committed_tree(tmp_path: Path) -> None:
    writer = [h.PY, "-c", "from pathlib import Path; Path('value').write_text('one')"]
    repo, _ = _start(tmp_path, budget=1, tasks=[{"id": "one", "verify": writer}])
    _commit_wave(repo, _claim(repo))
    h.write(repo, "value", "other input")
    rc, receipt = h.lcb(repo, "verify", "--allow-tree-mutation", "--", *writer)
    assert rc == 0 and receipt["tree_mutated"] is True
    assert _run(repo, "resume")["next"]["action"] == "verify"


def test_a_staged_only_edit_blocks_integration(tmp_path: Path) -> None:
    repo, _ = _start(tmp_path)
    token = _claim(repo)
    _commit_wave(repo, token)
    _verify(repo)
    h.write(repo, "value", "staged by someone else")
    h.git(repo, "add", "value")
    h.write(repo, "value", "one")
    assert _run(repo, "resume", rc=4)["reason"] == "index_changed"
    h.git(repo, "restore", "--staged", "value")
    assert _run(repo, "resume")["event"] == "integrated"


def test_an_active_scope_is_enforced_before_integration(tmp_path: Path) -> None:
    repo, _ = _start(tmp_path)
    token = _claim(repo)
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", shlex.join(VERIFY))
    assert rc == 0, out
    _commit_wave(repo, token)  # `value` is outside the scope
    _verify(repo)
    blocked = _run(repo, "resume", rc=4)
    assert blocked["reason"] == "guard_blocked" and blocked["next"]["violations"], blocked
    assert blocked["status"] == "waiting_for_input"
    assert blocked["run"]["completed"] == {}


def test_a_committed_policy_change_stops_the_run(tmp_path: Path) -> None:
    repo, _ = _start(tmp_path)
    token = _claim(repo)
    _commit_wave(repo, token, name=".lcb-policy.json", text=json.dumps(h.policy(verify_commands=[VERIFY])))
    assert _run(repo, "resume", rc=4)["reason"] == "policy_changed"


def test_review_mode_needs_a_fresh_receipt_per_task_and_never_commits(tmp_path: Path) -> None:
    oracle = [h.PY, "-c", "pass"]
    tasks = [{"id": "map", "verify": oracle}, {"id": "check", "depends_on": ["map"], "verify": oracle}]
    repo, initial = _start(tmp_path, mode="review", tasks=tasks)
    for task in ("map", "check"):
        out = _run(repo, "resume", "--worker", "reader")
        assert out["event"] == "claimed" and out["next"] == {"action": "verify", "task": task, "argv": oracle}
        _verify(repo, oracle)
        out = _run(repo, "resume")
        assert out["event"] == "integrated"
    assert out["status"] == "accepted" and _head(repo) == initial["run"]["base_sha"]


def test_an_unborn_build_starts_with_the_root_commit(tmp_path: Path) -> None:
    (tmp_path / "home").mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    h.git(repo, "init", "-q", "-b", "main")
    h.git(repo, "config", "user.name", "Fixture")
    h.git(repo, "config", "user.email", "fixture@example.com")
    out = _run(repo, "start", "--plan", str(_plan(tmp_path)))
    assert out["run"]["base_sha"] is None and out["integration_revision"] is None
    token = _claim(repo)
    root = _commit_wave(repo, token)
    _verify(repo)
    done = _run(repo, "resume")
    assert done["event"] == "integrated" and done["run"]["integrated_sha"] == root


def test_runs_are_per_worktree_and_per_id(tmp_path: Path) -> None:
    repo, initial = _start(tmp_path)
    token = _claim(repo)
    other = _run(repo, "start", "--id", "other", "--plan", str(_plan(tmp_path)))
    assert other["journal_ref"] == "refs/worktree/lcb-runs/other" and other["run"]["claim"] is None
    assert _run(repo, "status")["run"]["claim"]["token"] == token
    linked = tmp_path / "linked"
    rc, out = h.lcb(repo, "worktree", "create", "linked", "--path", str(linked))
    assert rc == 0, out
    assert _run(linked, "status", rc=2)["code"] == "run_not_found"


# Phase 2 still holds for every git call `run` makes.


def test_planted_grafts_cannot_pass_off_a_foreign_commit_as_the_wave(tmp_path: Path) -> None:
    repo, initial = _start(tmp_path)
    token = _claim(repo)
    tip = initial["run"]["integrated_sha"]
    _commit_wave(repo, "unrelated", name="smuggled.txt", text="x")
    wave = _commit_wave(repo, token)
    grafts = repo / ".git" / "info" / "grafts"
    grafts.parent.mkdir(exist_ok=True)
    grafts.write_text(f"{wave} {tip}\n", encoding="utf-8")  # pretend the wave sits directly on the tip
    out = _run(repo, "resume", rc=4)
    assert out["reason"] == "head_diverged" and out["run"]["completed"] == {}


def test_a_planted_shallow_file_is_refused(tmp_path: Path) -> None:
    repo, _ = _start(tmp_path)
    (repo / ".git" / "shallow").write_text(_head(repo) + "\n", encoding="utf-8")
    out = _run(repo, "status", rc=3)
    assert out["code"] == "unexpected_shallow"


def test_a_replace_ref_cannot_forge_the_checkpoint(tmp_path: Path) -> None:
    repo, _ = _start(tmp_path)
    token = _claim(repo)
    journal = _ref(repo)
    assert journal is not None
    forged = json.loads(h.git(repo, "show", f"{journal}:state.json").stdout)
    forged.update(claim=None, remaining_budget=99)
    blob = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input=json.dumps(forged),
                          capture_output=True, text=True, check=True).stdout.strip()
    tree = subprocess.run(["git", "-C", str(repo), "mktree"], input=f"100644 blob {blob}\tstate.json\n",
                          capture_output=True, text=True, check=True).stdout.strip()
    fake = h.git(repo, "commit-tree", tree, "-m", "forged").stdout.strip()
    h.git(repo, "replace", journal, fake)
    seen = _run(repo, "status")["run"]
    assert seen["claim"]["token"] == token and seen["remaining_budget"] == 1


def test_run_leaves_the_sandbox_and_its_journal_is_denied(tmp_path: Path) -> None:
    """P5.U6: `run start` and `run resume` are excluded like `triage` and `scope`; `run drive`, which runs the plan's
    commands through `verify`, is not. The sandbox may not write the journal's directory."""
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    excluded = out["settings"]["sandbox"]["excludedCommands"]
    prefix = f"python3 {h.LCB.resolve()} --repo {repo.resolve()}"
    assert {f"{prefix} run start *", f"{prefix} run resume *"} <= set(excluded), excluded
    assert not any(e.startswith(f"{prefix} run ") and e not in (f"{prefix} run start *", f"{prefix} run resume *")
                   for e in excluded), excluded
    assert "Edit(./.git/refs/worktree/lcb-runs/**)" in h.deny_rules(out), h.deny_rules(out)
    assert (repo / ".git" / "refs" / "worktree" / "lcb-runs").is_dir(), "created, so no placeholder is planted"

"""P11.U6 edges: read-only paths, the open-wave cap, the stall rule, worker identity and subprocess workers."""

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import REPO_ROOT, git_run, init_git_repo
from lib import driver_adapters, run
from lib.git_ops import LcbError

VERIFY = [sys.executable, "-c", "from pathlib import Path; assert Path('value').read_text() == 'one'"]


def cli(repo, *args, rc=0, env=None):
    p = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/lcb.py"), "--repo", str(repo), *map(str, args)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )
    result = json.loads(p.stdout)
    assert p.returncode == rc, (p.returncode, result)
    return result


def repo_with(tmp_path, name="repo"):
    return init_git_repo(
        tmp_path / name,
        files={"README.md": "# r\n", "tests/test_app.py": "x = 1\n", "app/[id]/page.tsx": "a\n", "value": "zero"},
    )


def start(repo, tmp_path, run_id="default", **plan_extra):
    task = {"id": "w1", "verify": VERIFY, **plan_extra.pop("task", {})}
    plan = {"goal": "g", "mode": "build", "tasks": [task], **plan_extra}
    path = tmp_path / f"plan-{run_id}-{repo.name}.json"
    path.write_text(json.dumps(plan))
    return cli(repo, "run", "start", "--id", run_id, "--plan", path)


def journal(repo, run_id="default"):
    return git_run(repo, "rev-parse", "-q", "--verify", f"refs/worktree/lcb-runs/{run_id}", check=False).stdout


def wave(repo, token):
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "Wave", "-m", f"LCB-Wave: {token}")
    return git_run(repo, "rev-parse", "HEAD").stdout.strip()


# --- readonly_paths ---------------------------------------------------------------------------------------------


def changed(repo, globs):
    base = git_run(repo, "rev-parse", "HEAD~1").stdout.strip()
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    return driver_adapters.readonly_violations(repo, base, head, globs)


@pytest.mark.parametrize(
    ("edit", "globs", "expected"),
    [
        ("chmod", ["tests/**"], ["tests/test_app.py"]),
        ("symlink", ["tests/**"], ["tests/test_app.py"]),
        ("add_under", ["tests/**"], ["tests/new_test.py"]),
        ("literal_bracket", ["app/[id]/page.tsx"], ["app/[id]/page.tsx"]),
        ("case", ["TESTS/**"], ["tests/test_app.py"]),
        ("directory_glob", ["tests"], ["tests/test_app.py"]),
        ("outside", ["tests/**"], []),
    ],
)
def test_readonly_violations_see_every_kind_of_change(tmp_path, edit, globs, expected):
    repo = repo_with(tmp_path)
    if edit == "chmod":
        (repo / "tests/test_app.py").chmod(0o755)
    elif edit == "symlink":
        (repo / "tests/test_app.py").unlink()
        (repo / "tests/test_app.py").symlink_to("../README.md")
    elif edit == "add_under":
        (repo / "tests/new_test.py").write_text("y = 2\n")
    elif edit == "literal_bracket":
        (repo / "app/[id]/page.tsx").write_text("b\n")
    elif edit in ("case", "directory_glob"):
        (repo / "tests/test_app.py").write_text("x = 2\n")
    else:
        (repo / "value").write_text("one")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "edit")
    assert changed(repo, globs) == expected


def test_readonly_rename_names_the_old_path_whatever_the_rename_config(tmp_path):
    repo = repo_with(tmp_path)
    git_run(repo, "config", "diff.renames", "copies")
    git_run(repo, "mv", "tests/test_app.py", "moved.py")
    git_run(repo, "commit", "-qm", "move")
    assert changed(repo, ["tests/**"]) == ["tests/test_app.py"]


def test_readonly_violations_of_an_unborn_base_list_the_whole_tree(tmp_path):
    repo = repo_with(tmp_path)
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    assert driver_adapters.readonly_violations(repo, None, head, ["tests/**"]) == ["tests/test_app.py"]
    assert driver_adapters.readonly_violations(repo, None, head, []) == []


@pytest.mark.parametrize("glob", ["", "./", "/", "/tests/**", "../tests/**", "tests/../app/**", "a\0b"])
def test_readonly_globs_that_could_never_match_are_refused(glob):
    plan = {"goal": "g", "mode": "build", "tasks": [{"id": "w1", "verify": VERIFY, "readonly_paths": [glob]}]}
    with pytest.raises(LcbError) as exc:
        run._validate_plan(plan)
    assert exc.value.code == "invalid_run_plan"


def test_readonly_is_checked_before_host_verification_even_without_a_token(tmp_path, monkeypatch):
    repo = repo_with(tmp_path)
    start(repo, tmp_path, task={"readonly_paths": ["tests/**"]})
    token = cli(repo, "run", "resume", "--worker", "alice")["run"]["claim"]["token"]
    (repo / "value").write_text("one")
    (repo / "tests/test_app.py").write_text("x = 2\n")
    wave(repo, token)
    assert cli(repo, "verify", "--", *VERIFY)["passed"] is True  # the receipt file says integrate
    before = journal(repo)

    def never(*args, **kwargs):
        raise AssertionError("host verification ran before the read-only check")

    monkeypatch.setattr(run, "run_verification", never)
    for given in (None, token):
        args = SimpleNamespace(repo=repo, id="default", operation="resume", worker=None, token=given)
        with pytest.raises(LcbError) as exc:
            run.transition(args)
        assert exc.value.code == "readonly_path_modified"
        assert exc.value.details == {"task": "w1", "paths": ["tests/test_app.py"]}
    assert journal(repo) == before
    # Another worker polling and a status read are not integration requests: they still answer.
    assert cli(repo, "run", "status")["next"]["action"] == "integrate"
    assert cli(repo, "run", "resume", "--token", "0" * 32, rc=3)["code"] == "unknown_claim"


# --- max_open_waves ---------------------------------------------------------------------------------------------


def test_open_waves_in_a_linked_worktree_count_even_when_its_directory_is_gone(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    repo = repo_with(tmp_path)
    other = tmp_path / "other"
    cli(repo, "worktree", "create", "other", "--path", other)
    start(other, tmp_path, run_id="there")
    cli(other, "run", "resume", "--id", "there", "--worker", "a")
    start(repo, tmp_path, max_open_waves=1)
    before = journal(repo)
    refused = cli(repo, "run", "resume", "--worker", "b", rc=3)
    assert refused["code"] == "max_open_waves_reached"
    assert refused["details"]["open_waves"] == [f"{other.resolve()}:there"]
    shutil.rmtree(other)  # not pruned: its gitdir and claim are still there
    assert cli(repo, "run", "resume", "--worker", "b", rc=3)["details"]["open_waves"] == [f"{other.resolve()}:there"]
    assert journal(repo) == before


def test_a_plain_git_worktree_and_an_unreadable_checkpoint_count_as_open(tmp_path):
    repo = repo_with(tmp_path)
    plain = tmp_path / "plain"
    git_run(repo, "worktree", "add", "-q", "-b", "plain", str(plain))
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(plain, "update-ref", "refs/worktree/lcb-runs/forged", head)  # a commit without state.json
    start(repo, tmp_path, max_open_waves=2)
    assert run._open_waves(repo, "default") == [f"{plain.resolve()}:forged"]
    git_run(repo, "update-ref", "refs/worktree/lcb-runs/broken", head)
    refused = cli(repo, "run", "resume", "--worker", "b", rc=3)
    assert refused["code"] == "max_open_waves_reached"
    assert refused["details"]["open_waves"] == sorted([f"{plain.resolve()}:forged", f"{repo}:broken"])
    assert cli(repo, "run", "status")["run"]["claim"] is None


def test_runs_without_a_claim_do_not_count_and_the_cap_excludes_the_claiming_run(tmp_path):
    repo = repo_with(tmp_path)
    start(repo, tmp_path, run_id="idle")
    start(repo, tmp_path, max_open_waves=1)
    assert run._open_waves(repo, "default") == []
    assert cli(repo, "run", "resume", "--worker", "a")["event"] == "claimed"
    assert run._open_waves(repo, "idle") == [f"{repo}:default"]


def test_racing_claims_never_exceed_the_cap(tmp_path):
    repo = repo_with(tmp_path)
    ids = [f"r{i}" for i in range(6)]
    for run_id in ids:
        start(repo, tmp_path, run_id=run_id, max_open_waves=1)

    def claim(run_id):
        p = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/lcb.py"), "--repo", str(repo), "run", "resume", "--id", run_id,
             "--worker", run_id],
            capture_output=True, text=True, timeout=60,
        )
        return p.returncode, json.loads(p.stdout)

    with concurrent.futures.ThreadPoolExecutor(len(ids)) as pool:
        results = list(pool.map(claim, ids))
    assert sorted(rc for rc, _ in results) == [0] + [3] * (len(ids) - 1), results
    assert {out.get("code") for rc, out in results if rc} == {"max_open_waves_reached"}


# --- plan contract and worker identity -------------------------------------------------------------------------


def driven_plan(**driver):
    return {
        "goal": "g",
        "mode": "build",
        "driver": {"kind": "claude-cli", "command": ["claude"], "max_attempts": 2, **driver},
        "tasks": [{"id": "w1", "prompt": "p", "verify": VERIFY}],
    }


@pytest.mark.parametrize(
    "mutation",
    [{"max_attempts": True}, {"max_attempts": 21}, {"command": ["cl\0aude"]}, {"command": ["claude", ""]},
     {"command": "claude"}, {"extra": 1}, {"kind": "opencode-http"}],
)
def test_malformed_drivers_are_refused(mutation):
    with pytest.raises(LcbError) as exc:
        run._validate_plan(driven_plan(**mutation))
    assert exc.value.code == "invalid_run_plan"


@pytest.mark.parametrize("field", ["no_progress_rounds", "max_open_waves"])
@pytest.mark.parametrize("value", [True, 1.0, -1, None])
def test_limits_must_be_positive_integers(field, value):
    with pytest.raises(LcbError) as exc:
        run._validate_plan({**driven_plan(), field: value})
    assert exc.value.code == "invalid_run_plan"


def test_only_run_drive_claims_a_driver_run(tmp_path):
    repo = repo_with(tmp_path)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(driven_plan()))
    cli(repo, "run", "start", "--plan", path)
    before = journal(repo)
    for worker in ("human", "claude-cli", "opencode/vllm/glm-5.3"):
        assert cli(repo, "run", "resume", "--worker", worker, rc=3)["code"] == "wrong_worker"
    assert journal(repo) == before


def test_a_missing_driver_binary_is_refused_before_anything_is_claimed(tmp_path):
    repo = repo_with(tmp_path)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(driven_plan(command=["lcb-u6-no-such-binary"])))
    cli(repo, "run", "start", "--plan", path)
    before = journal(repo)
    assert cli(repo, "run", "drive", "--wait-seconds", "5", rc=3)["code"] == "driver_unavailable"
    assert journal(repo) == before and cli(repo, "run", "status")["run"]["claim"] is None


# --- stall rule -------------------------------------------------------------------------------------------------


def failed(error_hash=None, **extra):
    return {"status": "failed", "reason": "verification_failed", **({"error_hash": error_hash} if error_hash else {}),
            **extra}


def test_stall_needs_n_failures_with_one_identity():
    same = [failed("a" * 64), failed("a" * 64)]
    assert driver_adapters.stalled(same, 2)
    assert not driver_adapters.stalled(same, 3)
    assert not driver_adapters.stalled(same, None) and not driver_adapters.stalled(same, True)
    assert not driver_adapters.stalled([failed("a" * 64), failed("b" * 64)], 2)
    assert not driver_adapters.stalled([failed("a" * 64), {"status": "pending"}], 2)
    assert not driver_adapters.stalled([failed("a" * 64), {"status": "answered", "error_hash": "a" * 64}], 2)
    # OpenCode turns: reason and error.
    assert driver_adapters.stalled([failed(error="x"), failed(error="x")], 2)
    assert not driver_adapters.stalled([failed(error="x"), failed(error="y")], 2)


def test_failure_identities_bind_tree_and_outcome():
    summary = {"exit_code": 1, "tests_executed": 1, "passed": False, "code": None}
    base = driver_adapters.verification_hash("t1", summary)
    assert base == driver_adapters.verification_hash("t1", dict(summary))
    assert base != driver_adapters.verification_hash("t2", summary)
    assert base != driver_adapters.verification_hash("t1", {**summary, "tests_executed": 2})
    assert base != driver_adapters.verification_hash("t1", {**summary, "exit_code": 2})
    assert driver_adapters.empty_diff_hash("t1") == driver_adapters.empty_diff_hash("t1")
    assert driver_adapters.empty_diff_hash("t1") not in (driver_adapters.empty_diff_hash("t2"), base)


# --- subprocess workers -----------------------------------------------------------------------------------------


def _alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def _gone(pid: int, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


def fake_worker(tmp_path, body):
    bins = tmp_path / "bins"
    bins.mkdir(exist_ok=True)
    path = bins / "claude"
    path.write_text(f"#!{sys.executable}\nimport json, os, subprocess, sys, time\n{body}")
    path.chmod(0o755)
    return bins


def drive_once(monkeypatch, tmp_path, body, prompt="do it", seconds=20):
    bins = fake_worker(tmp_path, body)
    monkeypatch.setenv("PATH", f"{bins}:{os.environ['PATH']}")
    worker = driver_adapters.for_plan(driven_plan())
    try:
        worker.start(tmp_path, {"prompt": prompt}, {"LCB_WAVE_TOKEN": "tok", "LCB_WAVE_BASE": "base"})
        return worker.poll(time.monotonic() + seconds)
    finally:
        worker.cancel()


def test_worker_sees_the_prompt_on_stdin_only_and_no_ambient_git_or_lcb_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("LCB_REQUIRE_SCOPE", "1")
    monkeypatch.setenv("LCB_SECRET", "s")
    monkeypatch.setenv("GIT_DIR", "/elsewhere")
    monkeypatch.setenv("U6_KEEP", "kept")
    body = (
        "print(json.dumps({'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'cwd': os.getcwd(), "
        "'keep': os.environ.get('U6_KEEP'), "
        "'vars': sorted(k for k in os.environ if k.startswith(('LCB_', 'GIT_')))}))\n"
    )
    outcome, data = drive_once(monkeypatch, tmp_path, body, prompt="SECRET-PROMPT")
    seen = json.loads(data["text"])
    assert outcome == "answered" and data["exit_code"] == 0
    assert seen["argv"] == [] and seen["stdin"] == "SECRET-PROMPT" and seen["cwd"] == str(tmp_path)
    assert seen["vars"] == ["LCB_WAVE_BASE", "LCB_WAVE_TOKEN"] and seen["keep"] == "kept"


def test_worker_env_refuses_any_other_wave_variable():
    with pytest.raises(ValueError):
        driver_adapters.worker_env({"LCB_REQUIRE_SCOPE": "0"})


def test_a_large_unread_prompt_and_a_flood_of_output_do_not_block(tmp_path, monkeypatch):
    body = "sys.stdout.write('x' * 3_000_000)\nsys.stdout.write('END')\n"
    started = time.monotonic()
    outcome, data = drive_once(monkeypatch, tmp_path, body, prompt="p" * 2_000_000, seconds=30)
    assert outcome == "answered" and time.monotonic() - started < 25
    assert len(data["text"]) <= 2000 and data["text"].endswith("END")


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")
def test_processes_a_worker_leaves_behind_are_killed(tmp_path, monkeypatch):
    pidfile = tmp_path / "child.pid"
    body = (
        f"child = subprocess.Popen(['sleep', '60'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"open({str(pidfile)!r}, 'w').write(str(child.pid))\n"
    )
    outcome, _ = drive_once(monkeypatch, tmp_path, body)
    assert outcome == "answered"
    assert _gone(int(pidfile.read_text())), "a background child outlived its worker"


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")
def test_the_whole_process_group_is_killed_at_the_deadline(tmp_path, monkeypatch):
    pidfile = tmp_path / "child.pid"
    body = (
        f"child = subprocess.Popen(['sleep', '60'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    started = time.monotonic()
    outcome, data = drive_once(monkeypatch, tmp_path, body, seconds=2)
    assert (outcome, data) == ("pending", {"reason": "wait_timeout"}) and time.monotonic() - started < 15
    assert _gone(int(pidfile.read_text())), "a grandchild outlived the wait budget"


def test_a_driver_that_cannot_execute_is_unavailable(tmp_path, monkeypatch):
    bins = tmp_path / "bins"
    bins.mkdir()
    (bins / "claude").write_bytes(b"\x7fELF-not-really")
    (bins / "claude").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bins}:{os.environ['PATH']}")
    worker = driver_adapters.for_plan(driven_plan())
    with pytest.raises(LcbError) as exc:
        worker.start(tmp_path, {"prompt": "p"}, {})
    assert exc.value.code == "driver_unavailable" and exc.value.details["kind"] == "claude-cli"
    worker.cancel()


# --- the coordinator refuses a read-only change before verifying a driven wave ----------------------------------


def test_driven_wave_touching_readonly_paths_is_refused_before_verify(tmp_path):
    repo = repo_with(tmp_path)
    (repo / ".gitignore").write_text(".lcb/\n")
    git_run(repo, "add", ".gitignore")
    git_run(repo, "commit", "-qm", "ignore")
    bins = fake_worker(
        tmp_path,
        "from pathlib import Path\nsys.stdin.read()\nPath('value').write_text('one')\n"
        "Path('tests/test_app.py').write_text('x = 3\\n')\n"
        "subprocess.run(['git', 'add', '-A'], check=True)\n"
        "subprocess.run(['git', 'commit', '-qm', 'w\\n\\nLCB-Wave: ' + os.environ['LCB_WAVE_TOKEN']], check=True)\n",
    )
    plan = driven_plan()
    plan["tasks"][0]["readonly_paths"] = ["tests/**"]
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    cli(repo, "run", "start", "--plan", path)
    env = {**os.environ, "PATH": f"{bins}:{os.environ['PATH']}"}
    out = cli(repo, "run", "drive", "--wait-seconds", "60", rc=3, env=env)
    assert out["code"] == "readonly_path_modified" and out["details"]["paths"] == ["tests/test_app.py"]
    assert not (repo / ".lcb" / "verify_receipt.json").exists()
    before = journal(repo)
    assert cli(repo, "run", "drive", "--wait-seconds", "60", rc=3, env=env)["code"] == "readonly_path_modified"
    assert journal(repo) == before

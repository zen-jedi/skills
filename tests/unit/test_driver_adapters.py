"""P11.U6 edges: read-only paths, the open-wave cap, the stall rule, worker identity and subprocess workers."""

import concurrent.futures
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from conftest import REPO_ROOT, git_run, init_git_repo
from lib import build, coordinator, driver_adapters, run, verify_budget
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


def test_readonly_covers_a_bumped_submodule_and_a_retargeted_symlinked_directory(tmp_path):
    sub = init_git_repo(tmp_path / "sub", files={"lib.c": "1\n"})
    repo = init_git_repo(tmp_path / "repo", files={"real/test_a.py": "a\n", "fake/test_a.py": "b\n", "src/m.py": "m\n"})
    (repo / "tests").symlink_to("real")
    git_run(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "vendor/lib")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "base")
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    globs = ["vendor/lib/**", "tests/*.py", "**/conftest.py"]
    # The base itself (an unborn integrated_sha lists the whole tree): the symlink and the gitlink count.
    assert driver_adapters.readonly_violations(repo, None, base, globs) == ["tests", "vendor/lib"]
    (repo / "vendor/lib/lib.c").write_text("2\n")
    git_run(repo / "vendor/lib", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
            "commit", "-qam", "bump")
    (repo / "tests").unlink()
    (repo / "tests").symlink_to("fake")
    (repo / "src/m.py").write_text("n\n")  # a regular file is not widened: nothing lies under it
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "bump and retarget")
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    assert driver_adapters.readonly_violations(repo, base, head, globs) == ["tests", "vendor/lib"]
    assert driver_adapters.readonly_violations(repo, base, head, ["vendor/lib/**"]) == ["vendor/lib"]
    assert driver_adapters.readonly_violations(repo, base, head, ["tests/**"]) == ["tests"]
    assert driver_adapters.readonly_violations(repo, base, head, ["vendor/other/**", "real/**", "src2/**"]) == []
    assert driver_adapters.readonly_violations(repo, base, head, ["src/*.py"]) == ["src/m.py"]


def test_a_symlink_replacing_a_readonly_directory_names_the_old_files_and_the_link(tmp_path):
    repo = repo_with(tmp_path)
    shutil.rmtree(repo / "tests")
    (repo / "tests").symlink_to("app")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "dir to link")
    assert changed(repo, ["tests/**"]) == ["tests", "tests/test_app.py"]


def test_covers_below_leaves_bracket_text_alone_when_making_wildcards_concrete():
    """P11.U6 review round 2 (FOLLOWUPS): `_covers_below` substituted `*`/`?` inside a bracket class too, so a
    glob like `tests/[*?]*.py` matched neither its class nor its own literal text and a link below it was not
    widened; bracket text now stays as it is (the matcher reads it as a class or as itself), and the semantics
    of every valid pattern that has no wildcard inside a class are unchanged."""
    assert driver_adapters._covers_below("tests", "tests/[*?]*.py")
    assert driver_adapters._covers_below("tests", "tests/[?i]*.py")
    # Controls at d526cff: wildcards outside a class, a literal bracket path and a plain name still cover.
    assert driver_adapters._covers_below("tests", "tests/*.py")
    assert driver_adapters._covers_below("app", "app/[id]/page.tsx")
    assert driver_adapters._covers_below("tests", "tests")
    assert not driver_adapters._covers_below("src", "tests/*.py")
    assert not driver_adapters._covers_below("tests", "src/[?i]*.py")


def test_covers_below_counts_a_bracket_class_it_cannot_split_as_covering():
    """A bracket expression that spans a `/` cannot be classified against the segment split, so the widening
    check fails closed: the link counts as covering the glob instead of guessing from a misread tail."""
    assert driver_adapters._covers_below("a", "x[a/b]*")


def test_readonly_covers_a_retargeted_symlink_under_a_bracket_class_glob(tmp_path):
    """P11.U6 review round 2 (FOLLOWUPS): a read-only glob whose class holds `*`/`?` still widens over a changed
    link, while the same glob away from the link keeps flagging nothing."""
    repo = init_git_repo(tmp_path / "repo", files={"real/test_a.py": "a\n", "fake/test_a.py": "b\n"})
    (repo / "tests").symlink_to("real")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "base")
    (repo / "tests").unlink()
    (repo / "tests").symlink_to("fake")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-qm", "retarget")
    assert changed(repo, ["tests/[?t]*.py"]) == ["tests"]
    assert changed(repo, ["tests/*.py"]) == ["tests"]  # control: no wildcard inside the class, unchanged
    assert changed(repo, ["src/[?t]*.py"]) == []  # the glob away from the link still flags nothing


@pytest.mark.parametrize("glob", ["", "./", "/", "/tests/**", "../tests/**", "tests/../app/**", "a\0b",
                                  "tests/[z-a]*", "tests/[Z-a]*"])
def test_readonly_globs_that_could_never_match_are_refused(glob):
    plan = {"goal": "g", "mode": "build", "tasks": [{"id": "w1", "verify": VERIFY, "readonly_paths": [glob]}]}
    with pytest.raises(LcbError) as exc:
        run._validate_plan(plan)
    assert exc.value.code == "invalid_run_plan"


@pytest.mark.parametrize("glob", ["tests/[a-z]*", "app/[id]/page.tsx", "tests/[!_]*", "tests/[", "**"])
def test_readonly_globs_the_matcher_compiles_are_accepted(glob):
    plan = {"goal": "g", "mode": "build", "tasks": [{"id": "w1", "verify": VERIFY, "readonly_paths": [glob]}]}
    assert run._validate_plan(plan)["tasks"][0]["readonly_paths"] == [glob]
    driver_adapters.readonly_match("tests/x", glob)  # never raises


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


def test_open_waves_in_a_linked_worktree_count_even_when_its_directory_is_gone(tmp_path):
    repo = repo_with(tmp_path)
    other = tmp_path / "other"
    git_run(repo, "worktree", "add", "-q", str(other))
    start(repo, tmp_path, run_id="there")
    cli(repo, "run", "resume", "--id", "there", "--worker", "a")
    # Move the claimed run into the worktree, where an older lcb could have claimed it.
    claimed = git_run(repo, "rev-parse", "refs/worktree/lcb-runs/there").stdout.strip()
    git_run(other, "update-ref", "refs/worktree/lcb-runs/there", claimed)
    git_run(repo, "update-ref", "-d", "refs/worktree/lcb-runs/there")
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


def _bwrap_works() -> bool:
    found = shutil.which("bwrap")
    return found is not None and subprocess.run(
        [found, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"], capture_output=True, check=False
    ).returncode == 0


# --- TD-28: the driven verification budget ----------------------------------------------------------------------


def test_an_invalid_verify_seconds_budget_is_refused_before_anything_runs(tmp_path):
    repo = repo_with(tmp_path)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(driven_plan()))
    cli(repo, "run", "start", "--plan", path)
    before = journal(repo)
    for bad in ("0", "-1", "nan", "inf"):
        assert cli(repo, "run", "drive", "--wait-seconds", "5", "--verify-seconds", bad, rc=2)["code"] == \
            "invalid_drive"
    # A leading minus is argparse's own refusal (`-inf` reads as an option): still exit 2, nothing claimed.
    assert cli(repo, "run", "drive", "--wait-seconds", "5", "--verify-seconds=-inf", rc=2)["code"] == \
        "invalid_drive"
    assert journal(repo) == before and cli(repo, "run", "status")["run"]["claim"] is None




def test_the_second_verifier_supervisor_maps_timeout_crash_and_typed_errors(tmp_path, monkeypatch):
    """TD-28 closure: `driven_host_verification` (the whole trusted second verification as one child) raises a
    typed `verification_timeout` whose details are an attempt diagnostic only — no exit code, tree hash or
    test count invented, `passed` false — maps a child's typed LcbError to the same code and exit code, and
    reports a crashed or unreadable child as its own infrastructure error. A manual `run resume`
    (`verify_timeout is None`) never enters this path."""
    from lib import host_verify
    from lib.git_ops import LcbError as Err

    repo = repo_with(tmp_path)
    with mock.patch.object(host_verify.verify_budget, "run_bounded", return_value=(None, "tail", "", True)):
        with pytest.raises(Err) as exc:
            host_verify.driven_host_verification(repo, ["cmd"], reply=None, allow_tree_mutation=False, budget=5)
        assert (exc.value.code, exc.value.exit_code) == ("verification_timeout", 4), exc.value
        diagnostic = exc.value.details["timeout"]
        assert diagnostic == {"cmd": ["cmd"], "passed": False, "timed_out": True,
                              "verify_budget_seconds": 5, "output_tail": "tail"}, diagnostic
    with mock.patch.object(host_verify.verify_budget, "run_bounded", return_value=(0, "not json", "", False)):
        with pytest.raises(Err) as exc:
            host_verify.driven_host_verification(repo, ["cmd"], reply=None, allow_tree_mutation=False, budget=5)
        assert exc.value.code == "internal_error", exc.value
    typed = json.dumps({"lcb_error": {"ok": False, "error": "m", "code": "missing_binary", "exit_code": 5,
                                      "details": {"executable": "x"}}})
    with mock.patch.object(host_verify.verify_budget, "run_bounded", return_value=(0, typed, "", False)):
        with pytest.raises(Err) as exc:
            host_verify.driven_host_verification(repo, ["cmd"], reply=None, allow_tree_mutation=False, budget=5)
        assert (exc.value.code, exc.value.exit_code, exc.value.details) == \
            ("missing_binary", 5, {"executable": "x"}), exc.value
    # A child refusal with no details keeps them empty ({}), never a fabricated nested wrapper.
    bare = json.dumps({"lcb_error": {"ok": False, "error": "m", "code": "missing_binary", "exit_code": 5}})
    with mock.patch.object(host_verify.verify_budget, "run_bounded", return_value=(0, bare, "", False)):
        with pytest.raises(Err) as exc:
            host_verify.driven_host_verification(repo, ["cmd"], reply=None, allow_tree_mutation=False, budget=5)
        assert (exc.value.code, exc.value.exit_code, exc.value.details) == ("missing_binary", 5, {}), exc.value
    receipt = {"cmd": ["cmd"], "passed": True, "exit_code": 0}
    good = json.dumps({"receipt": receipt, "empty_oracle": False})
    with mock.patch.object(host_verify.verify_budget, "run_bounded", return_value=(0, good, "", False)):
        assert host_verify.driven_host_verification(repo, ["cmd"], reply=None, allow_tree_mutation=False,
                                                    budget=5) == receipt


@pytest.mark.skipif(not _bwrap_works(), reason="the second verifier runs in lcb's Bubblewrap namespace")
def test_a_driven_second_verification_over_budget_errors_without_integrating(tmp_path):
    """TD-28 closure: the wave check passes quickly, but `run resume`'s own host re-verification (the second,
    trusted verifier: preparation, replay and command together) sleeps past `--verify-seconds`. The drive
    errors `verification_timeout` in bounded time, nothing is integrated, the journal keeps the wave open,
    and the stale worktree receipt is never trusted (none is written)."""
    # The first checker (the wave check) runs the verifier directly; the second runs it inside lcb's own
    # isolated namespace, where the allowlisted environment sets PYTEST_ADDOPTS empty. The verifier sleeps
    # only there, so the first check passes quickly and only the second, trusted verification wedges.
    slow_second = [
        sys.executable, "-c",
        "import os, pathlib, time\n"
        "if os.environ.get('PYTEST_ADDOPTS') == '':\n"
        "    time.sleep(120)\n"
        "assert pathlib.Path('value').read_text() == 'one'\n",
    ]
    plan_path = tmp_path / "plan2.json"
    plan2 = driven_plan()
    plan2["tasks"][0]["verify"] = slow_second
    plan_path.write_text(json.dumps(plan2))
    repo2 = repo_with(tmp_path, name="repo2")
    cli(repo2, "run", "start", "--plan", plan_path)
    worker_body = (
        "from pathlib import Path\n"
        "sys.stdin.read()\n"
        "Path('value').write_text('one')\n"
        "subprocess.run(['git', 'add', '-A'], check=True)\n"
        "subprocess.run(['git', 'commit', '-qm', 'w\\n\\nLCB-Wave: ' + os.environ['LCB_WAVE_TOKEN']], check=True)\n"
    )
    bins2 = fake_worker(tmp_path, worker_body)
    env2 = {**os.environ, "PATH": f"{bins2}:{os.environ['PATH']}"}
    # The verifier above sleeps only inside the trusted namespace, where the allowlisted environment sets
    # PYTEST_ADDOPTS empty; drop any ambient PYTEST_ADDOPTS from this fixture's own drive subprocess so the
    # ordinary first check (which inherits this environment) cannot see that empty value and sleep too. The
    # trusted second verifier still supplies its real allowlisted empty value.
    env2.pop("PYTEST_ADDOPTS", None)
    # The budget must clear the first check's own cost — the whole `lcb.py verify` CLI child (policy read,
    # tree hash, receipt), several seconds even for a no-op verifier — with headroom for a loaded host or a
    # tracing gate, while the second verifier's 120 s sleep still forces a genuine timeout well inside it.
    started = time.monotonic()
    out = cli(repo2, "run", "drive", "--wait-seconds", "60", "--verify-seconds", "30", rc=4, env=env2)
    elapsed = time.monotonic() - started
    assert elapsed < 90, "the drive returned in bounded time"
    # The drive's answer is the typed error envelope (no `run` payload): the durable state proves the rest.
    assert out["code"] == "verification_timeout", out
    diagnostic = out["details"]["timeout"]
    assert diagnostic["timed_out"] is True and diagnostic["passed"] is False, diagnostic
    assert diagnostic["cmd"] == slow_second and "exit_code" not in diagnostic, diagnostic
    assert "tree_hash" not in diagnostic and "post_tree_hash" not in diagnostic, diagnostic
    # Stock `run status` reads the journal: the wave is the expected recoverable one — still running, not a
    # published completion — so rc 0 with next.action=integrate, nothing integrated, base unchanged.
    status = cli(repo2, "run", "status", rc=0)
    assert status["status"] == "running" and status["next"]["action"] == "integrate", status
    assert status["run"]["completed"] == {} and status["run"]["integrated_sha"] == status["run"]["base_sha"], status
    # The first checker ran the real `verify` command, so a genuine ordinary receipt exists on disk. The
    # second verifier's timeout must not have replaced it with a typed one (or a new passing one): the file
    # is still that ordinary receipt, and even with its prior pass nothing integrated.
    receipt_path = repo2 / ".lcb" / "verify_receipt.json"
    assert receipt_path.exists(), "the first checker's receipt is on disk"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["cmd"] == slow_second and receipt["passed"] is True, receipt
    assert isinstance(receipt["exit_code"], int) and receipt["exit_code"] == 0, receipt
    assert "timed_out" not in receipt and "verify_budget_seconds" not in receipt, receipt


def test_a_driven_verifier_over_budget_blocks_the_attempt_and_releases_the_lock(tmp_path):
    """Two separately controlled observations of one coordinator rule, so neither depends on racing a short
    verify deadline against CLI startup.

    1. The wave verifier sleeps past `--verify-seconds` (a genuinely timed-out short run): the attempt is
       blocked as `verification_timeout` (not `verification_failed`, no error identity, nothing integrated),
       the drive returns in bounded time and the lock is demonstrably free again — checked after the timeout,
       through the stock CLI, and independently through a nonblocking OS flock on the coordinator's own lock
       file.
    2. A real cooperative verifier writes a ready marker and blocks on a test-controlled release marker
       (only a generous watchdog deadline above it). While that handshake holds — the first driver is
       provably live — a real second `run drive` gets exactly the typed `coordinator_busy`. After the
       release the first driver completes its normal terminal state and its lock is reacquirable."""
    repo = repo_with(tmp_path)
    bins = fake_worker(
        tmp_path,
        "from pathlib import Path\n"
        "sys.stdin.read()\n"
        "Path('value').write_text('one')\n"
        "subprocess.run(['git', 'add', '-A'], check=True)\n"
        "subprocess.run(['git', 'commit', '-qm', 'w\\n\\nLCB-Wave: ' + os.environ['LCB_WAVE_TOKEN']], check=True)\n",
    )
    env = {**os.environ, "PATH": f"{bins}:{os.environ['PATH']}"}

    # --- Observation 1: a genuinely timed-out short verify run, lock availability checked afterwards ----
    sleeping = [sys.executable, "-c", "import time; time.sleep(120)"]
    plan = driven_plan()
    plan["tasks"][0]["verify"] = sleeping
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))
    cli(repo, "run", "start", "--plan", path)
    started = time.monotonic()
    out = cli(repo, "run", "drive", "--wait-seconds", "30", "--verify-seconds", "2", rc=4, env=env)
    assert time.monotonic() - started < 60, "the drive returned in bounded time"
    assert out["reason"] == "verification_timeout", out
    attempt = out["run"]["claim"]["attempts"][-1]
    assert attempt["status"] == "blocked" and attempt["reason"] == "verification_timeout", attempt
    verification = attempt["verification"]
    assert verification["timed_out"] is True and verification["passed"] is False, verification
    assert verification["cmd"] == sleeping and verification["exit_code"] is None, verification
    assert "error_hash" not in attempt, "a timeout is not a failure identity"
    assert out["run"]["completed"] == {} and out["run"]["integrated_sha"] == out["run"]["base_sha"], out
    status = cli(repo, "run", "status", rc=4)
    assert status["run"]["completed"] == {}, "the sleeping verifier never proved anything"
    # The first driver has fully returned, so its lock must be free: a real second CLI call acquires it
    # (not `coordinator_busy`) and independently a nonblocking flock on the coordinator's own lock file
    # (the common git directory the stock code flocks) succeeds. No near-deadline race is involved.
    second = cli(repo, "run", "drive", "--wait-seconds", "5", "--verify-seconds", "2", rc=4, env=env)
    assert second.get("code") != "coordinator_busy", second
    import fcntl
    common_dir = Path(git_run(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
    lock_fd = os.open(common_dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises BlockingIOError if still held
    finally:
        os.close(lock_fd)

    # --- Observation 2: a cooperative verifier holds the lock while provably live, then fails ----------
    repo2 = repo_with(tmp_path, name="repo2")
    ready = tmp_path / "cooperative-verifier-ready"
    release = tmp_path / "cooperative-verifier-release"
    cooperative = [
        sys.executable, "-c",
        "import pathlib, sys, time\n"
        "pathlib.Path(" + repr(str(ready)) + ").write_text('x')\n"
        "while not pathlib.Path(" + repr(str(release)) + ").exists():\n"
        "    time.sleep(0.05)\n"
        "sys.exit(7)\n",
    ]
    plan2 = driven_plan(max_attempts=1)  # one attempt: the run stops after this verifier's verdict
    plan2["tasks"][0]["verify"] = cooperative
    plan2_path = tmp_path / "plan2.json"
    plan2_path.write_text(json.dumps(plan2))
    cli(repo2, "run", "start", "--plan", plan2_path)
    with subprocess.Popen(
        [sys.executable, str(REPO_ROOT / "scripts/lcb.py"), "--repo", str(repo2), "run", "drive",
         "--wait-seconds", "180", "--verify-seconds", "120"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
    ) as first_driver:
        # Only a generous safety watchdog (startup plus normal work); the verifier itself blocks on the
        # test-controlled release marker, so no short deadline can race normal CLI startup.
        deadline = time.monotonic() + 120
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert ready.exists(), "the cooperative verifier started (its ready marker exists)"
        try:
            # Real lock contention through the regular CLI while the first driver is provably live.
            busy = cli(repo2, "run", "drive", "--wait-seconds", "1", rc=4, env=env)
            assert busy["code"] == "coordinator_busy", busy
        finally:
            release.write_text("x")  # always release the cooperative verifier
        first_out, _first_err = first_driver.communicate(timeout=150)  # generous: only finishing remains
    # One explicit normal terminal state: the ordinary verification_failed of the released verifier's
    # exit code 7 — no timeout, no error misclassification, nothing integrated.
    first = json.loads(first_out)
    assert first["ok"] is False and first["reason"] == "host_budget_exhausted", first
    first_attempt = first["run"]["claim"]["attempts"][-1]
    assert first_attempt["status"] == "failed" and first_attempt["reason"] == "verification_failed", first_attempt
    verification = first_attempt["verification"]
    assert verification["exit_code"] == 7 and verification["passed"] is False, verification
    assert verification.get("timed_out") is not True, verification
    assert first["run"]["completed"] == {} and first["run"]["integrated_sha"] == first["run"]["base_sha"], first
    assert len(first["run"]["claim"]["attempts"]) == 1, first
    status2 = cli(repo2, "run", "status", rc=4)
    assert status2["reason"] == "host_budget_exhausted" and status2["run"]["completed"] == {}, status2
    # Its lock is free again: a real second CLI call acquires it (never `coordinator_busy`) and reads back
    # the same durable failed state without redoing anything.
    third = cli(repo2, "run", "drive", "--wait-seconds", "5", rc=4, env=env)
    assert third.get("code") != "coordinator_busy", third
    assert third["reason"] == "host_budget_exhausted", third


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


STORE = "import json\n\ndef load(path):\n    return json.loads(path.read_text()) if path.exists() else []\n\n" \
        "def save(path, rows):\n    path.write_text(json.dumps(rows))\n"


def check_candidates(repo, monkeypatch, texts, readonly=()):
    """Each reply through the coordinator's hosted-build `check_candidate` step, with the public test failing (its
    diagnostic carries a new timing each run, as unittest's does). Returns the attempts."""
    runs = iter(range(1000))
    monkeypatch.setattr(build, "contract_at", lambda root, sha: {})
    monkeypatch.setattr(build, "public_test", lambda root, sha: {"output": {
        "tests": 1, "errors": 0, "failures": 1, "diagnostic": f"FAIL\nRan 1 test in 0.{next(runs):03d}s"}})
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    task = {"id": "persist", "prompt": "p", "verify": VERIFY, "depends_on": [], "readonly_paths": list(readonly)}
    attempts = []
    for text in texts:
        attempt = {"status": "answered", "session": "s", "message": "m", "prompt": "p", "text": text}
        state = {"base_sha": head, "integrated_sha": head, "plan": {"mode": "build", "tasks": [task]},
                 "claim": {"task": "persist", "token": "a" * 32, "attempts": [*attempts, attempt]}}
        coordinator._check_candidate(repo, state, "persist")
        attempts.append(attempt)
    return attempts


def test_hosted_build_candidates_stall_only_when_one_candidate_repeats(tmp_path, monkeypatch):
    repo = repo_with(tmp_path)
    one = "```python\n" + STORE + "```"
    other = "```python\n" + STORE + "# another candidate\n```"
    same = check_candidates(repo, monkeypatch, [one, one])
    assert [a["reason"] for a in same] == ["public_test_failed"] * 2
    assert same[0]["verification"]["diagnostic"] != same[1]["verification"]["diagnostic"]
    assert driver_adapters.stalled(same, 2)
    differ = check_candidates(repo, monkeypatch, [one, other])
    assert [a["reason"] for a in differ] == ["public_test_failed"] * 2
    assert not driver_adapters.stalled(differ, 2)
    assert differ[0]["error_hash"] == same[0]["error_hash"]  # one candidate, one identity
    # A reply that delivers no source: the reply is the identity.
    assert driver_adapters.stalled(check_candidates(repo, monkeypatch, ["no source", "no source"]), 2)
    invalid = check_candidates(repo, monkeypatch, ["no source", "still none"])
    assert [a["reason"] for a in invalid] == ["invalid_source_reply"] * 2
    assert not driver_adapters.stalled(invalid, 2)
    # Different outcomes of one tree differ too.
    assert driver_adapters.candidate_hash({"reason": "public_test_failed", "verification": {"tests": 1}}, "t") != \
        driver_adapters.candidate_hash({"reason": "public_test_failed", "verification": {"tests": 2}}, "t")


def test_hosted_build_candidate_touching_readonly_paths_is_refused_before_its_public_test(tmp_path, monkeypatch):
    repo = repo_with(tmp_path)
    tested = []
    monkeypatch.setattr(build, "public_test", lambda root, sha: tested.append(sha))
    monkeypatch.setattr(build, "contract_at", lambda root, sha: {})
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    task = {"id": "persist", "prompt": "p", "verify": VERIFY, "depends_on": [], "readonly_paths": ["storage.py"]}
    attempt = {"status": "answered", "session": "s", "message": "m", "prompt": "p", "text": "```python\n" + STORE + "```"}
    state = {"base_sha": head, "integrated_sha": head, "plan": {"mode": "build", "tasks": [task]},
             "claim": {"task": "persist", "token": "a" * 32, "attempts": [attempt]}}
    with pytest.raises(LcbError) as exc:
        coordinator._check_candidate(repo, state, "persist")
    assert exc.value.code == "readonly_path_modified" and exc.value.details == {"task": "persist", "paths": ["storage.py"]}
    assert tested == [] and attempt["status"] == "answered" and "candidate" not in state["claim"]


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


def test_worker_sees_the_prompt_on_stdin_and_only_the_guard_configuration_among_lcb_variables(tmp_path, monkeypatch):
    guard_config = {"LCB_REQUIRE_SCOPE": "1", "LCB_ROOT": "/opt/lcb", "LCB_BIN": "lcb"}
    # The operator's external-write allow-list is for their own session; the untrusted worker must not inherit it.
    for key, value in {**guard_config, "LCB_ALLOW_EXTERNAL_WRITE_PATHS": "/opt/x", "LCB_SECRET": "s",
                       "LCB_TEST_HOOKS": "1", "LCB_CRASH_AT": "x", "LCB_WAVE_TASK": "ambient",
                       "GIT_DIR": "/elsewhere", "U6_KEEP": "kept"}.items():
        monkeypatch.setenv(key, value)
    body = (
        "print(json.dumps({'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'cwd': os.getcwd(), "
        "'keep': os.environ.get('U6_KEEP'), "
        "'vars': {k: v for k, v in os.environ.items() if k.startswith(('LCB_', 'GIT_'))}}))\n"
    )
    outcome, data = drive_once(monkeypatch, tmp_path, body, prompt="SECRET-PROMPT")
    seen = json.loads(data["text"])
    assert outcome == "answered" and data["exit_code"] == 0
    assert seen["argv"] == [] and seen["stdin"] == "SECRET-PROMPT" and seen["cwd"] == str(tmp_path)
    assert seen["vars"] == {**guard_config, "LCB_WAVE_BASE": "base", "LCB_WAVE_TOKEN": "tok"}
    assert "LCB_ALLOW_EXTERNAL_WRITE_PATHS" not in seen["vars"]
    assert seen["keep"] == "kept"


def test_worker_env_refuses_any_other_wave_variable():
    with pytest.raises(ValueError):
        driver_adapters.worker_env({"LCB_REQUIRE_SCOPE": "0"})


def test_a_large_unread_prompt_and_a_flood_of_output_do_not_block(tmp_path, monkeypatch):
    body = "sys.stdout.write('x' * 3_000_000)\nsys.stdout.write('END')\n"
    started = time.monotonic()
    outcome, data = drive_once(monkeypatch, tmp_path, body, prompt="p" * 2_000_000, seconds=30)
    assert outcome == "answered" and time.monotonic() - started < 25
    assert len(data["text"]) <= 2000 and data["text"].endswith("END")


def _started(monkeypatch, tmp_path, body, prompt="p"):
    bins = fake_worker(tmp_path, body)
    monkeypatch.setenv("PATH", f"{bins}:{os.environ['PATH']}")
    worker = driver_adapters.for_plan(driven_plan())
    worker.start(tmp_path, {"prompt": prompt}, {})
    return worker


def test_a_chatty_worker_leaves_no_growing_file_and_lcb_keeps_a_bounded_tail(tmp_path, monkeypatch):
    # 5 MB through the worker's stdout; the worker then reports what its stdout is and how big it has grown.
    body = (
        "import stat\n"
        "for _ in range(80):\n    sys.stdout.write('x' * 65536)\n"
        "sys.stdout.flush()\n"
        "st = os.fstat(1)\n"
        "sys.stdout.write(json.dumps({'regular': stat.S_ISREG(st.st_mode), 'size': st.st_size}))\n"
    )
    created = []
    real = tempfile.TemporaryFile

    def recording(*args, **kwargs):
        created.append(real(*args, **kwargs))
        return created[-1]

    monkeypatch.setattr(driver_adapters.tempfile, "TemporaryFile", recording)
    worker = _started(monkeypatch, tmp_path, body)
    try:
        tracemalloc.start()
        try:
            outcome, data = worker.poll(time.monotonic() + 30)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    finally:
        worker.cancel()
    report = json.loads(data["text"][data["text"].rindex("{"):])
    assert outcome == "answered" and data["exit_code"] == 0
    assert report["regular"] is False and report["size"] <= 65536, report
    # Only the prompt was a temporary file, and it is closed: nothing lcb holds grows with the output.
    assert len(created) == 1 and created[0].closed, created
    assert peak < 1_000_000, peak


def test_the_tail_is_the_last_output_bytes_decoded_as_before(tmp_path, monkeypatch):
    # Numbered lines with a multibyte character, so the 2,000-byte cut lands inside one; stderr comes first.
    body = (
        "sys.stderr.write('E' * 100)\nsys.stderr.flush()\n"
        "sys.stdout.write(''.join(f'{i:07d} \\u00e9\\u20ac\\n' for i in range(400_000)) + 'END1234')\n"
    )
    full = b"E" * 100 + "".join(f"{i:07d} \u00e9\u20ac\n" for i in range(400_000)).encode("utf-8") + b"END1234"
    assert len(full) > 5_000_000 and full[-driver_adapters._OUTPUT_TAIL] & 0xC0 == 0x80  # a continuation byte
    outcome, data = drive_once(monkeypatch, tmp_path, body, seconds=30)
    tail = full[-driver_adapters._OUTPUT_TAIL:]
    assert outcome == "answered" and data["text"] == tail.decode("utf-8", "replace")
    assert data["text"].startswith("\ufffd")  # the cut split a character, replaced as before

    small = "sys.stderr.write('err\\n')\nsys.stderr.flush()\nsys.stdout.write('ok \\u00e9')\n"
    assert drive_once(monkeypatch, tmp_path, small)[1]["text"] == "err\nok \u00e9"
    assert drive_once(monkeypatch, tmp_path, "pass\n")[1]["text"] == ""


def test_a_worker_writing_past_the_pipe_buffer_without_reading_stdin_finishes(tmp_path, monkeypatch):
    body = (
        "for _ in range(64):\n    os.write(1, b'o' * 16384)\n    os.write(2, b'e' * 16384)\n"
        "os.write(1, b'DONE')\n"
    )
    worker = _started(monkeypatch, tmp_path, body, prompt="p" * 1_000_000)
    try:
        time.sleep(0.5)  # the worker blocks on the full pipe until poll drains it
        started = time.monotonic()
        outcome, data = worker.poll(time.monotonic() + 20)
    finally:
        worker.cancel()
    assert outcome == "answered" and data["exit_code"] == 0 and time.monotonic() - started < 15
    assert data["text"].endswith("DONE") and len(data["text"]) == driver_adapters._OUTPUT_TAIL


CHATTY = "while True:\n    os.write(1, b'z' * 65536)\n"


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")
def test_the_deadline_kills_a_chatty_worker_and_closes_its_pipe(tmp_path, monkeypatch):
    threads = threading.active_count()
    worker = _started(monkeypatch, tmp_path, CHATTY)
    pid = worker.proc.pid
    try:
        started = time.monotonic()
        outcome, data = worker.poll(time.monotonic() + 1.5)
        elapsed = time.monotonic() - started
    finally:
        worker.cancel()
    assert (outcome, data) == ("pending", {"reason": "wait_timeout"}) and elapsed < 10
    assert worker.proc.returncode is not None and _gone(pid)
    assert worker.proc.stdout is None or worker.proc.stdout.closed
    assert threading.active_count() == threads


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")
def test_cancel_kills_a_chatty_worker_that_was_never_polled(tmp_path, monkeypatch):
    threads = threading.active_count()
    worker = _started(monkeypatch, tmp_path, CHATTY)
    pid = worker.proc.pid
    time.sleep(0.3)
    started = time.monotonic()
    worker.cancel()
    assert time.monotonic() - started < 10 and worker.proc.returncode is not None
    assert (worker.proc.stdout is None or worker.proc.stdout.closed) and _gone(pid)
    assert threading.active_count() == threads
    worker.cancel()  # a second cancel is harmless


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")
def test_a_chatty_process_that_left_the_group_does_not_hold_poll(tmp_path, monkeypatch):
    pidfile = tmp_path / "escaped.pid"
    body = (
        f"child = subprocess.Popen([sys.executable, '-c', {CHATTY!r}.replace('while True:\\n', "
        "'import os\\nwhile True:\\n')], start_new_session=True)\n"
        f"open({str(pidfile)!r}, 'w').write(str(child.pid))\n"
        "os.write(1, b'LAST')\n"
    )
    try:
        started = time.monotonic()
        outcome, data = drive_once(monkeypatch, tmp_path, body)
        assert outcome == "answered" and data["exit_code"] == 0 and time.monotonic() - started < 10
        assert len(data["text"]) <= driver_adapters._OUTPUT_TAIL
    finally:
        if pidfile.exists():
            try:
                os.kill(int(pidfile.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass
            assert _gone(int(pidfile.read_text()))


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


# --- a host process holding descriptors above FD_SETSIZE ------------------------------------------------------
# `select.select` refuses any descriptor >= FD_SETSIZE (1024) with ValueError; a host that inherited or opened many
# descriptors gets its worker pipe numbered above it (2ebbc92: `run drive` went from 0 / accepted to 1 /
# internal_error with 1,024 inherited descriptors).

FD_SETSIZE = 1024
FD_LIMIT = 4096  # the soft RLIMIT_NOFILE these tests need


def _fd_open(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return False
    return True


def _fd_count() -> int:
    return len(os.listdir("/proc/self/fd"))


def _skip_unless_fd_limit_can_reach(resource) -> tuple[int, int]:
    """The current RLIMIT_NOFILE; skip when its hard limit is below `FD_LIMIT`."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and hard < FD_LIMIT:
        pytest.skip(f"RLIMIT_NOFILE hard limit {hard} < {FD_LIMIT}: cannot hold descriptors above {FD_SETSIZE}")
    return soft, hard


def _raise_fd_limit(resource) -> tuple[int, int]:
    """Raise the soft RLIMIT_NOFILE to at least `FD_LIMIT` (skip when the hard limit is lower); the old limits."""
    soft, hard = _skip_unless_fd_limit_can_reach(resource)
    if soft != resource.RLIM_INFINITY and soft < FD_LIMIT:
        resource.setrlimit(resource.RLIMIT_NOFILE, (FD_LIMIT, hard))
    return soft, hard


@contextlib.contextmanager
def _fds_above_fd_setsize():
    """Hold every free descriptor below FD_SETSIZE and one at >= 1100, so the next pipe this process opens is
    numbered >= 1024; everything is closed and the old limit restored afterwards."""
    resource = pytest.importorskip("resource")
    limits = _raise_fd_limit(resource)
    held = []
    try:
        while not held or held[-1] < FD_SETSIZE - 1:  # os.open returns the lowest free descriptor
            held.append(os.open(os.devnull, os.O_RDONLY))
        high = next(fd for fd in range(1100, FD_LIMIT) if not _fd_open(fd))
        held.append(os.dup2(held[0], high, inheritable=False))
        assert all(_fd_open(fd) for fd in range(FD_SETSIZE)) and _fd_open(high) and high >= 1100
        yield held
    finally:
        for fd in held:
            os.close(fd)
        resource.setrlimit(resource.RLIMIT_NOFILE, limits)


# The worker sleeps first, so `poll` waits on its pipe (the selector, not only the post-exit drain), then writes
# about 6 MB in 32 KiB pieces and ends on stderr.
CHATTY_THEN_EXIT = (
    "time.sleep(0.3)\n"
    "for i in range(200):\n    os.write(1, bytes([97 + i % 26]) * 32768)\n    time.sleep(0.001)\n"
    "os.write(2, b'TAIL-END')\n"
)
CHATTY_TAIL = (bytes([97 + 199 % 26]) * 32768 + b"TAIL-END")[-driver_adapters._OUTPUT_TAIL:].decode()


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="reads /proc")
def test_a_chatty_worker_whose_pipe_is_numbered_above_fd_setsize_finishes_with_its_tail(tmp_path, monkeypatch):
    with _fds_above_fd_setsize():
        worker = _started(monkeypatch, tmp_path, CHATTY_THEN_EXIT)
        try:
            pipe = worker.proc.stdout.fileno()
            started = time.monotonic()
            outcome, data = worker.poll(time.monotonic() + 30)  # 2ebbc92: ValueError, filedescriptor out of range
            elapsed = time.monotonic() - started
        finally:
            worker.cancel()
    assert pipe >= FD_SETSIZE, pipe
    assert outcome == "answered" and data["exit_code"] == 0 and elapsed < 25
    assert data["text"] == CHATTY_TAIL and len(data["text"]) == driver_adapters._OUTPUT_TAIL
    assert worker.proc.stdout.closed and getattr(worker, "_selector", None) is None


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads /proc")
def test_the_deadline_and_cancel_kill_a_chatty_worker_whose_pipe_is_above_fd_setsize(tmp_path, monkeypatch):
    with _fds_above_fd_setsize():
        worker = _started(monkeypatch, tmp_path, CHATTY)
        pid, pipe = worker.proc.pid, worker.proc.stdout.fileno()
        try:
            started = time.monotonic()
            outcome, data = worker.poll(time.monotonic() + 1.5)
            elapsed = time.monotonic() - started
        finally:
            worker.cancel()
        assert pipe >= FD_SETSIZE, pipe
        assert (outcome, data) == ("pending", {"reason": "wait_timeout"}) and elapsed < 10
        assert worker.proc.returncode is not None and _gone(pid) and worker.proc.stdout.closed

        unpolled = _started(monkeypatch, tmp_path, CHATTY)
        time.sleep(0.3)
        unpolled.cancel()
        assert unpolled.proc.returncode is not None and unpolled.proc.stdout.closed and _gone(unpolled.proc.pid)


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="reads /proc")
def test_complete_cancelled_and_failed_workers_leak_no_descriptor(tmp_path, monkeypatch):
    bins = fake_worker(tmp_path, CHATTY_THEN_EXIT.replace("range(200)", "range(20)"))
    monkeypatch.setenv("PATH", f"{bins}:{os.environ['PATH']}")
    before = _fd_count()
    for _ in range(10):  # complete
        worker = driver_adapters.for_plan(driven_plan())
        worker.start(tmp_path, {"prompt": "p"}, {})
        try:
            assert worker.poll(time.monotonic() + 30)[0] == "answered"
        finally:
            worker.cancel()
    for n in range(10):  # cancelled: half at the deadline, half never polled
        worker = driver_adapters.for_plan(driven_plan())
        worker.start(tmp_path, {"prompt": "p"}, {})
        try:
            if n % 2:
                assert worker.poll(time.monotonic() + 0.1)[0] == "pending"
        finally:
            worker.cancel()
        assert worker.proc.returncode is not None and _gone(worker.proc.pid)
    for _ in range(3):  # poll raised: the caller's cancel still releases everything
        worker = driver_adapters.for_plan(driven_plan())
        worker.start(tmp_path, {"prompt": "p"}, {})
        monkeypatch.setattr(worker, "_exited", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        with pytest.raises(RuntimeError):
            try:
                worker.poll(time.monotonic() + 30)
            finally:
                worker.cancel()
        assert worker.proc.returncode is not None
    assert _fd_count() == before


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="reads /proc")
def test_a_start_whose_selector_cannot_open_kills_the_worker_and_leaks_nothing(tmp_path, monkeypatch):
    pidfile = tmp_path / "started.pid"
    bins = fake_worker(tmp_path, f"open({str(pidfile)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n")
    monkeypatch.setenv("PATH", f"{bins}:{os.environ['PATH']}")

    def no_selector():
        raise OSError(24, "Too many open files")

    monkeypatch.setattr(driver_adapters.selectors, "DefaultSelector", no_selector)
    before = _fd_count()
    worker = driver_adapters.for_plan(driven_plan())
    with pytest.raises(OSError):
        worker.start(tmp_path, {"prompt": "p"}, {})
    assert worker.proc.returncode is not None and worker.proc.stdout.closed and _fd_count() == before
    worker.cancel()  # the caller's own cancel stays harmless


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


def test_a_driven_wave_whose_head_moves_after_a_passing_verification_names_the_move(tmp_path, monkeypatch):
    """CU-06/L176: the drive's host_verification_failed for a receipt that passed while HEAD moved must
    say the command passed and what moved (the old text claimed it 'did not pass for this commit')."""
    repo = repo_with(tmp_path)
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(driven_plan()))
    cli(repo, "run", "start", "--plan", path)
    bins = fake_worker(
        tmp_path,
        "from pathlib import Path\nsys.stdin.read()\nPath('value').write_text('one')\n"
        "subprocess.run(['git', 'add', '-A'], check=True)\n"
        "subprocess.run(['git', 'commit', '-qm', 'w\\n\\nLCB-Wave: ' + os.environ['LCB_WAVE_TOKEN']], check=True)\n",
    )
    monkeypatch.setenv("PATH", f"{bins}:{os.environ['PATH']}")

    def stale_receipt(root, run_id, task, attempt, head, lock_fd, verify_timeout=None):
        parent = git_run(root, "rev-parse", "HEAD~1").stdout.strip()  # where HEAD was before the wave
        tree = git_run(root, "rev-parse", f"{parent}^{{tree}}").stdout.strip()
        return {"cmd": task["verify"], "passed": True, "exit_code": 0, "tests_executed": 1,
                "head_sha": parent, "tree_hash": tree, "pre_tree_hash": tree, "tree_mutated": False,
                "cwd": str(root)}

    monkeypatch.setattr(coordinator, "_verify_wave", stale_receipt)
    with pytest.raises(LcbError) as exc:
        coordinator.drive(SimpleNamespace(repo=str(repo), id="default", wait_seconds=60,
                                          verify_seconds=verify_budget.DEFAULT_VERIFY_SECONDS))
    err = exc.value
    assert (err.code, err.exit_code) == ("host_verification_failed", 3), err
    assert "it passed" in str(err) and "did not pass" not in str(err), str(err)
    assert "HEAD" in str(err), str(err)
    assert err.details["host_receipt"]["passed"] is True, err
    status = cli(repo, "run", "status")
    assert status["run"]["completed"] == {} and status["next"]["action"] == "verify", status


# Fill every descriptor below FD_SETSIZE (inheritable), then exec lcb: it starts holding 1,024 inherited descriptors.
INHERIT_FDS_THEN_EXEC = (
    "import os, resource, sys\n"
    "soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)\n"
    "resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, int(sys.argv[1])) if soft != resource.RLIM_INFINITY "
    "else soft, hard))\n"
    "fd = -1\n"
    "while fd < int(sys.argv[2]) - 1:\n"
    "    fd = os.open(os.devnull, os.O_RDONLY)\n    os.set_inheritable(fd, True)\n"
    "os.execv(sys.executable, [sys.executable, *sys.argv[3:]])\n"
)


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="reads /proc")
@pytest.mark.skipif(not _bwrap_works(), reason="host verification needs `bwrap` with user namespaces")
def test_run_drive_integrates_a_chatty_wave_when_lcb_inherited_1024_descriptors(tmp_path):
    resource = pytest.importorskip("resource")
    _skip_unless_fd_limit_can_reach(resource)  # the wrapper raises its own soft limit
    repo = repo_with(tmp_path)
    (repo / ".gitignore").write_text(".lcb/\n")
    git_run(repo, "add", ".gitignore")
    git_run(repo, "commit", "-qm", "ignore")
    report = tmp_path / "worker-fds.json"
    bins = fake_worker(
        tmp_path,
        "from pathlib import Path\nsys.stdin.read()\n"
        + CHATTY_THEN_EXIT
        + "Path('value').write_text('one')\n"
        "subprocess.run(['git', 'add', 'value'], check=True)\n"
        "subprocess.run(['git', 'commit', '-qm', 'w\\n\\nLCB-Wave: ' + os.environ['LCB_WAVE_TOKEN']], check=True)\n"
        f"Path({str(report)!r}).write_text(json.dumps(sorted(map(int, os.listdir('/proc/self/fd')))))\n",
    )
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(driven_plan()))
    cli(repo, "run", "start", "--plan", path)
    env = {**os.environ, "PATH": f"{bins}:{os.environ['PATH']}"}
    p = subprocess.run(
        [sys.executable, "-c", INHERIT_FDS_THEN_EXEC, str(FD_LIMIT), str(FD_SETSIZE),
         str(REPO_ROOT / "scripts/lcb.py"), "--repo", str(repo), "run", "drive", "--wait-seconds", "60"],
        capture_output=True, text=True, timeout=120, env=env,
    )
    out = json.loads(p.stdout)  # 2ebbc92: rc 1, internal_error (ValueError from select)
    assert (p.returncode, out.get("status")) == (0, "accepted"), (p.returncode, out, p.stderr[-2000:])
    assert out["run"]["completed"]["w1"]["worker"] == "claude-cli"
    assert out["run"]["integrated_sha"] == git_run(repo, "rev-parse", "HEAD").stdout.strip()
    # The worker itself inherited none of lcb's 1,024 descriptors (its pipe's read end above FD_SETSIZE included).
    assert max(json.loads(report.read_text())) < 64

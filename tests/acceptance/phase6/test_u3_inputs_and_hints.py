"""P6.U3: commands that leave the sandbox read their inputs safely and name themselves. See docs/specs/phase-6.md.

The `journal_denied` namespace cases skip, with a reason, only where `unshare -rm` cannot run.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import uuid
from pathlib import Path

import p6_helpers as h
import pytest

import lcb
from lib import build, coordinator, run, sandbox

LIMIT = 1 << 20
VERIFY = [h.PY, "-c", "from pathlib import Path; assert Path('value').read_text() == 'one'"]


def _run_lcb(cwd: Path, *argv: str, timeout: float = 20) -> subprocess.CompletedProcess[str] | None:
    """lcb with bubblewrap hidden (as `p6_helpers.project_cli`); None when it did not finish (it blocked)."""
    bins = cwd / "git-only-bin"
    bins.mkdir(exist_ok=True)
    if not (bins / "git").exists():
        (bins / "git").symlink_to("/usr/bin/git" if os.path.exists("/usr/bin/git") else "/bin/git")
    (cwd / "home").mkdir(exist_ok=True)
    driver = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import lcb; from lib import git_ops; "
              "git_ops.SYSTEM_BIN_PATH = sys.argv.pop(1); sys.exit(lcb.main(sys.argv[1:]))")
    try:
        return subprocess.run([h.PY, "-B", "-c", driver, str(h.LCB.parent), str(bins), *argv], cwd=cwd,
                              env=h.clean_env(cwd / "home"), capture_output=True, text=True, timeout=timeout,
                              check=False)
    except subprocess.TimeoutExpired:
        return None


def _argument_files(tmp_path: Path, valid: bytes, padded: bytes, marker: str) -> dict[str, Path]:
    """Every kind of argument file lcb must refuse, each holding `marker` where it holds anything."""
    d = tmp_path / "inputs"
    d.mkdir()
    real = d / "real.json"
    real.write_bytes(valid)
    twin = d / "twin.json"
    twin.write_bytes(valid)
    cases = {
        "oversized": d / "big.json",
        "symlink": d / "link.json",
        "fifo": d / "plan.fifo",
        "device": Path(os.devnull),
        "directory": d / "plan.d",
        "hard link": d / "hardlink.json",
        "not UTF-8": d / "latin.json",
        "not JSON": d / "secret.txt",
    }
    cases["oversized"].write_bytes(padded + b" ")
    assert cases["oversized"].stat().st_size == LIMIT + 1
    cases["symlink"].symlink_to(real)
    os.mkfifo(cases["fifo"])
    cases["directory"].mkdir()
    os.link(twin, cases["hard link"])
    cases["not UTF-8"].write_bytes(marker.encode() + b"\xfe\n")
    cases["not JSON"].write_text(f"{marker}\n", encoding="utf-8")
    return cases


def _assert_refused(proc: subprocess.CompletedProcess[str] | None, name: str, path: Path, code: str,
                    marker: str) -> None:
    assert proc is not None, f"{name}: lcb blocked on the file"
    assert proc.returncode == 2, (name, proc.stdout, proc.stderr)
    out = json.loads(proc.stdout)
    assert out["code"] == code, (name, out)
    assert str(path) in out["error"], f"{name}: the error does not name the path: {out['error']}"
    assert marker not in proc.stdout + proc.stderr, f"{name}: the error echoes the file"
    assert "0xfe" not in proc.stdout + proc.stderr and "\\xfe" not in proc.stdout, f"{name}: a byte is echoed"
    assert "Traceback" not in proc.stderr, (name, proc.stderr)


# Argument files: `run start --plan`.


def test_run_start_reads_only_a_regular_plan_of_at_most_1_mib(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    marker = f"SECRET-{uuid.uuid4().hex}"
    valid = json.dumps({**h.PLAN, "goal": f"{marker} two modules"}).encode()
    padded = valid + b" " * (LIMIT - len(valid))
    cases = _argument_files(tmp_path, valid, padded, marker)

    for name, path in cases.items():
        proc = _run_lcb(tmp_path, "--repo", str(repo), "run", "start", "--plan", str(path))
        _assert_refused(proc, name, path, "invalid_run_plan", marker)
        assert h.git(repo, "for-each-ref", "refs/worktree/lcb-runs").stdout == "", name

    exact = tmp_path / "exact.json"
    exact.write_bytes(padded)
    assert exact.stat().st_size == LIMIT
    rc, out = h.lcb(repo, "run", "start", "--plan", str(exact))  # a regular file of exactly 1 MiB is read
    assert rc == 0 and out["event"] == "started", out


def test_plan_validation_errors_keep_naming_what_they_name(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    plan = h.run_plan_file(tmp_path / "plan.json", tasks=[{"id": "only-task", "verify": []}])
    rc, out = h.lcb(repo, "run", "start", "--plan", str(plan))
    assert rc == 2 and out["code"] == "invalid_run_plan", out
    assert "only-task" in out["error"], out


# Argument files: `project ... --brief`.


@pytest.mark.parametrize("command", ["init", "check", "accept", "build"])
def test_project_reads_only_a_regular_brief_of_at_most_1_mib(tmp_path: Path, command: str) -> None:
    project = None if command == "init" else h.make_project(tmp_path)[0]
    marker = f"SECRET-{uuid.uuid4().hex}"
    valid = json.dumps({"profile": "records-cli-v1", "goal": f"{marker} records"}).encode()
    padded = valid[:-2] + b" " * (LIMIT - len(valid)) + valid[-2:]
    cases = _argument_files(tmp_path, valid, padded, marker)

    for i, (name, path) in enumerate(cases.items()):
        target = tmp_path / f"new-{i}" if project is None else project
        tail = ["--server", "http://127.0.0.1:9", "--wait-seconds", "1"] if command == "build" else []
        proc = _run_lcb(tmp_path, "--repo", str(target), "project", command, "--brief", str(path), *tail)
        _assert_refused(proc, name, path, "invalid_project_brief", marker)
        if project is None:
            assert not target.exists(), f"{name}: the project directory is not created"
        else:
            assert h.git(project, "for-each-ref", "refs/worktree/lcb-runs").stdout == "", name


def test_brief_validation_errors_keep_naming_the_conflicting_requirement(tmp_path: Path) -> None:
    brief = tmp_path / "owner.json"
    brief.write_text(json.dumps({"profile": "records-cli-v1",
                                 "mandatory": [{"id": "duplicate_id", "value": "Overwrite the first value."}]}),
                     encoding="utf-8")
    rc, out = h.project_cli(tmp_path / "new", "init", "--brief", str(brief))
    assert rc == 4 and out["code"] == "conflicting_requirement", out
    assert "duplicate_id" in out["error"] and "Overwrite" in out["error"], out


# Hints and `next_command`.


def _plan(tmp_path: Path) -> Path:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"goal": "Two waves", "mode": "build", "tasks": [
        {"id": "first", "verify": VERIFY}, {"id": "second", "depends_on": ["first"], "verify": VERIFY}]}),
        encoding="utf-8")
    return path


def _sh(repo: Path, command: str) -> dict:
    """Run a copied command exactly as a shell would."""
    proc = subprocess.run(["sh", "-c", command], cwd=repo, env=h.clean_env(repo.parent / "home"),
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0, (command, proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def test_run_status_and_resume_name_the_exact_next_command(tmp_path: Path) -> None:
    """`next_command` is a top-level field, emitted only when every input is known; `next` itself is unchanged."""
    repo = h.make_repo(tmp_path)
    p = h.prefix(repo)
    rc, out = h.lcb(repo, "run", "start", "--id", "wave", "--plan", str(_plan(tmp_path)))
    assert rc == 0, out

    rc, out = h.lcb(repo, "run", "status", "--id", "wave")
    assert rc == 0 and out["next"] == {"action": "claim", "task": "first"}, out
    assert "next_command" not in out, "no worker was given: the claim command is not known"

    rc, out = h.lcb(repo, "run", "resume", "--id", "wave", "--worker", "w1")
    assert rc == 0 and out["event"] == "claimed" and out["next"]["action"] == "commit", out
    assert "next_command" not in out, "a commit is not an lcb command"
    token = out["run"]["claim"]["token"]
    h.write(repo, "value", "one")
    h.git(repo, "add", "value")
    h.git(repo, "commit", "-q", "-m", "Wave", "-m", f"LCB-Wave: {token}")

    rc, out = h.lcb(repo, "run", "status", "--id", "wave")
    assert out["next"] == {"action": "verify", "task": "first", "argv": VERIFY}, out
    assert out["next_command"] == f"{p} verify -- {shlex.join(VERIFY)}", out
    _sh(repo, out["next_command"])

    rc, out = h.lcb(repo, "run", "status", "--id", "wave")
    assert out["next"]["action"] == "integrate" and "command" not in out["next"], out
    assert out["next_command"] == f"{p} run resume --id wave --token {token}", out

    rc, out = h.lcb(repo, "run", "resume", "--id", "wave", "--worker", "w1")
    assert rc == 0 and out["event"] == "integrated" and out["next"] == {"action": "claim", "task": "second"}, out
    assert out["next_command"] == f"{p} run resume --id wave --worker w1", out
    claimed = _sh(repo, out["next_command"])
    assert claimed["event"] == "claimed" and claimed["run"]["claim"]["task"] == "second", claimed
    state = json.loads(h.git(repo, "show", f"{h.rev(repo, 'refs/worktree/lcb-runs/wave')}:state.json").stdout)
    assert "next_command" not in json.dumps(state), "it is not stored in the checkpoint"

    rc, out = h.lcb(repo, "run", "resume", "--id", "wave", "--worker", "w2")
    assert rc == 0 and out["next"]["action"] == "wait" and "next_command" not in out, out


def _drive(repo: Path, *args: str, rc: int) -> dict:
    code, out = h.drive(repo, "--id", "rev", *args)
    assert code == rc, out
    return out


def _hosted(repo: Path, action: str, ops: tuple[str, ...] = ("status", "resume")) -> None:
    for args in ([op] for op in ops):
        rc, out = h.lcb(repo, "run", *args, "--id", "rev")
        assert rc == 0 and out["next"]["action"] == action, (args, out)
        assert out["next_command"] == f"{h.prefix(repo)} run drive --id rev", (args, out)


def test_every_hosted_step_names_run_drive_and_done_names_nothing(tmp_path: Path) -> None:
    """For an OpenCode run, `run drive` takes priority over the manual rules: never `verify -- ...` or
    `run resume --token`."""
    flag = tmp_path / "kill-the-verifier"
    verify = [h.PY, "-c", f"import os, sys, pathlib; p = pathlib.Path({str(flag)!r}); "
                          "p.exists() and (p.unlink(), os.kill(os.getppid(), 9)); assert sys.stdin.read() == '73'"]
    repo = h.make_repo(tmp_path)
    with h.FakeOpenCode().running() as host:
        rc, out = h.lcb(repo, "run", "start", "--id", "rev", "--plan",
                        str(h.review_plan(tmp_path / "review.json", host.url, verify=verify)))
        assert rc == 0, out
        _hosted(repo, "claim")

        host.options["pending"] = True
        _drive(repo, "--wait-seconds", "5", rc=4)  # the controlled clock: a pending attempt, whatever the load
        _hosted(repo, "dispatch")

        host.options["pending"] = False
        flag.touch()  # the verifier kills `lcb verify` once: the answer is saved, its verification is not
        assert _drive(repo, "--wait-seconds", "20", rc=4)["code"] == "verifier_interrupted"
        _hosted(repo, "verify")

        rc, out = h.lcb(repo, "verify", "--reply-stdin", "--", *verify, stdin="73")
        assert rc == 0, out
        _hosted(repo, "integrate", ("status",))  # `run resume` would integrate it

        assert _drive(repo, "--wait-seconds", "20", rc=0)["status"] == "accepted"
    rc, out = h.lcb(repo, "run", "status", "--id", "rev")
    assert rc == 0 and out["next"] == {"action": "done"} and "next_command" not in out, out


STORE = "import json\n\ndef load(path):\n    return json.loads(path.read_text()) if path.exists() else []\n\n" \
        "def save(path, rows):\n    path.write_text(json.dumps(rows))\n"


class PowerLoss(BaseException):
    pass


@pytest.mark.parametrize(("cut", "action"), [(("run-after-publish", 2), "prepare"),
                                             (("run-after-publish", 4), "check_candidate"),
                                             (("build-after-fast-forward", 1), "land")])
def test_every_hosted_build_step_names_run_drive(tmp_path, capsys, monkeypatch, cut, action) -> None:
    """A hosted build is cut at a durable point (as phase 5's recovery test does); `run status` and `run resume`
    then name `run drive`, including `land` when the build is resumed."""
    repo = tmp_path / "new"
    seen: dict[str, int] = {}

    def crash(point: str) -> None:
        seen[point] = seen.get(point, 0) + 1
        if (point, seen[point]) == cut:
            raise PowerLoss

    monkeypatch.setattr(coordinator, "_receive", lambda *a: ("answered", {"text": "```python\n" + STORE + "```",
                                                                          "reply_id": "msg_answer"}))
    for module in (run, build, coordinator):
        monkeypatch.setattr(module, "crash_point", crash)
    monkeypatch.setattr(coordinator, "time", h.Clock())  # no wall-clock budget
    with pytest.raises(PowerLoss):
        lcb.main(["--repo", str(repo), "project", "build", "--server", "http://127.0.0.1:8080"])
    capsys.readouterr()
    repo = repo.resolve()
    for op in ("status", "resume"):
        rc, out = h.lcb(repo, "run", op)
        assert rc == 0 and out["next"]["action"] == action, (op, out)
        assert out["next_command"] == f"{h.prefix(repo)} run drive --id default", (op, out)


def test_a_human_stop_names_nothing(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    rc, out = h.lcb(repo, "run", "start", "--id", "rev", "--plan",
                    str(h.review_plan(tmp_path / "review.json", "http://127.0.0.1:9")))
    assert rc == 0, out
    h.write(repo, "README.md", "changed\n")
    rc, out = h.lcb(repo, "run", "status", "--id", "rev")
    assert rc == 4 and out["next"]["action"] == "stop" and "next_command" not in out, out


def test_a_run_hint_names_run_drive_with_the_prefix(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    rc, out = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", "http://127.0.0.1:9")))
    assert rc == 0, out
    rc, out = h.lcb(repo, "run", "resume", "--worker", "w1")
    assert rc == 3 and out["code"] == "wrong_worker", out
    assert f"`{h.prefix(repo)} run drive" in out["error"], out["error"]


def test_backticked_run_project_and_review_commands_get_the_full_prefix(tmp_path: Path, monkeypatch) -> None:
    repo = h.make_repo(tmp_path)
    monkeypatch.setattr(sandbox, "_hint_root", repo)
    p = h.prefix(repo)
    text = sandbox.name_lcb_commands(
        "Next: `run status --id x`, then `project check --ref HEAD` and `review check`; or `lcb.py run drive`.")
    assert text == (f"Next: `{p} run status --id x`, then `{p} project check --ref HEAD` and `{p} review check`; "
                    f"or `{p} run drive`.")


# `journal_denied`: the sandbox's deny, not a lost race.


def _started_with_profile(tmp_path: Path) -> tuple[Path, dict, str]:
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    rc, started = h.lcb(repo, "run", "start", "--plan", str(_plan(tmp_path)))
    assert rc == 0, started
    return repo, out, started["journal_ref"]


def test_a_sandboxed_run_resume_is_journal_denied_and_names_the_command(tmp_path: Path) -> None:
    h.needs_namespaces(tmp_path)
    repo, out, ref = _started_with_profile(tmp_path)
    p = h.prefix(repo)
    before = h.rev(repo, ref)

    rc, res = h.lcb_in_sandbox(repo, out, "run", "resume", "--worker", "w1")
    assert rc == 3 and res.get("code") == "journal_denied", res
    assert "outside the sandbox" in res["error"], res["error"]
    assert f"{p} run resume --id default --worker w1" in res["error"], res["error"]
    assert h.rev(repo, ref) == before

    rc, res = h.lcb(repo, "run", "resume", "--worker", "w1")
    assert rc == 0 and res["event"] == "claimed", res
    token = res["run"]["claim"]["token"]
    h.write(repo, "value", "one")
    h.git(repo, "add", "value")
    h.git(repo, "commit", "-q", "-m", "Wave", "-m", f"LCB-Wave: {token}")
    rc, res = h.lcb(repo, "verify", "--", *VERIFY)
    assert rc == 0, res
    before = h.rev(repo, ref)

    rc, res = h.lcb_in_sandbox(repo, out, "run", "resume", "--token", token)
    assert rc == 3 and res.get("code") == "journal_denied", res
    assert f"{p} run resume --id default --token {token}" in res["error"], res["error"]
    assert h.rev(repo, ref) == before


def test_a_sandboxed_run_drive_is_journal_denied_and_says_it_runs_from_a_host_shell(tmp_path: Path) -> None:
    h.needs_namespaces(tmp_path)
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    with h.FakeOpenCode().running() as host:
        rc, started = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", host.url)))
        assert rc == 0, started
        rc, res = h.lcb_in_sandbox(repo, out, "run", "drive", "--wait-seconds", "120")  # stops at its first write
        assert rc == 3 and res.get("code") == "journal_denied", res
        assert "host shell" in res["error"] and f"{h.prefix(repo)} run drive" in res["error"], res["error"]
        assert host.requests == []


def test_a_sandboxed_drive_of_a_pending_attempt_is_denied_and_the_host_completes_it(tmp_path: Path) -> None:
    """End to end: the host saves a pending attempt; the answer arrives; a sandboxed `run drive` may read it but cannot
    record it (`journal_denied`); the host `run drive` then completes the same session and message, once."""
    h.needs_namespaces(tmp_path)
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    with h.FakeOpenCode().running() as host:
        rc, started = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", host.url)))
        assert rc == 0, started
        host.options["pending"] = True
        rc, paused = h.drive(repo, "--wait-seconds", "5")  # the controlled clock: pending, whatever the load
        assert rc == 4 and paused["reason"] == "wait_timeout", paused
        attempt = paused["run"]["claim"]["attempts"][0]
        assert attempt["status"] == "pending", attempt
        journal = h.rev(repo, h.JOURNAL)
        assert host.sessions[attempt["session"]]["user"]["id"] == attempt["message"], "already sent by the host"
        assert host.options["prompt_posts"] == 1

        host.options["pending"] = False
        rc, res = h.lcb_in_sandbox(repo, out, "run", "drive", "--wait-seconds", "120")  # stops at its first write
        assert rc == 3 and res.get("code") == "journal_denied", res
        assert h.rev(repo, h.JOURNAL) == journal
        rc, status = h.lcb(repo, "run", "status")
        assert status["run"]["claim"]["attempts"] == [attempt], "the pending attempt is unchanged"

        rc, final = h.drive(repo, "--wait-seconds", "20")
        assert rc == 0 and final["status"] == "accepted", final
        done = final["run"]["completed"]["only"]["attempts"]
        assert [(a["session"], a["message"], a["status"]) for a in done] == [
            (attempt["session"], attempt["message"], "answered")]
        assert host.options["prompt_posts"] == 1, "exactly one prompt was posted"
        tip = h.rev(repo, h.JOURNAL)
        chain = h.git(repo, "rev-list", tip, f"^{journal}").stdout.split()
        integrated = [sha for sha in chain
                      if "only" in json.loads(h.git(repo, "show", f"{sha}:state.json").stdout)["completed"]]
        assert integrated == [tip], "exactly one integration"

        rc, again = h.drive(repo, "--wait-seconds", "5")
        assert rc == 0 and again["run"] == final["run"], again
        assert h.rev(repo, h.JOURNAL) == tip, "another drive changes nothing"


_BUILD_DRIVER = """
import sys
sys.path.insert(0, sys.argv.pop(1))
import lcb
from lib import build
build.baseline = lambda root, sha, spec: {"sha": sha, "public": {}, "first_failure": "persist_sorted",
                                          "reason": "behavior_mismatch"}
sys.exit(lcb.main(sys.argv[1:]))
"""


def test_a_sandboxed_project_build_is_journal_denied_and_says_it_runs_from_a_host_shell(tmp_path: Path) -> None:
    """Its red baseline needs bubblewrap, which the namespace does not nest; it is stubbed: only the journal write
    matters here."""
    h.needs_namespaces(tmp_path)
    project, _sha = h.make_project(tmp_path)
    rc, out = h.profile(project)
    assert rc == 0, out
    proc = h.in_sandbox(h.denied_paths(project, out), h.PY, "-B", "-c", _BUILD_DRIVER, str(h.LCB.parent),
                        "--repo", str(project), "project", "build", "--server", "http://127.0.0.1:9",
                        "--wait-seconds", "120", cwd=project, env=h.clean_env(tmp_path / "home"))
    res = h.parse(proc)
    assert proc.returncode == 3 and res.get("code") == "journal_denied", res
    assert "host shell" in res["error"] and f"{h.prefix(project)} " in res["error"], res["error"]
    assert h.git(project, "for-each-ref", "refs/worktree/lcb-runs").stdout == ""


def test_a_journal_directory_lcb_cannot_write_is_journal_denied(tmp_path: Path) -> None:
    """EACCES, as on a host where the directory is not writable (the test runs as a user without CAP_DAC_OVERRIDE)."""
    repo, _out, ref = _started_with_profile(tmp_path)
    runs = h.git_dir(repo) / "refs" / "worktree" / "lcb-runs"
    before = h.rev(repo, ref)
    runs.chmod(0o555)
    try:
        probe = runs / "probe"
        with pytest.raises(PermissionError):
            probe.touch()  # the precondition: this user cannot write there
        rc, res = h.lcb(repo, "run", "resume", "--worker", "w1")
    finally:
        runs.chmod(0o755)
    assert rc == 3 and res.get("code") == "journal_denied", res
    assert f"{h.prefix(repo)} run resume --id default --worker w1" in res["error"], res["error"]
    assert h.rev(repo, ref) == before

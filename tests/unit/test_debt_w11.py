"""debt-w11: the crash-hook variables never reach a git child lcb starts (FOLLOWUPS 316), and the
`_run_rechecked` crash path of the stop modes that release a repeated stop (debt-w10's FOLLOWUPS line)."""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

import lcb
from conftest import init_git_repo
from lib import git_ops, guard

CRASH_ENV = {"LCB_TEST_HOOKS": "1", "LCB_CRASH_AT": "a-point-that-is-never-reached"}


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo", files={"src/app.py": "x = 1\n"})


def _spy_git_child_env(monkeypatch: pytest.MonkeyPatch, module: Any) -> list[dict[str, str]]:
    """Capture the environment every git child of `module` gets (its `subprocess.run` calls)."""
    seen: list[dict[str, str]] = []
    real = module.subprocess.run

    def spy(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        if cmd and "git" in Path(str(cmd[0])).name:
            seen.append(dict(kw.get("env") or {}))
        return real(cmd, **kw)

    monkeypatch.setattr(module.subprocess, "run", spy)
    return seen


# FOLLOWUPS 316: `run_git` must build its child environment through `without_crash_hook`.
def test_run_git_drops_the_crash_hook_env_and_keeps_git_no_lazy_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    seen = _spy_git_child_env(monkeypatch, git_ops)
    for key, value in CRASH_ENV.items():
        monkeypatch.setenv(key, value)
    git_ops.run_git(repo, ["rev-parse", "HEAD"])
    assert seen, "the spy saw no git child"
    for env in seen:
        assert "LCB_CRASH_AT" not in env and "LCB_TEST_HOOKS" not in env, env
        assert env.get("GIT_NO_LAZY_FETCH") == "1", env


# The `env` argument must not smuggle the variables back in either.
def test_run_git_drops_the_crash_hook_env_passed_through_its_env_argument(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    seen = _spy_git_child_env(monkeypatch, git_ops)
    git_ops.run_git(repo, ["rev-parse", "HEAD"], env={**CRASH_ENV})
    assert seen, "the spy saw no git child"
    for env in seen:
        assert "LCB_CRASH_AT" not in env and "LCB_TEST_HOOKS" not in env, env


# FOLLOWUPS 316, the other direct git sites: each one lcb starts outside `run_git`.
def test_approval_verify_tag_drops_the_crash_hook_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lib import approval

    repo = _repo(tmp_path)
    seen = _spy_git_child_env(monkeypatch, approval)
    for key, value in CRASH_ENV.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(git_ops.LcbError):
        approval._verify_signature(repo, "0" * 40, ["h@x ssh-ed25519 AAAA"], "t", "id")
    assert seen, "the spy saw no git child"
    for env in seen:
        assert "LCB_CRASH_AT" not in env and "LCB_TEST_HOOKS" not in env, env


def test_project_spec_valid_ref_drops_the_crash_hook_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lib import project_spec

    seen = _spy_git_child_env(monkeypatch, project_spec)
    for key, value in CRASH_ENV.items():
        monkeypatch.setenv(key, value)
    assert project_spec.valid_ref("refs/heads/main") is True
    assert seen, "the spy saw no git child"
    for env in seen:
        assert "LCB_CRASH_AT" not in env and "LCB_TEST_HOOKS" not in env, env


# prove-test's git goes through `run_git` (`_git`), so it inherits the same drop; its runner
# additionally gets `without_graft_env` (debt-w2).
def test_prove_test_git_calls_go_through_run_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import prove_test

    repo = _repo(tmp_path)
    seen = _spy_git_child_env(monkeypatch, prove_test)
    for key, value in CRASH_ENV.items():
        monkeypatch.setenv(key, value)
    prove_test._git(repo, ["rev-parse", "HEAD"])  # the module's only git entry point
    assert seen, "the spy saw no git child"
    for env in seen:  # every git child it starts (through `run_git`) gets the same contract
        assert "LCB_CRASH_AT" not in env and "LCB_TEST_HOOKS" not in env, env
        assert env.get("GIT_NO_LAZY_FETCH") == "1", env


# debt-w10's FOLLOWUPS line (`_run_rechecked`'s crash path): the lead's hypothesis checked here was that in the
# stop modes whose failure path releases a repeated stop, the handler answers before running any git, so
# `recheck_git_dirs` has no git dir to recheck and the crash path cannot be reached by a repeated stop.
# It does not hold: `_handle_guard` runs `require_safe_git_config` before the handler, whose one
# `git config` call goes through `run_git` and registers the git dir in `_CHECKED_GIT_DIRS`, so the
# recheck after the handler has a dir to recheck. These tests pin that finding (no code changed for it).
RELEASE_MODES = [
    ("hook-stop", {"continuationActive": True}, "continue"),
    ("hook-zcode-stop", {"stop_hook_active": True}, "block"),
    ("hook-codex-stop", {"stopHookActive": True}, "block"),
    ("hook-opencode-stop", {"stop_hook_active": True}, "block"),
]
# What each mode's own handler answers a repeated stop (the release answer `_run_rechecked`'s crash path
# does not give).
RELEASE_ANSWER = {
    "hook-stop": {"decision": "allow"},
    "hook-zcode-stop": {},
    "hook-codex-stop": {},
    "hook-opencode-stop": {"decision": "allow"},
}


@pytest.mark.parametrize("mode,flag", [(m, f) for m, f, _d in RELEASE_MODES])
def test_a_repeated_stop_reaches_the_rechecked_crash_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str,
    flag: dict[str, Any]
) -> None:
    """A `commondir` planted while the handler answers makes the recheck refuse, and since debt-w12 the
    repeated stop gets the handler's release answer on this path too: `_run_rechecked` passes the raw
    payload to `_hook_failure`, so `_hook_failure_release` releases it exactly as the mode's own
    handler does (the debt-w10/debt-w11 gap, closed; the contract change is named in debt-w12's
    commit). The first answer the handler emitted is captured, so a handler that raised could not
    pass this test."""
    repo = _repo(tmp_path)
    payload = {"cwd": str(repo), **flag}
    planted = repo / ".git" / "commondir"
    real = guard.json_emit
    held: list[Any] = []

    def emit(answer: Any, *args: Any, **kwargs: Any) -> None:
        planted.write_text("/elsewhere.git\n", encoding="utf-8")
        held.append(answer)
        real(answer, *args, **kwargs)

    monkeypatch.setattr(guard, "json_emit", emit)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    # The recheck is observed, so the test cannot pass vacuously: the ZCode/Codex release answer is
    # `{}`, the same object the handler itself printed, so only the recorded recheck failure proves
    # the printed answer is the crash path's, not the handler's held one.
    recheck_events: list[str] = []
    real_recheck = lcb.recheck_git_dirs

    def recheck() -> None:
        recheck_events.append("called")
        try:
            real_recheck()
        except BaseException as exc:  # noqa: BLE001 - recorded, then re-raised unchanged
            recheck_events.append(type(exc).__name__)
            raise

    monkeypatch.setattr(lcb, "recheck_git_dirs", recheck)
    git_ops.forget_git_dirs()
    rc = lcb.main(["--repo", str(repo), "guard", "--mode", mode])
    out = capsys.readouterr().out.splitlines()
    assert held and held[0] == RELEASE_ANSWER[mode], held  # the handler did answer, with its release answer
    assert recheck_events == ["called", "LcbError"], recheck_events  # the planted commdir made it fail
    assert rc == 0 and len(out) == 1, out  # the handler's held answer is dropped, only the refusal prints
    assert json.loads(out[0]) == RELEASE_ANSWER[mode], out  # debt-w12: released on this path too


@pytest.mark.parametrize("mode,flag,decision", RELEASE_MODES)
def test_a_repeated_stop_runs_one_git_call_before_its_handler_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str,
    flag: dict[str, Any], decision: str
) -> None:
    """The pre-handler config check is a git call: with every git call failing, the repeated stop is
    answered by `_hook_failure`, which since debt-w10 gives the handler's own release answer on this
    (`_handle_guard`) path; only `_run_rechecked`'s path above still gives the failure answer."""
    repo = _repo(tmp_path)
    payload = {"cwd": str(repo), **flag}
    calls: list[Any] = []

    def boom(*args: Any, **kwargs: Any) -> None:
        calls.append(args)
        raise RuntimeError("every git call fails")

    from lib import sandbox

    monkeypatch.setattr(guard, "run_git", boom)
    monkeypatch.setattr(sandbox, "run_git", boom)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    git_ops.forget_git_dirs()
    rc = lcb.main(["--repo", str(repo), "guard", "--mode", mode])
    out = capsys.readouterr().out.splitlines()
    assert calls, "no git call ran before the handler answered"
    assert rc == 0 and len(out) == 1, out
    assert json.loads(out[0]) == RELEASE_ANSWER[mode], out  # debt-w10: released on `_handle_guard`'s path


# debt-w12: the release on `_run_rechecked`'s crash path is the stop modes' own. `hook-claude-stop`
# never releases (its handler keeps blocking a repeated stop), so a repeated stop there still gets
# the failure answer on this path; a pretool mode is not a stop mode and always keeps the denial.
def test_a_repeated_claude_stop_keeps_the_failure_answer_on_the_rechecked_crash_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    payload = {"cwd": str(repo), "stop_hook_active": True}
    planted = repo / ".git" / "commondir"
    real = guard.json_emit
    held: list[Any] = []

    def emit(answer: Any, *args: Any, **kwargs: Any) -> None:
        planted.write_text("/elsewhere.git\n", encoding="utf-8")
        held.append(answer)
        real(answer, *args, **kwargs)

    monkeypatch.setattr(guard, "json_emit", emit)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    git_ops.forget_git_dirs()
    rc = lcb.main(["--repo", str(repo), "guard", "--mode", "hook-claude-stop"])
    out = capsys.readouterr().out.splitlines()
    assert held, "the handler did not answer before the recheck"
    assert rc == 0 and len(out) == 1, out
    answer = json.loads(out[0])
    assert answer.get("decision") == "block", out  # the failure answer: hook-claude-stop never releases
    assert "unexpected_commondir" in answer.get("reason", ""), out


def test_a_pretool_mode_keeps_the_denial_on_the_rechecked_crash_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    payload = {"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": "ls"}}
    planted = repo / ".git" / "commondir"
    real = guard.json_emit
    held: list[Any] = []

    def emit(answer: Any, *args: Any, **kwargs: Any) -> None:
        planted.write_text("/elsewhere.git\n", encoding="utf-8")
        held.append(answer)
        real(answer, *args, **kwargs)

    monkeypatch.setattr(guard, "json_emit", emit)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    git_ops.forget_git_dirs()
    rc = lcb.main(["--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"])
    out = capsys.readouterr().out.splitlines()
    assert held, "the handler did not answer before the recheck"
    assert rc == 0 and len(out) == 1, out
    answer = json.loads(out[0])
    assert answer.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", out
    assert "unexpected_commondir" in answer.get("hookSpecificOutput", {}).get(
        "permissionDecisionReason", ""
    ), out

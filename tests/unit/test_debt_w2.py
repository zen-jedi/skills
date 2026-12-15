"""debt-w2: the environment lcb gives to the child processes it runs (FOLLOWUPS 98, 118, 119, 127)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from lcb_worktree import lcb_worktree

from conftest import git_run, init_git_repo
from lib import approval, git_ops, project_spec
from lib.git_ops import LcbError

Runner = Callable[..., subprocess.CompletedProcess[str]]


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo", files={"src/app.py": "x = 1\n"})


def _spy(monkeypatch: pytest.MonkeyPatch, module: Any, fake: bool = False) -> list[tuple[list[str], dict[str, str]]]:
    seen: list[tuple[list[str], dict[str, str]]] = []
    real = subprocess.run

    def spy(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append((list(cmd), dict(kw.get("env") or {})))
        return subprocess.CompletedProcess(cmd, 1, "", "no") if fake else real(cmd, **kw)

    monkeypatch.setattr(module.subprocess, "run", spy)
    return seen


def _lcb(run_lcb: Runner, repo: Path, *args: str, **kw: Any) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), *args, **kw)
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


# FOLLOWUPS 98: `git verify-tag` must point at the same repository lcb's own git calls use, not git's discovery.
def test_verify_tag_pins_the_git_dirs_of_a_linked_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_home: Path
) -> None:
    repo = _repo(tmp_path)
    wt = lcb_worktree(monkeypatch, clean_home, repo, "wt", path=tmp_path / "anywhere" / "wt")
    seen = _spy(monkeypatch, approval, fake=True)
    with pytest.raises(LcbError):
        approval._verify_signature(wt, "0" * 40, ["h@x ssh-ed25519 AAAA"], "t", "id")
    cmd, env = seen[-1]
    dirs = git_ops.git_dirs(wt)
    assert dirs is not None
    work_tree, git_dir, common_dir = dirs
    assert env.get("GIT_DIR") == str(git_dir)
    assert env.get("GIT_COMMON_DIR") == str(common_dir)
    assert env.get("GIT_WORK_TREE") == str(work_tree)


def test_verify_tag_pins_the_git_dirs_of_a_plain_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    seen = _spy(monkeypatch, approval, fake=True)
    with pytest.raises(LcbError):
        approval._verify_signature(repo, "0" * 40, ["h@x ssh-ed25519 AAAA"], "t", "id")
    cmd, env = seen[-1]
    assert env.get("GIT_DIR") == str(repo / ".git")
    assert env.get("GIT_COMMON_DIR") == str(repo / ".git")
    assert env.get("GIT_WORK_TREE") == str(repo)


# FOLLOWUPS 118: `verify` must drop `GIT_NO_REPLACE_OBJECTS` from the command's environment, as `ci_commands` does.
def test_verify_commands_do_not_get_git_no_replace_objects(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    out_file = tmp_path / "env.txt"
    code = f"import os; open({str(out_file)!r}, 'w').write(os.environ.get('GIT_NO_REPLACE_OBJECTS', '<unset>'))"
    env = {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"}
    rc, out = _lcb(run_lcb, repo, "verify", "--", sys.executable, "-c", code, env=env, clean_env=False)
    assert rc == 0, out
    assert out_file.read_text(encoding="utf-8") == "<unset>"


# FOLLOWUPS 119: a caller's `GIT_NO_LAZY_FETCH=0` must not survive `run_git`.
def test_run_git_forces_git_no_lazy_fetch_over_the_caller(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    seen = _spy(monkeypatch, git_ops)
    monkeypatch.setenv("GIT_NO_LAZY_FETCH", "0")
    git_ops.run_git(repo, ["rev-parse", "HEAD"], env={"GIT_NO_LAZY_FETCH": "0"})
    cmd, env = seen[-1]
    assert env["GIT_NO_LAZY_FETCH"] == "1"  # over the caller's environment and the `env` argument


# FOLLOWUPS 127: the crash-hook variables must not reach tsc, ssh-add or ssh-keygen.
def test_tsc_does_not_get_the_crash_hook_env(run_lcb: Runner, tmp_path: Path) -> None:
    repo = init_git_repo(
        tmp_path / "tsc-repo",
        files={"tsconfig.json": '{"compilerOptions": {"strict": true}, "include": ["src"]}\n',
               "src/index.ts": "export const alphaVal = 1\n"},
    )
    bin_dir = repo / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    tsc_log = tmp_path / "tsc_env.txt"
    mock_tsc = bin_dir / "tsc"
    mock_tsc.write_text(
        "#!/usr/bin/env sh\n"
        # Only the crash-hook variables are meant (FOLLOWUPS 322): a developer's exported
        # LCB_STOP_PYTEST_WORKERS (read by the Stop hook) must not fail this test.
        f"env | grep -cE '^(LCB_CRASH_AT|LCB_TEST_HOOKS)=' > \"{tsc_log}\"\n"
        "exit 0\n",
        encoding="utf-8",
    )
    mock_tsc.chmod(mock_tsc.stat().st_mode | 0o111)
    res = run_lcb(
        "--repo", str(repo), "ground", "--citations", "src/index.ts:alphaVal", "--tsc",
        env={"LCB_CRASH_AT": "verify-before-receipt", "LCB_TEST_HOOKS": "1"},
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert tsc_log.read_text(encoding="utf-8").strip() == "0"


def test_ssh_keygen_does_not_get_the_crash_hook_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_home: Path
) -> None:
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(clean_home))
    monkeypatch.setenv("LCB_CRASH_AT", "verify-before-receipt")
    monkeypatch.setenv("LCB_TEST_HOOKS", "1")
    approver, signing = tmp_path / "approver", tmp_path / "signing"
    for key in (approver, signing):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", key.name, "-f", str(key)], check=True)
    policy = {"approvers": ["owner " + approver.with_suffix(".pub").read_text(encoding="utf-8").strip()]}
    monkeypatch.setattr(project_spec, "AUTHORITY", tmp_path / "no-authority")
    git_run(repo, "config", "user.signingkey", str(signing))
    seen = _spy(monkeypatch, project_spec)
    project_spec.dedicated_keys(policy, repo)
    ssh_keygen_calls = [env for c, env in seen if "ssh-keygen" in c[0]]
    assert ssh_keygen_calls, seen
    for env in ssh_keygen_calls:
        assert "LCB_CRASH_AT" not in env and "LCB_TEST_HOOKS" not in env


def test_ssh_add_does_not_get_the_crash_hook_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_home: Path
) -> None:
    repo = init_git_repo(tmp_path / "repo", initial_commit=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(clean_home))
    monkeypatch.setenv("LCB_CRASH_AT", "verify-before-receipt")
    monkeypatch.setenv("LCB_TEST_HOOKS", "1")
    key = tmp_path / "approver"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "approver", "-f", str(key)], check=True)
    policy = {"approvers": ["owner " + key.with_suffix(".pub").read_text(encoding="utf-8").strip()]}
    monkeypatch.setattr(project_spec, "AUTHORITY", tmp_path / "no-authority")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/nonexistent/lcb-test-agent")
    seen = _spy(monkeypatch, project_spec, fake=True)
    with pytest.raises(LcbError) as caught:  # the fake agent run fails closed; its env is what is under test
        project_spec.dedicated_keys(policy, repo)
    assert caught.value.code == "approval_invalid"
    ssh_add_calls = [env for c, env in seen if "ssh-add" in c[0]]
    assert ssh_add_calls, seen
    for env in ssh_add_calls:
        assert "LCB_CRASH_AT" not in env and "LCB_TEST_HOOKS" not in env


def test_verify_tag_does_not_get_the_crash_hook_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    seen = _spy(monkeypatch, approval, fake=True)
    monkeypatch.setenv("LCB_CRASH_AT", "verify-before-receipt")
    monkeypatch.setenv("LCB_TEST_HOOKS", "1")
    with pytest.raises(LcbError):
        approval._verify_signature(repo, "0" * 40, ["h@x ssh-ed25519 AAAA"], "t", "id")
    _, env = seen[-1]
    assert "LCB_CRASH_AT" not in env and "LCB_TEST_HOOKS" not in env

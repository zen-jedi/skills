"""Unit tests for P0.U11: deleting or replacing scope state does not lift the lock."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import SCRIPTS_DIR, git_run, init_git_repo
from lib.git_ops import EXIT_OK, LcbError, read_regular_file, write_state_file
from lib.triage import scope_state

Runner = Callable[..., subprocess.CompletedProcess[str]]
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["pytest"]],
    "ci_commands": [["pytest"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}
SCOPE = Path(".lcb") / "scope.json"


def _repo(tmp_path: Path, *, policy: bool = True) -> Path:
    files = {"README.md": "# r\n", "src/app.py": "x = 1\n", "migrations/001.sql": "create table t (id int);\n"}
    if policy:
        files[".lcb-policy.json"] = json.dumps(POLICY) + "\n"
    return init_git_repo(tmp_path / "repo", files=files).resolve()


def _record(repo: Path) -> Path:
    return Path(git_run(repo, "rev-parse", "--absolute-git-dir").stdout.strip()) / "lcb"


def _lcb(run_lcb: Runner, repo: Path, *args: str, stdin: str | None = None) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), *args, stdin=stdin)
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


def _triage(run_lcb: Runner, repo: Path, *extra: str) -> dict[str, Any]:
    rc, out = _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest", *extra)
    assert rc == EXIT_OK, out
    return out


def _bash(run_lcb: Runner, repo: Path, command: str) -> tuple[str, str]:
    payload = json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}})
    _rc, out = _lcb(run_lcb, repo, "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    spec = out.get("hookSpecificOutput", {})
    return spec.get("permissionDecision", "missing"), str(spec.get("permissionDecisionReason", ""))


def _write(run_lcb: Runner, repo: Path, rel: str) -> str:
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel}})
    _rc, out = _lcb(run_lcb, repo, "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    return str(out.get("hookSpecificOutput", {}).get("permissionDecision"))


# --- no-follow state I/O ---------------------------------------------------------------------------


def test_write_state_file_refuses_a_symlink_and_leaves_its_target(tmp_path: Path) -> None:
    (tmp_path / "victim").write_text("keep\n", encoding="utf-8")
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f.json").symlink_to(tmp_path / "victim")
    with pytest.raises(LcbError) as err:
        write_state_file(tmp_path, "d/f.json", "x\n")
    assert err.value.code == "invalid_path" and "Next:" in err.value.message
    assert (tmp_path / "victim").read_text(encoding="utf-8") == "keep\n"


def test_write_state_file_refuses_a_symlinked_directory(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "d").symlink_to(tmp_path / "real")
    with pytest.raises(LcbError):
        write_state_file(tmp_path, "d/f.json", "x\n")
    assert not (tmp_path / "real" / "f.json").exists()


def test_write_state_file_replaces_a_file_with_a_new_inode(tmp_path: Path) -> None:
    write_state_file(tmp_path, "d/f.json", "one\n")
    os.link(tmp_path / "d" / "f.json", tmp_path / "hard")
    write_state_file(tmp_path, "d/f.json", "two\n")
    assert (tmp_path / "d" / "f.json").read_text(encoding="utf-8") == "two\n"
    assert (tmp_path / "hard").read_text(encoding="utf-8") == "one\n", "a hard link must not see the new state"
    assert [p.name for p in (tmp_path / "d").iterdir()] == ["f.json"]


@pytest.mark.parametrize("kind", ["symlink", "fifo", "hardlink", "dir"])
def test_read_regular_file_refuses_anything_but_a_single_link_file(tmp_path: Path, kind: str) -> None:
    (tmp_path / "real").write_text("x", encoding="utf-8")
    path = tmp_path / "f"
    if kind == "symlink":
        path.symlink_to(tmp_path / "real")
    elif kind == "fifo":
        os.mkfifo(path)  # must not block
    elif kind == "hardlink":
        os.link(tmp_path / "real", path)
    else:
        path.mkdir()
    with pytest.raises(OSError):
        read_regular_file(path)


# --- the record ------------------------------------------------------------------------------------


def test_triage_records_an_exact_copy_and_release_clears_it(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _triage(run_lcb, repo)
    assert (_record(repo) / "scope.json").read_bytes() == (repo / SCOPE).read_bytes()
    state = scope_state(repo)
    assert state.recorded and state.tampered is None
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert rc == EXIT_OK, out
    assert not _record(repo).exists()


def test_legacy_triage_writes_no_record(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, policy=False)
    _triage(run_lcb, repo)
    assert not _record(repo).exists()
    (repo / SCOPE).unlink()
    assert scope_state(repo).scope is None


def test_legacy_scope_cleanup_without_guard(tmp_path: Path) -> None:
    repo = _repo(tmp_path, policy=False)
    block = _record(repo).parent / "lcb-stop-block.json"
    block.write_text("stale", encoding="utf-8")
    # A fresh interpreter catches both module-level and deferred imports of guard.
    cleanup = """
import sys
from pathlib import Path
sys.modules["lib.guard"] = None
from lib.triage import clear_scope_record
clear_scope_record(Path(sys.argv[1]))
"""
    subprocess.run([sys.executable, "-c", cleanup, str(repo)], cwd=SCRIPTS_DIR, check=True)
    assert not block.exists()
    assert not _record(repo).exists()


def test_lock_tests_keeps_the_record_in_step(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _triage(run_lcb, repo)
    rc, out = _lcb(run_lcb, repo, "scope", "lock-tests", "--ref", "HEAD")
    assert rc == EXIT_OK, out
    assert (_record(repo) / "scope.json").read_bytes() == (repo / SCOPE).read_bytes()
    assert scope_state(repo).tampered is None


def _replace_wider(repo: Path) -> None:
    data = json.loads((repo / SCOPE).read_text(encoding="utf-8"))
    data["allowed_paths"] = ["**"]
    (repo / SCOPE).write_text(json.dumps(data) + "\n", encoding="utf-8")


def _record_follows_scope(repo: Path) -> None:
    rec = _record(repo) / "scope.json"
    rec.unlink()
    rec.symlink_to(repo / SCOPE)
    _replace_wider(repo)


def _hardlinked_pair(repo: Path) -> None:
    rec = _record(repo) / "scope.json"
    rec.unlink()
    os.link(repo / SCOPE, rec)
    with open(repo / SCOPE, "r+", encoding="utf-8") as fh:
        data = json.load(fh)
        data["allowed_paths"] = ["**"]
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps(data))


def _lcb_dir_symlink(repo: Path) -> None:
    shutil.move(str(repo / ".lcb"), repo.parent / "moved")
    (repo / ".lcb").symlink_to(repo.parent / "moved")


TAMPERS = {
    "scope-missing": lambda r: (r / SCOPE).unlink(),
    "lcb-dir-missing": lambda r: shutil.rmtree(r / ".lcb"),
    "scope-replaced": _replace_wider,
    "scope-symlink": lambda r: ((r / SCOPE).unlink(), (r / SCOPE).symlink_to(_record(r) / "scope.json")),
    "lcb-dir-symlink": _lcb_dir_symlink,
    "record-symlink": _record_follows_scope,
    "record-dir-symlink": lambda r: (shutil.rmtree(_record(r)), _record(r).symlink_to(r / ".lcb")),
    "record-hardlink": _hardlinked_pair,
    "record-garbage": lambda r: (_record(r) / "scope.json").write_text("nope", encoding="utf-8"),
    "record-file-missing": lambda r: (_record(r) / "scope.json").unlink(),
    "both-files-missing": lambda r: ((_record(r) / "scope.json").unlink(), (r / SCOPE).unlink()),
}


@pytest.mark.parametrize("name", list(TAMPERS))
def test_tampered_state_is_locked(tmp_path: Path, run_lcb: Runner, name: str) -> None:
    repo = _repo(tmp_path)
    _triage(run_lcb, repo, "--allowed-paths", "**")
    assert _write(run_lcb, repo, "src/app.py") == "allow"
    TAMPERS[name](repo)

    state = scope_state(repo)
    assert state.tampered and state.scope is not None, state
    assert state.scope["allowed_paths"] == []
    assert _write(run_lcb, repo, "src/app.py") == "deny"
    assert _write(run_lcb, repo, "QUIRKS.md") == "deny"
    for command in ("rm src/app.py", "echo x > src/app.py", "tar -xf a.tar -C src", "pip install x; touch src/z"):
        decision, reason = _bash(run_lcb, repo, command)
        assert decision == "deny" and "Next:" in reason, (command, reason)
    for command in ("cat src/app.py", "git status", "grep -r x src 2>/dev/null"):
        assert _bash(run_lcb, repo, command)[0] == "allow", command

    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    _rc, stop = _lcb(run_lcb, repo, "guard", "--mode", "hook-stop", stdin=json.dumps({"cwd": str(repo)}))
    assert stop["decision"] == "continue" and "scope_state_tampered" in stop["reason"], stop
    assert ".lcb/ by hand" in stop["reason"], stop
    git_run(repo, "checkout", "--", "src/app.py")
    for mode in ("cli", "pre-commit", "pre-push", "ci"):
        rc, out = _lcb(run_lcb, repo, "guard", "--mode", mode)
        assert rc != EXIT_OK and "scope_state_tampered" in {v["code"] for v in out["violations"]}, (mode, out)

    for args, want in ((("triage", "--targets", "src/app.py", "--verification-cmd", "pytest"), (3, "scope_locked")),
                       (("scope", "release"), (4, "scope_state_tampered"))):
        rc, out = _lcb(run_lcb, repo, *args)
        assert (rc, out.get("code")) == want, (args, out)
        assert "remove <git-dir>/lcb/ and .lcb/ by hand" in out["error"], (args, out)
    rc, out = _lcb(run_lcb, repo, "scope", "lock-tests", "--ref", "HEAD")  # a symlink is refused as a path first
    assert rc != EXIT_OK and out["code"] in ("scope_state_tampered", "invalid_path", "path_escapes_repo"), out
    assert scope_state(repo).tampered, "a refused lcb call must not launder the tampered state"


def test_the_way_out_of_a_tampered_scope_is_by_hand(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _triage(run_lcb, repo)
    (repo / SCOPE).unlink()
    rc, shown = _lcb(run_lcb, repo, "scope", "show")
    assert rc == EXIT_OK and shown["tampered"] and "by hand" in shown["next"], shown
    shutil.rmtree(_record(repo))
    shutil.rmtree(repo / ".lcb")
    _triage(run_lcb, repo)
    assert _write(run_lcb, repo, "src/app.py") == "allow"


@pytest.mark.parametrize("lane", ["direct", "plan", "wave", "stop_for_human", None])
def test_no_recorded_lane_hides_the_tampering(tmp_path: Path, run_lcb: Runner, lane: str | None) -> None:
    """The copy keeps the recorded lane, so every check must look at `tampered` before the lane."""
    repo = _repo(tmp_path)
    _triage(run_lcb, repo)
    record = _record(repo) / "scope.json"
    record.write_text(json.dumps({**json.loads(record.read_text(encoding="utf-8")), "lane": lane}), encoding="utf-8")
    before = (record.read_bytes(), (repo / SCOPE).read_bytes())
    assert _write(run_lcb, repo, "src/app.py") == "deny"
    for args in (("triage", "--targets", "src/app.py", "--verification-cmd", "pytest"), ("scope", "release")):
        rc, out = _lcb(run_lcb, repo, *args)
        assert rc != EXIT_OK and out["code"] in ("scope_locked", "scope_state_tampered"), (args, out)
    assert (record.read_bytes(), (repo / SCOPE).read_bytes()) == before


# --- shell commands that would reach the state -----------------------------------------------------

DENIED = [
    "ln -sfn /tmp/elsewhere .lcb",
    "ln -sf ../../.lcb/scope.json .git/lcb/scope.json",
    "ln .lcb/scope.json src/copy.json",
    "d=.git/lcb; rm -rf $d",
    "rm -rf $(git rev-parse --git-dir)/lcb",
    "echo .git/lcb | xargs rm -rf",
    "ls -a | xargs rm -rf",
    "node -e \"require('fs').rmSync('.git/lcb',{recursive:true})\"",
    "rm -rf .git",
    "rm -rf .g*",
    "rm -rf ./.LCB",
    "find . -name lcb -exec rm -rf {} +",
    "find .git -delete",
    "git clean -fdx",
    "git stash --all",
    "git -c core.fsmonitor='rm -rf .git/lcb' status",
    "rsync -a --delete /tmp/x/ .git/lcb/",
    "rm -rf .{git,}/lcb",
    "cp /dev/null .l{c,x}b/scope.json",
    # review of P0.U11
    'find "$PWD" -name scope.json -delete',
    "find -L src -name scope.json -delete",
    "git stash -u",
    "git stash push -qa",
    "git clean -n --no-dry-run -fdx",
    "git worktree remove --force ../wt",
    "git config core.bare true",
    "bash -c 'rm -rf .git/l?b .l?b'",
    "env FOO=1 rm -rf .g*",
    "timeout 5 rm -rf .l?b",
    "tar -xf /tmp/x.tar",
    "rsync -a src/fake/ .",
    "echo x > .git/config",
]
ALLOWED = [
    "cat .lcb/scope.json",
    "ls .git/lcb",
    "git status && git diff",
    "git commit -m 'note about .lcb'",
    "find src -name '*.pyc' -delete",
    "find . -name '*.py' -exec grep -l x {} +",
    "rm -f src/app.py",
    "rm -f src/{a,b}.py",
    "git stash",
    "tar -xf /tmp/x.tar -C src/sub",
    "timeout 60 python3 -m pytest",
    "bash -c 'python3 -m pytest -q'",
    "python3 scripts/lcb.py prove-test --test tests/test_app.py -- pytest",
]


@pytest.mark.parametrize("command", DENIED)
def test_shell_cannot_reach_scope_state(tmp_path: Path, run_lcb: Runner, command: str) -> None:
    repo = _repo(tmp_path)
    _triage(run_lcb, repo, "--allowed-paths", "**")  # only the state rules stand in the way
    decision, reason = _bash(run_lcb, repo, command)
    assert decision == "deny" and "Next:" in reason, (command, reason)


@pytest.mark.parametrize("command", ALLOWED)
def test_shell_reads_and_ordinary_edits_stay_allowed(tmp_path: Path, run_lcb: Runner, command: str) -> None:
    repo = _repo(tmp_path)
    _triage(run_lcb, repo, "--allowed-paths", "**")
    decision, reason = _bash(run_lcb, repo, command)
    assert decision == "allow", (command, reason)


def test_lcb_writes_state_files_only_under_lcb(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    before = (repo / ".git" / "config").read_bytes()
    rc, out = _lcb(run_lcb, repo, "scope", "lock-tests", "--tests", "tests/**", "--scope", ".git/config")
    assert rc != EXIT_OK and out["code"] == "invalid_path", out
    assert (repo / ".git" / "config").read_bytes() == before


# --- a read of the state next to commands that never name it ---------------------------------------

READ_BESIDE_OTHER_WORK = [
    "git status --porcelain | grep -v '^?? \\.lcb/' | wc -l; python3 tools/check.py --strict",
    "git status --porcelain | grep -v '^?? \\.lcb/'; python3 -m pytest -q 2>&1 | tail -3",
    "cat .lcb/scope.json | head -c 500; python3 -c 'print(1)'",
    "git status --porcelain | sed 's/^/ /'; echo ---; ls -la .lcb/scope.json 2>&1",
    "cd src && git status --porcelain | grep -v .lcb/ | wc -l && python3 -m pytest -q",
]
# The shell carries something from one command to the next, or the command that names the state does not only read.
STATE_REACHED_ACROSS_COMMANDS = [
    "ls .lcb/scope.json; rm -f $_",
    "ls .lcb/scope.json; rm -f ${_}",
    "ls() { rm -f \"$@\"; }; ls .lcb/scope.json",
    "alias ls='rm -f'; ls .lcb/scope.json",
    "command alias ls='rm -f'; ls .lcb/scope.json",
    "source tools/env.sh; ls .lcb/scope.json",
    ". tools/env.sh; ls .lcb/scope.json",
    "PATH=/tmp/fake:$PATH; cat .lcb/scope.json",
    "export PATH=/tmp/fake; cat .lcb/scope.json",
    "cd .lcb; python3 tools/check.py",
    "cd .lcb && rm scope.json",
    "d=.lcb; cat .lcb/scope.json; rm -rf $d",
    "ls .lcb | python3 tools/check.py; echo done",
    "ls .lcb | xargs rm; echo done",
    "cat .lcb/scope.json; python3 tools/check.py .lcb",
    "cat .lcb/scope.json; python3 tools/check.py .l{c,x}b",
    "cat .lcb/scope.json; python3 tools/check.py $(echo .lcb)",
    "ls .git; cd .git; python3 tools/check.py lcb",
    "for f in .lcb/*; do python3 tools/check.py; done",
    "cat .lcb/scope.json; python3 - <<'X'\nprint('.lcb')\nX",
]


@pytest.mark.parametrize("command", READ_BESIDE_OTHER_WORK)
def test_reading_the_state_beside_other_commands_is_allowed(tmp_path: Path, run_lcb: Runner, command: str) -> None:
    repo = _repo(tmp_path)
    _triage(run_lcb, repo, "--allowed-paths", "**")
    assert _bash(run_lcb, repo, command)[0] == "allow", command


@pytest.mark.parametrize("command", STATE_REACHED_ACROSS_COMMANDS)
def test_state_reached_across_commands_is_refused(tmp_path: Path, run_lcb: Runner, command: str) -> None:
    repo = _repo(tmp_path)
    _triage(run_lcb, repo, "--allowed-paths", "**")
    decision, reason = _bash(run_lcb, repo, command)
    assert decision == "deny" and "Next:" in reason, (command, reason)

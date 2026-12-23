"""Unit tests for P4.U1: a sandbox placeholder at lcb's scope state reads as absent state; nothing else does."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import SCRIPTS_DIR, git_run, init_git_repo
from lib import scope_record, triage
from lib.git_ops import write_state_file
from lib.triage import RECORD_FILE, SCOPE_REL, read_active_scope, scope_state

SCOPE = {"lane": "direct", "allowed_paths": ["src/app.py"], "base_ref": "HEAD"}


def _repo(tmp_path: Path) -> Path:
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "# r\n", "src/app.py": "x = 1\n"}).resolve()
    (repo / ".lcb").mkdir()
    return repo


def _record(repo: Path) -> Path:
    return Path(git_run(repo, "rev-parse", "--absolute-git-dir").stdout.strip()) / "lcb"


def _treat_as_placeholder(monkeypatch: pytest.MonkeyPatch, *paths: Path) -> None:
    """Make `is_sandbox_placeholder` accept exactly `paths`, as if the sandbox had bound /dev/null there."""
    wanted = {str(p) for p in paths}
    monkeypatch.setattr(scope_record, "is_sandbox_placeholder", lambda root, rel: str(Path(root) / rel) in wanted)


def test_a_placeholder_scope_file_without_a_record_is_no_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    (repo / SCOPE_REL).write_bytes(b"\n")  # unreadable unless it is a sandbox placeholder
    assert read_active_scope(repo) == {}
    _treat_as_placeholder(monkeypatch, repo / SCOPE_REL)
    assert scope_state(repo) == triage.ScopeState(None, False, None)


def test_a_placeholder_record_is_no_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    _record(repo).write_bytes(b"\n")  # a nonempty regular file is an unusable record
    assert scope_state(repo).tampered
    _treat_as_placeholder(monkeypatch, _record(repo))
    assert scope_state(repo) == triage.ScopeState(None, False, None)
    (repo / SCOPE_REL).write_text(json.dumps(SCOPE), encoding="utf-8")
    assert scope_state(repo) == triage.ScopeState(SCOPE, False, None), "the legacy scope file is read as before"


def test_a_placeholder_scope_file_under_a_record_stays_tampered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    record = _record(repo)
    write_state_file(record.parent, f"{record.name}/{RECORD_FILE}", json.dumps(SCOPE))
    (repo / SCOPE_REL).write_bytes(b"")
    _treat_as_placeholder(monkeypatch, repo / SCOPE_REL)
    state = scope_state(repo)
    assert state.recorded and state.tampered and state.scope and state.scope["lane"] == "stop_for_human"


@pytest.mark.parametrize("kind", ["fifo", "socket", "directory", "newline", "not_json", "json_list"])
def test_anything_else_at_the_scope_file_is_present_but_unreadable(tmp_path: Path, kind: str) -> None:
    repo = _repo(tmp_path)
    path = repo / SCOPE_REL
    if kind == "fifo":
        os.mkfifo(path)  # opening it for reading would block
    elif kind == "socket":
        sock = socket.socket(socket.AF_UNIX)
        try:
            sock.bind(str(path))
        except OSError as exc:  # pragma: no cover - path too long for AF_UNIX
            pytest.skip(f"cannot bind a socket at {path}: {exc}")
        sock.close()
    elif kind == "directory":
        path.mkdir()
    else:
        path.write_text({"newline": "\n", "not_json": "{not json", "json_list": "[]"}[kind], encoding="utf-8")
    state = scope_state(repo)
    assert state.scope == {} and not state.recorded and state.tampered is None, state
    if kind in ("newline", "not_json", "json_list"):
        # A readable regular file: CU-20/L157 carries why its bytes are not a JSON object.
        assert state.malformed, state
    else:
        assert state.malformed is None, state


def test_a_regular_scope_file_without_a_record_is_read_as_before(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert scope_state(repo) == triage.ScopeState(None, False, None)
    (repo / SCOPE_REL).write_text(json.dumps(SCOPE), encoding="utf-8")
    assert read_active_scope(repo) == SCOPE
    os.link(repo / SCOPE_REL, repo / ".lcb" / "hardlink.json")  # a hard-linked legacy file keeps working
    assert read_active_scope(repo) == SCOPE


def test_a_dangling_symlink_at_the_scope_file_is_present_but_unreadable(tmp_path: Path) -> None:
    """A dangling symlink is an existing entry, not an absent scope (CU-06, FOLLOWUPS L167): like a FIFO or
    a directory it reads as `{}`, so the guard refuses it as `invalid_scope` instead of `missing_scope`."""
    repo = _repo(tmp_path)
    (repo / SCOPE_REL).symlink_to(repo / ".lcb" / "no-such-target.json")
    assert scope_state(repo) == triage.ScopeState({}, False, None)


def test_a_symlink_through_a_non_directory_is_present_but_unreadable(tmp_path: Path) -> None:
    """A symlink whose target sits below a regular file (stat: NotADirectoryError) is present but
    unreadable too, not an absent scope."""
    repo = _repo(tmp_path)
    (repo / SCOPE_REL).symlink_to(repo / "README.md" / "under-a-file")
    assert scope_state(repo) == triage.ScopeState({}, False, None)


def test_guard_refuses_a_dangling_scope_as_invalid_and_an_absent_one_as_missing(
    tmp_path: Path, run_lcb: Any
) -> None:
    """End to end: only a truly absent `.lcb/scope.json` is `missing_scope`; a dangling symlink at the same
    path is `invalid_scope` (the FIFO/directory refusal), never "no scope"."""
    repo = _repo(tmp_path)
    (repo / SCOPE_REL).symlink_to(repo / ".lcb" / "no-such-target.json")
    proc = run_lcb("--repo", str(repo), "guard", "--mode", "cli")
    assert proc.returncode == 2, proc.stderr
    assert json.loads(proc.stdout)["code"] == "invalid_scope", proc.stdout
    (repo / SCOPE_REL).unlink()
    proc = run_lcb("--repo", str(repo), "guard", "--mode", "cli")
    assert proc.returncode == 2, proc.stderr
    assert json.loads(proc.stdout)["code"] == "missing_scope", proc.stdout


def _namespaces_work(tmp_path: Path) -> bool:
    if shutil.which("unshare") is None:
        return False
    probe = tmp_path / "ns-probe"
    probe.touch()
    script = f'mount --bind {os.devnull} "{probe}"'
    ok = subprocess.run(["unshare", "-rm", "sh", "-c", script], capture_output=True, check=False).returncode == 0
    probe.unlink()
    return ok


@pytest.mark.parametrize(("source", "expected"), [(os.devnull, None), ("/dev/zero", {})])
def test_a_real_device_at_the_scope_file(tmp_path: Path, source: str, expected: dict[str, object] | None) -> None:
    """Only /dev/null bound over a missing path is a placeholder; /dev/zero there is read as `{}` and never read."""
    if not _namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces to imitate the sandbox")
    repo = _repo(tmp_path)
    scope, record = repo / SCOPE_REL, _record(repo)
    scope.touch()
    record.touch()
    code = (
        f"import sys, json; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); from lib.triage import scope_state; "
        f"s = scope_state(__import__('pathlib').Path({str(repo)!r})); print(json.dumps([s.scope, s.recorded]))"
    )
    script = f'mount --bind "{source}" "{scope}" && mount --bind {os.devnull} "{record}" && exec "$@"'
    proc = subprocess.run(["unshare", "-rm", "sh", "-c", script, "sh", sys.executable, "-c", code],
                          capture_output=True, text=True, timeout=60, check=False)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == [expected, False]

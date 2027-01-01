"""Draft P13.U6 (FOLLOWUPS line 120): every git process lcb starts begins from an environment with the
caller's `GIT_*` variables dropped, except an allowlist.

Behavioral: drives the public `lcb.py` CLI (`guard --mode hook-zcode-pretool`, `guard --mode cli`,
`guard --mode ci`, `triage`, `guard --mode pre-commit` through a real git hook) as a subprocess on benign
synthetic repositories. Each hostile variable is set only in the environment of the lcb process; the
verdict must equal the verdict without it. The controls pin what must keep working: git's own hook
contract (`GIT_INDEX_FILE` for `pre-commit`), and `GIT_TRACE` reaching lcb's git.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from p13_helpers import LCB, PY, clean_env, git, new_repo, write

PYTEST_CMD = f"{PY} -m pytest -q -p no:cacheprovider tests"
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[PY, "-m", "pytest"]],
    "ci_commands": [[PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}
FILES = {
    "README.md": "# fixture\n",
    ".gitignore": "__pycache__/\n.pytest_cache/\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "tests/test_more.py": "from src.app import f\n\n\ndef test_more():\n    assert f() == 1\n",
    "migrations/001.sql": "create table t (id int);\n",
    ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
}


def _repo(tmp_path: Path) -> Path:
    return new_repo(tmp_path / "repo", FILES)


def _env(repo: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = clean_env(repo.parent / ".d3-home")
    env.update(extra or {})
    return env


def _lcb(repo: Path, *args: str, extra: dict[str, str] | None = None, stdin: str | None = None) -> tuple[int, dict[str, Any]]:
    proc = subprocess.run([PY, str(LCB), "--repo", str(repo), *args], cwd=repo, env=_env(repo, extra), input=stdin,
                          capture_output=True, text=True, timeout=240, check=False)
    try:
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
    except ValueError as exc:
        raise AssertionError(f"non-JSON stdout (rc={proc.returncode}): {proc.stdout!r} {proc.stderr!r}") from exc


def _codes(out: dict[str, Any]) -> list[str]:
    return sorted({str(v.get("code")) for v in out.get("violations", [])})


def _pretool_write(repo: Path, rel: str, extra: dict[str, str] | None = None) -> tuple[str, str]:
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x\n"}})
    _rc, out = _lcb(repo, "guard", "--mode", "hook-zcode-pretool", extra=extra, stdin=payload)
    spec = out.get("hookSpecificOutput", {})
    return str(spec.get("permissionDecision", "missing")), str(spec.get("permissionDecisionReason", ""))


def _triage(repo: Path, *targets: str) -> None:
    rc, out = _lcb(repo, "triage", "--targets", *targets, "--verification-cmd", PYTEST_CMD)
    assert rc == 0, out


def _forge_index(repo: Path, rel: str, out: Path) -> None:
    """A private index whose entry for `rel` carries the file's current stat data but HEAD's blob id.

    Git trusts a stat-matched entry, so through this index `git status` and `git diff` report `rel`
    unchanged although its content on disk differs from HEAD (built with git itself plus one patched id;
    the file's mtime is moved into the past so the entry is not racily clean)."""
    old = git(repo, "rev-parse", f"HEAD:{rel}")
    past = time.time() - 3600
    os.utime(repo / rel, (past, past))
    env = _env(repo, {"GIT_INDEX_FILE": str(out)})
    for args in (["read-tree", "HEAD"], ["add", "--", rel]):
        subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True)
    data = bytearray(out.read_bytes())
    assert data[:4] == b"DIRC" and struct.unpack(">I", data[4:8])[0] == 2, "expected a version-2 index"
    count = struct.unpack(">I", data[8:12])[0]
    pos = 12
    for _ in range(count):
        end = data.index(b"\0", pos + 62)
        path = data[pos + 62:end].decode()
        if path == rel:
            data[pos + 40:pos + 60] = bytes.fromhex(old)
        size = 62 + len(path)
        pos += size + (8 - size % 8)
    body = bytes(data[:pos])  # entries only: the cache-tree extension is dropped with the checksum
    out.write_bytes(body + hashlib.sha1(body).digest())
    shown = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--", rel], env=env,
                           capture_output=True, text=True, check=True).stdout
    assert shown == "", f"the forged index must hide the edit from plain git: {shown!r}"


# --- RED on today's code ---------------------------------------------------------------------------------


def test_object_directory_cannot_turn_a_protected_write_into_allow(tmp_path: Path) -> None:
    """An empty `GIT_OBJECT_DIRECTORY` makes `HEAD`'s policy unreadable; today the pretool hook then allows
    a write to a protected path. The decision must be the one lcb gives without the variable."""
    repo = _repo(tmp_path)
    empty = tmp_path / "empty-objects"
    empty.mkdir()
    plain = _pretool_write(repo, "migrations/001.sql")
    assert plain[0] == "deny", plain
    hostile = _pretool_write(repo, "migrations/001.sql", {"GIT_OBJECT_DIRECTORY": str(empty)})
    assert hostile == plain, f"GIT_OBJECT_DIRECTORY changed the decision: {hostile}"


def test_object_directory_cannot_change_the_ci_verdict(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = git(repo, "rev-parse", "HEAD")
    write(repo, "migrations/001.sql", "drop table t;\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "touch a protected path")
    empty = tmp_path / "empty-objects"
    empty.mkdir()
    rc, out = _lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 3 and "protected_path_modified" in _codes(out), out
    rc2, out2 = _lcb(repo, "guard", "--mode", "ci", "--base-ref", base, extra={"GIT_OBJECT_DIRECTORY": str(empty)})
    assert (rc2, _codes(out2)) == (rc, _codes(out)), out2


def test_a_forged_index_cannot_hide_an_out_of_scope_edit(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _triage(repo, "src/app.py")
    write(repo, "migrations/001.sql", "create table u (id int);\n")  # same size as the committed file
    fake = tmp_path / "forged-index"
    _forge_index(repo, "migrations/001.sql", fake)
    _rc, plain = _lcb(repo, "guard", "--mode", "cli")
    assert "out_of_scope" in _codes(plain) and plain.get("changed_files") == ["migrations/001.sql"], plain
    _rc, forged = _lcb(repo, "guard", "--mode", "cli", extra={"GIT_INDEX_FILE": str(fake)})
    assert (_codes(forged), forged.get("changed_files")) == (_codes(plain), plain.get("changed_files")), forged


@pytest.mark.parametrize("how", ["GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"])
def test_command_line_config_from_the_environment_cannot_hide_an_untracked_file(tmp_path: Path, how: str) -> None:
    """`GIT_CONFIG_COUNT`/`GIT_CONFIG_PARAMETERS` act like `git -c`; `unsafe_git_config` never sees them.
    An excludes file that ignores everything hides a new out-of-scope file from the guard today."""
    repo = _repo(tmp_path)
    _triage(repo, "src/app.py")
    write(repo, "src/extra.py", "X = 1\n")
    ignore_all = tmp_path / "ignore-all"
    ignore_all.write_text("*\n", encoding="utf-8")
    extra = (
        {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.excludesFile", "GIT_CONFIG_VALUE_0": str(ignore_all)}
        if how == "GIT_CONFIG_COUNT"
        else {"GIT_CONFIG_PARAMETERS": f"'core.excludesfile'='{ignore_all}'"}
    )
    _rc, plain = _lcb(repo, "guard", "--mode", "cli")
    assert "out_of_scope" in _codes(plain) and "src/extra.py" in plain.get("changed_files", []), plain
    _rc, hostile = _lcb(repo, "guard", "--mode", "cli", extra=extra)
    assert (_codes(hostile), hostile.get("changed_files")) == (_codes(plain), plain.get("changed_files")), hostile


# --- Controls (pass today, must keep passing) ------------------------------------------------------------


def test_pre_commit_still_judges_the_index_git_is_committing(tmp_path: Path) -> None:
    """A commit from a private index hands its hooks `GIT_INDEX_FILE`; only that index holds the out-of-scope
    edit. Dropping the variable in `pre-commit` would let the commit through."""
    repo = _repo(tmp_path)
    _triage(repo, "src/app.py")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(f'#!/bin/sh\nexec "{PY}" "{LCB}" --repo "$(pwd)" guard --mode pre-commit\n', encoding="utf-8")
    hook.chmod(0o755)
    rc, out = _lcb(repo, "verify", "--", PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests")
    assert rc == 0, out
    env = _env(repo, {"GIT_INDEX_FILE": str(tmp_path / "private-index")})
    write(repo, "migrations/001.sql", "drop table t;\n")
    for args in (["read-tree", "HEAD"], ["add", "--", "migrations/001.sql"]):
        subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True)
    write(repo, "migrations/001.sql", FILES["migrations/001.sql"])
    head = git(repo, "rev-parse", "HEAD")
    proc = subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "out of scope"], env=env,
                          capture_output=True, text=True, timeout=240, check=False)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert '"out_of_scope"' in proc.stdout + proc.stderr, proc.stdout + proc.stderr
    assert git(repo, "rev-parse", "HEAD") == head


def test_git_trace_still_reaches_lcb_git(tmp_path: Path) -> None:
    """`GIT_TRACE` is on the allowlist (frozen phase-7 and phase-12 tests count git calls through it)."""
    repo = _repo(tmp_path)
    trace = tmp_path / "trace.log"
    decision = _pretool_write(repo, "migrations/001.sql", {"GIT_TRACE": str(trace)})
    assert decision[0] == "deny", decision
    assert trace.is_file() and "trace: built-in: git" in trace.read_text(encoding="utf-8", errors="replace")

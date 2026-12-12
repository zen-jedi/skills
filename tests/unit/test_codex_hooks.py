"""Unit tests for the Codex CLI hook ABIs (`guard --mode hook-codex-pretool` / `hook-codex-stop`).

Codex CLI 0.176.0-alpha.10 hook contract (from the binary's own embedded input/output JSON
schemas): PreToolUse receives `tool_name`, `tool_input` (the shell tool's `command` is an argv
array), `cwd`, `session_id`, `hook_event_name`; its output schema rejects `permissionDecision:
"allow"` and `continue: false`, so an allow is no output fields and a deny is
`hookSpecificOutput.permissionDecision: "deny"` + a non-empty `permissionDecisionReason`.
Stop receives `cwd`, `session_id`, `last_assistant_message`, `stop_hook_active`; its output
blocks with `decision: "block"` + `reason`. The tests drive the real entrypoint `scripts/lcb.py`
with realistic harmless payloads.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib.git_ops import head_sha

FILES = {
    "README.md": "# r\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "migrations/001.sql": "create table t (id int);\n",
    ".gitignore": "__pycache__/\n.pytest_cache/\n",
}


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo", files=FILES)


def _scope(repo: Path) -> None:
    base = head_sha(repo)
    data = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**", "tests/**"],
        "locked_test_paths": ["tests/test_app.py"],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": base,
        "verification_cmd": f"{sys.executable} -m pytest -q -p no:cacheprovider tests",
        "created_at": "2026-12-01T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
        "targets": ["src/app.py"],
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


def _env() -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE", "CLAUDE_PROJECT_DIR"):
        env.pop(key, None)
    return env


def _lcb(repo: Path, mode: str, payload: dict[str, Any]) -> dict[str, Any]:
    # --no-require-verify as the adapter's hooks.json configures it (receipts checked at verify time).
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "guard", "--mode", mode,
         "--no-require-verify"],
        cwd=repo, input=json.dumps(payload), capture_output=True, text=True, env=_env(), check=False,
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)  # hook modes never fail the harness
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _pretool(repo: Path, tool: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    return _lcb(repo, "hook-codex-pretool", {
        "hook_event_name": "PreToolUse",
        "session_id": "codex-session-1",
        "transcript_path": "/tmp/nonexistent.jsonl",
        "cwd": str(repo),
        "tool_name": tool,
        "tool_input": tool_input,
        "tool_use_id": "toolu_1",
        "turn_id": "turn_1",
        "permission_mode": "default",
    })


def _stop(repo: Path, **extra: Any) -> dict[str, Any]:
    return _lcb(repo, "hook-codex-stop", {
        "hook_event_name": "Stop",
        "session_id": "codex-session-1",
        "transcript_path": "/tmp/nonexistent.jsonl",
        "cwd": str(repo),
        "last_assistant_message": "I edited src/app.py.",
        "stop_hook_active": False,
        "turn_id": "turn_1",
        **extra,
    })


def test_pretool_in_scope_write_is_no_objection(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    out = _pretool(repo, "apply_patch", {"input": "*** Begin Patch\n*** Update File: src/app.py\n@@\n-    return 1\n+    return 2\n*** End Patch\n"})
    assert out == {}, out


def test_pretool_out_of_scope_write_denies_in_codex_shape(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    out = _pretool(repo, "apply_patch", {"input": "*** Begin Patch\n*** Update File: README.md\n@@\n-# r\n+# changed\n*** End Patch\n"})
    spec = out.get("hookSpecificOutput", {})
    assert spec.get("permissionDecision") == "deny", out
    assert "outside allowed_paths" in spec.get("permissionDecisionReason", ""), out
    assert "Next:" in spec.get("permissionDecisionReason", ""), out
    # Codex CLI's PreToolUse output schema rejects these fields.
    assert "continue" not in out and out.get("permissionDecision") != "allow", out


def test_pretool_shell_argv_command_is_judged(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    out = _pretool(repo, "shell", {"command": ["bash", "-lc", "echo x > README.md"]})
    spec = out.get("hookSpecificOutput", {})
    assert spec.get("permissionDecision") == "deny" and "outside allowed_paths" in spec.get(
        "permissionDecisionReason", ""), out


def test_pretool_no_scope_is_no_objection(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _pretool(repo, "shell", {"command": ["echo", "hi"]}) == {}


def test_stop_clean_tree_is_no_objection(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    assert _stop(repo) == {}


def test_stop_violation_blocks_with_reason(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / "README.md").write_text("# changed out of scope\n", encoding="utf-8")
    out = _stop(repo)
    assert out.get("decision") == "block", out
    assert "Next:" in out.get("reason", ""), out


def test_stop_no_scope_is_no_objection(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _stop(repo) == {}

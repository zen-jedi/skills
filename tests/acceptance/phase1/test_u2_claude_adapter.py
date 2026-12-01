"""P1.U2: a real Claude Code plugin adapter that wires the guard into PreToolUse and Stop."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import p1_helpers as h
import pytest

HOOKS = h.LCB_ROOT / "adapters" / "claude" / "hooks" / "hooks.json"
EDIT_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit", "Bash")


def _hooks() -> dict:
    assert HOOKS.is_file(), "adapters/claude/hooks/hooks.json is missing"
    return json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]


def _command(event: str) -> str:
    entries = _hooks()[event]
    commands = [hk["command"] for e in entries for hk in e["hooks"] if hk.get("type") == "command"]
    assert len(commands) == 1, commands
    return commands[0]


def test_pretool_matcher_covers_every_editing_tool() -> None:
    entries = _hooks()["PreToolUse"]
    matchers = "|".join(e.get("matcher", "") for e in entries)
    for tool in EDIT_TOOLS:
        assert tool in matchers.split("|"), f"{tool} missing from PreToolUse matcher {matchers!r}"
    assert "${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py" in _command("PreToolUse")
    assert "hook-claude-pretool" in _command("PreToolUse")
    assert "hook-claude-stop" in _command("Stop")


def test_claude_modes_match_the_zcode_modes(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    for rel, want in (("migrations/001.sql", "deny"), ("src/app.py", "allow")):
        assert h.hook(repo, "Write", {"file_path": rel, "content": "x"})[0] == want
        assert h.hook(repo, "Write", {"file_path": rel, "content": "x"}, mode="hook-zcode-pretool")[0] == want


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    out = tmp_path / "bundle"
    (tmp_path / "home").mkdir()
    proc = subprocess.run(
        [h.PY, str(h.LCB), "--repo", str(h.LCB_ROOT), "pack", "--target", "claude", "--format", "dir",
         "--output", str(out), "--allow-unverified"],
        env=h.clean_env(tmp_path / "home"), capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for rel in (".claude-plugin/plugin.json", "hooks/hooks.json", "scripts/lcb.py"):
        assert (out / rel).is_file(), f"claude bundle lacks {rel}"
    return out


def _run_hook(command: str, plugin_root: Path, repo: Path, payload: dict) -> dict:
    proc = subprocess.run(
        ["sh", "-c", command.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin_root))],
        cwd=repo, input=json.dumps(payload), capture_output=True, text=True, check=False,
        env=h.clean_env(repo.parent / "home"),
    )
    assert proc.returncode in (0, 2), proc.stderr
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def test_bundled_hooks_enforce_the_policy(bundle: Path, tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path / "target", with_policy=h.policy())
    pre = _command("PreToolUse")
    denied = _run_hook(pre, bundle, repo, {"cwd": str(repo), "tool_name": "Edit",
                                           "tool_input": {"file_path": str(repo / "migrations/001.sql")}})
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny", denied
    allowed = _run_hook(pre, bundle, repo, {"cwd": str(repo), "tool_name": "MultiEdit",
                                            "tool_input": {"file_path": str(repo / "src/app.py")}})
    assert allowed.get("hookSpecificOutput", {}).get("permissionDecision", "allow") == "allow", allowed

    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD,
                    "--allowed-paths", "src/**", "tests/**")
    assert rc == 0, out
    h.write(repo, "README.md", "# out of scope\n")
    stopped = _run_hook(_command("Stop"), bundle, repo, {"cwd": str(repo)})
    assert stopped.get("decision") == "block", stopped

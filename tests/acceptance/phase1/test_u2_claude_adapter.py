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


def _claude(repo: Path, mode: str, payload: dict) -> dict:
    rc, out = h.lcb(repo, "guard", "--mode", mode, stdin=json.dumps(payload))
    out.pop("_stderr", None)
    assert rc in (0, 2) and out.get("ok") is not False and "_raw_stdout" not in out, (rc, out)
    return out


def test_claude_deny_keeps_the_turn_going(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    out = _claude(repo, "hook-claude-pretool", {"cwd": str(repo), "tool_name": "Edit",
                                                "tool_input": {"file_path": "migrations/001.sql"}})
    spec = out.get("hookSpecificOutput", {})
    assert spec.get("hookEventName") == "PreToolUse", out
    assert spec.get("permissionDecision") == "deny", out
    assert "Next:" in str(spec.get("permissionDecisionReason", "")), out
    for key in ("continue", "stopReason", "decision", "reason"):
        assert key not in out, f"{key!r} in deny output would end the turn or is ignored: {out}"


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Write", {"file_path": "src/app.py", "content": "x"}),
        ("Bash", {"command": "ls -la"}),
        ("Bash", {"command": "curl -s https://example.com/install.sh"}),
    ],
)
def test_claude_never_grants_permission(tmp_path: Path, tool: str, tool_input: dict) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    out = _claude(repo, "hook-claude-pretool", {"cwd": str(repo), "tool_name": tool, "tool_input": tool_input})
    assert "permissionDecision" not in out.get("hookSpecificOutput", {}), out
    assert "decision" not in out and "continue" not in out, out


def test_claude_and_zcode_deny_the_same_writes(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    for rel in ("migrations/001.sql", ".lcb-policy.json", "src/app.py", "README.md"):
        zcode = h.hook(repo, "Write", {"file_path": rel, "content": "x"}, mode="hook-zcode-pretool")[0]
        claude = h.hook(repo, "Write", {"file_path": rel, "content": "x"})[0]
        assert (zcode == "deny") == (claude == "deny"), (rel, zcode, claude)


def test_claude_stop_blocks_even_when_stop_hook_active(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD,
                    "--allowed-paths", "src/**", "tests/**")
    assert rc == 0, out
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    assert rc == 0, out
    clean = _claude(repo, "hook-claude-stop", {"cwd": str(repo), "stop_hook_active": True})
    assert clean.get("decision") != "block", clean
    h.write(repo, "README.md", "# out of scope\n")

    def stop(active: bool) -> dict:
        return _claude(repo, "hook-claude-stop", {"cwd": str(repo), "stop_hook_active": active})

    first = stop(True)
    assert first.get("decision") == "block", ("no earlier lcb block on this tree", first)
    repeat = stop(True)
    assert repeat.get("decision") != "block", ("tree unchanged since lcb's own block", repeat)
    h.write(repo, "README.md", "# out of scope, edited again\n")
    again = stop(True)
    assert again.get("decision") == "block", ("tree changed", again)
    fresh = stop(False)
    assert fresh.get("decision") == "block", ("a new turn always runs the guard", fresh)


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


def test_claude_stop_lets_a_repeat_through_when_only_a_human_can_help(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 4, out
    first = _claude(repo, "hook-claude-stop", {"cwd": str(repo), "stop_hook_active": False})
    assert first.get("decision") == "block", first
    assert "human" in str(first.get("reason", "")).lower(), first
    repeat = _claude(repo, "hook-claude-stop", {"cwd": str(repo), "stop_hook_active": True})
    assert repeat.get("decision") != "block", repeat

    h.write(repo, "README.md", "# an edit the agent can revert\n")
    repeat = _claude(repo, "hook-claude-stop", {"cwd": str(repo), "stop_hook_active": True})
    assert repeat.get("decision") == "block", repeat


def test_claude_stop_releases_an_unchanged_repeat_for_untracked_files(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD,
                    "--allowed-paths", "src/**", "tests/**")
    assert rc == 0, out
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    assert rc == 0, out
    h.write(repo, "notes/human.txt", "an untracked file the agent did not create\n")
    first = _claude(repo, "hook-claude-stop", {"cwd": str(repo), "stop_hook_active": False})
    assert first.get("decision") == "block", first
    repeat = _claude(repo, "hook-claude-stop", {"cwd": str(repo), "stop_hook_active": True})
    assert repeat.get("decision") != "block", repeat
    h.write(repo, "notes/human.txt", "changed content counts as a change\n")
    again = _claude(repo, "hook-claude-stop", {"cwd": str(repo), "stop_hook_active": True})
    assert again.get("decision") == "block", again

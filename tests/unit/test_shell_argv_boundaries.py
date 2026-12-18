"""The shell reader must see the argument boundaries the host supplied."""

from __future__ import annotations

import json
import shlex

import pytest

from conftest import init_git_repo
from lib.host_protocol import _shell_command_from_input


@pytest.mark.parametrize("key", ["command", "CommandLine", "cmd"])
@pytest.mark.parametrize(
    "argv",
    [
        ["bash", "-lc", "touch src/two.py"],
        ["sh", "-c", 'touch "$1"', "", "src/second file.py"],
        ["env", "A=two words", "touch", "src/it's cold.py"],
        ["printf", "%s", "a\nb", "", ">", "|", "#", "$HOME"],
        ["touch", "src/one.py"],
    ],
)
def test_shell_reader_receives_intact_arguments(key, argv):
    decoded = _shell_command_from_input({key: argv}, argv_lists=True)
    assert shlex.split(decoded) == argv
    assert _shell_command_from_input({key: argv}) == ""
    assert _shell_command_from_input({key: decoded}, argv_lists=True) == decoded


@pytest.mark.parametrize("tool", ["shell", "local_shell"])
@pytest.mark.parametrize(
    ("command", "deny"),
    [
        (["bash", "-lc", "touch notes.md"], True),
        (["sh", "-c", 'touch "$1"', "task", "notes.md"], True),
        (["bash", "-lc", "touch 'notes file.md'"], True),
        (["bash", "-lc", "touch src/two.py"], False),
        (["touch", "src/second file.py"], False),
        (["bash", "-lc", "cat notes.md"], False),
        (["bash", "-lc", "echo x > notes.md"], True),
        (["bash", "-lc", "touch src/file\x00.py"], True),
    ],
)
def test_codex_pretool_judges_the_whole_command(tmp_path, run_lcb, tool, command, deny):
    repo = init_git_repo(tmp_path / "repo", files={"src/a.py": "a=1\n", "notes.md": "# notes\n"})
    result = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "src/a.py",
        "--allowed-paths",
        "src/**",
        "--verification-cmd",
        "pytest",
    )
    assert result.returncode == 0, result.stdout
    payload = {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(repo), "hook_event_name": "PreToolUse"}
    proc = run_lcb("--repo", str(repo), "guard", "--mode", "hook-codex-pretool", stdin=json.dumps(payload), cwd=repo)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    if deny:
        decision = out["hookSpecificOutput"]
        assert decision["permissionDecision"] == "deny"
        assert "Next:" in decision["permissionDecisionReason"]
    else:
        assert out == {}

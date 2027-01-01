"""Scoped Bash output paths must retain quoting and directory context."""
from __future__ import annotations

import json
from argparse import Namespace

import pytest

from conftest import git_run, init_git_repo
from lib import guard


@pytest.fixture(scope="module")
def checkout(tmp_path_factory):
    root = init_git_repo(tmp_path_factory.mktemp("pwd") / "repo", files={
        "src/a.py": "a", "src/sub/note 1": "b", "docs/out": "c", "tests/test_lock.py": "d",
        ".gitignore": ".lcb/\n",
    })
    (root / "alias").symlink_to("src", target_is_directory=True)
    (root / "src/external").symlink_to("../docs", target_is_directory=True)
    git_run(root, "add", "-A")
    git_run(root, "commit", "-m", "links")
    (root / ".lcb").mkdir(exist_ok=True)
    (root / ".lcb/scope.json").write_text(json.dumps({
        "schema_version": "1.0", "lane": "direct", "allowed_paths": ["src/**", "tests/**"],
        "locked_test_paths": ["tests/test_lock.py"], "locked_tests_base_ref": None, "max_nontest_files": 10,
        "base_ref": git_run(root, "rev-parse", "HEAD").stdout.strip(), "targets": ["src/a.py"],
        "verification_cmd": "python3 -m pytest", "stop_criteria_triggered": [], "wave_id": None,
        "created_at": "2026-12-15T00:00:00Z",
    }))
    return root


@pytest.fixture
def decide(checkout, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(checkout))
    monkeypatch.delenv("CDPATH", raising=False)

    def run(command, *, cwd=checkout, tool="Bash", extra=None):
        args = Namespace(mode="hook-claude-pretool", repo=str(checkout), scope=".lcb/scope.json", base_ref=None)
        payload = {"tool_name": tool, "tool_input": {"command": command}}
        if extra:
            payload["tool_input"].update(extra)
        if cwd is not None:
            payload["cwd"] = str(cwd)
        monkeypatch.setattr(guard, "_read_hook_stdin", lambda: (payload, None))
        response = guard._pretool_decision(args)
        if not response:
            return None
        result = response["hookSpecificOutput"]
        assert result["permissionDecision"] == "deny"
        return result["permissionDecisionReason"]
    return run


@pytest.mark.parametrize("command", [
    'echo ok > "$PWD/src/a.py"',
    'printf ok >> "${PWD}/src/sub/note 1"',
    'cd src && echo ok > "$PWD/a.py"',
    'cd alias && echo ok > "${PWD}/a.py"',
    'echo ok > src/a.py',
])
def test_known_directory(decide, command):
    assert decide(command) is None


@pytest.mark.parametrize("command", [
    "echo ok > '$PWD/src/a.py'",
    r'echo ok > "\$PWD/src/a.py"',
    'echo ok > "$PWD/docs/out"',
    'echo ok > "$PWD/src/external/out"',
    'echo ok > "$PWD/src/../docs/out"',
    'echo ok > "$PWD/src/$file"',
    'echo ok > "$PWD/src/*.py"',
    'echo ok > "$PWD/src/a.py" > docs/out',
    'echo ok > "$PWD/src/incomplete',
    'PWD="$PWD/docs"; echo ok > "$PWD/src/a.py"',
    'unset PWD; echo ok > "$PWD/src/a.py"',
    'cd docs && echo ok > "$PWD/src/a.py"',
    'cd src || echo ok > "$PWD/a.py"',
    'cd src; echo ok > "$PWD/a.py"',
    'cd "$where" && echo ok > "$PWD/a.py"',
    'cd src && cd sub && echo ok > "$PWD/note 1"',
    'echo ok > "$PWD/.lcb/scope.json"',
    'echo ok > "$PWD/.git/config"',
    'printf ok > "$PWD/src/a.py" &',
])
def test_ambiguous_or_forbidden(decide, command):
    assert decide(command)


def test_check_actual_locked_path(decide):
    reason = decide('echo ok > "$PWD/tests/test_lock.py"')
    assert reason and "locked test" in reason and "tests/test_lock.py" in reason


def test_directory_must_be_confirmed(decide, checkout):
    cmd = 'echo ok > "$PWD/src/a.py"'
    assert decide(cmd, cwd=None)
    assert decide(cmd, cwd=checkout / "gone")
    assert decide(cmd, cwd=checkout.parent)
    assert decide(cmd, tool="shell")
    assert decide(cmd, extra={"cwd": "docs"})
    assert decide(cmd, extra={"workdir": "docs"})
    assert decide(cmd, cwd=checkout / "src/a.py")
    assert decide('echo ok > "$PWD/a.py"', cwd=checkout / "src") is None


def test_directory_search_is_ambiguous(decide, monkeypatch):
    monkeypatch.setenv("CDPATH", "docs")
    assert decide('cd src && echo ok > "$PWD/a.py"')


@pytest.mark.parametrize(("restriction", "reason"), [
    ({"lane": "stop_for_human"}, "stop_for_human"),
    ({"max_nontest_files": 0}, "cap 0"),
])
def test_stop_and_quota_still_apply(decide, monkeypatch, restriction, reason):
    load = guard._load_hook_scope_and_policy

    def restricted(*args):
        scope, policy, check = load(*args)
        return {**scope, **restriction}, policy, check

    monkeypatch.setattr(guard, "_load_hook_scope_and_policy", restricted)
    assert reason in decide('echo ok > "$PWD/src/a.py"')

"""debt-w10 wave: the two FOLLOWUPS items fixed in this branch (lines 317 and 319)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import init_git_repo

PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]

# Item 1 (FOLLOWUPS 317): the repository carries an lcb root marker, so `--project-root` below it makes
# `require_project_at_lcb_root` refuse before any stop handler runs (`_hook_failure` answers).
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [PYTEST],
    "ci_commands": [PYTEST],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}
ROOTED_FILES = {
    "README.md": "# fixture\n",
    "src/app.py": "def f():\n    return 1\n",
    ".lcb-policy.json": json.dumps(POLICY),
}

# Item 2 (FOLLOWUPS 319): the debt-w4 fixture shape, a scope whose src/x.sql hard-links migrations/001.sql.
SCOPED_FILES = {
    "README.md": "# fixture\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "migrations/001.sql": "create table t (id int);\n",
}

HOSTS = {
    "hook-stop": "Antigravity",
    "hook-zcode-stop": "ZCode",
    "hook-codex-stop": "the harness",
    "hook-claude-stop": "Claude Code",
    "hook-opencode-stop": "OpenCode",
    "hook-gemini-stop": "the harness",
}


def _below_lcb_root(tmp_path: Path) -> tuple[Path, Path]:
    """(repository, directory below it): `--project-root` on the directory refuses before the handler."""
    repo = init_git_repo(tmp_path / "repo", files=ROOTED_FILES)
    sub = repo / "src" / "nested"
    sub.mkdir(parents=True)
    return repo, sub


def _stop_hook(
    run_lcb,
    repo: Path,
    sub: Path,
    mode: str,
    payload: str,
    *,
    claude: bool = False,
) -> dict[str, Any]:
    """Run `mode`'s stop hook over `payload`; the pre-handler refusal answers, so the handler never runs."""
    env = {"CLAUDE_PROJECT_DIR": str(sub)} if claude else None  # claude modes ignore `--project-root`
    res = run_lcb(
        "--repo", str(repo), "guard", "--mode", mode, "--project-root", str(sub), "--no-require-verify",
        stdin=payload, env=env,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads(res.stdout)


def _failure_answer(mode: str, repo: Path, sub: Path) -> dict[str, Any]:
    """Today's exact `_hook_failure` answer for the `project_below_lcb_root` refusal (the pinned control)."""
    host = HOSTS[mode]
    reason = (
        f"{host} was started in {sub}, below the lcb-managed repository {repo}; lcb guards a session only "
        f"when it starts at the repository root, so every edit is denied. Next: stop and ask a human to "
        f"restart {host} in {repo}"
    )
    return {"decision": "continue" if mode == "hook-stop" else "block", "reason": reason}


# --- FOLLOWUPS line 317: a repeated stop is released on the hook-failure path --------------------------------


@pytest.mark.parametrize(
    "mode,flags,expected",
    [
        ("hook-stop", {"continuationActive": True}, {"decision": "allow"}),
        ("hook-zcode-stop", {"stop_hook_active": True}, {}),
        ("hook-zcode-stop", {"stopHookActive": True}, {}),
        ("hook-codex-stop", {"stop_hook_active": True}, {}),
        ("hook-codex-stop", {"stopHookActive": True}, {}),
        ("hook-opencode-stop", {"continuationActive": True}, {"decision": "allow"}),
        ("hook-opencode-stop", {"stop_hook_active": True}, {"decision": "allow"}),
        ("hook-opencode-stop", {"stopHookActive": True}, {"decision": "allow"}),
    ],
)
def test_a_repeated_stop_is_released_on_the_hook_failure_path(
    tmp_path: Path, run_lcb, mode: str, flags: dict[str, Any], expected: dict[str, Any]
) -> None:
    """A pre-handler refusal answers exactly what the mode's own stop handler answers a repeated stop
    (`{"decision": "allow"}` for hook-stop/hook-opencode-stop, `{}` for the ZCode/Codex modes);
    on 40331b0 it answered `continue`/`block` whatever the flags said."""
    repo, sub = _below_lcb_root(tmp_path)
    out = _stop_hook(run_lcb, repo, sub, mode, json.dumps({"cwd": str(sub), **flags}), claude=mode.startswith("hook-claude-"))
    assert out == expected, out


@pytest.mark.parametrize("mode", sorted(HOSTS))
def test_without_a_repeat_flag_the_refusal_keeps_today_answer(tmp_path: Path, run_lcb, mode: str) -> None:
    """The control: no flag in the payload, and the refusal answers today's exact text."""
    repo, sub = _below_lcb_root(tmp_path)
    out = _stop_hook(run_lcb, repo, sub, mode, json.dumps({"cwd": str(sub)}), claude=mode.startswith("hook-claude-"))
    assert out == _failure_answer(mode, repo, sub), out


@pytest.mark.parametrize(
    "mode,flags",
    [
        ("hook-stop", {"stop_hook_active": True}),
        ("hook-zcode-stop", {"continuationActive": True}),
        ("hook-gemini-stop", {"stop_hook_active": True}),
        ("hook-gemini-stop", {"stopHookActive": True}),
        ("hook-gemini-stop", {"continuationActive": True}),
        ("hook-claude-stop", {"stop_hook_active": True}),
        ("hook-claude-stop", {"stopHookActive": True}),
    ],
)
def test_flags_the_mode_does_not_honour_keep_the_failure_answer(
    tmp_path: Path, run_lcb, mode: str, flags: dict[str, Any]
) -> None:
    """Each mode honours exactly its own handler's flag set: `hook-stop` reads only `continuationActive`,
    the ZCode modes only `stop_hook_active`/`stopHookActive`, and `hook-claude-stop`/`hook-gemini-stop`
    keep blocking a repeated stop (Claude's handler releases one only for a missing repository, an
    unchanged tree or a human-only violation; `tests/unit/test_sandbox.py` pins the same), so their
    failure path never releases."""
    repo, sub = _below_lcb_root(tmp_path)
    out = _stop_hook(run_lcb, repo, sub, mode, json.dumps({"cwd": str(sub), **flags}), claude=mode.startswith("hook-claude-"))
    assert out == _failure_answer(mode, repo, sub), out


def test_an_unparsable_payload_keeps_the_failure_answer(tmp_path: Path, run_lcb) -> None:
    """A payload that does not parse has no flags to honour, so the refusal keeps today's answer."""
    repo, sub = _below_lcb_root(tmp_path)
    out = _stop_hook(run_lcb, repo, sub, "hook-stop", "not json at all")
    assert out == _failure_answer("hook-stop", repo, sub), out


def test_a_pretool_refusal_still_denies(tmp_path: Path, run_lcb) -> None:
    """Pretool modes are unchanged: the same refusal still denies, whatever the payload says."""
    repo, sub = _below_lcb_root(tmp_path)
    payload = json.dumps({"cwd": str(sub), "tool_name": "Bash", "tool_input": {"command": "true"}, "stop_hook_active": True})
    res = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", "--project-root", str(sub), stdin=payload)
    assert res.returncode == 0, res.stdout + res.stderr
    out = json.loads(res.stdout)
    decision = str(out.get("hookSpecificOutput", {}).get("permissionDecision"))
    assert decision == "deny" and "below the lcb-managed repository" in str(out), out


# --- FOLLOWUPS line 319: a multiedit delete of an edited path is a content write -----------------------------


def _scoped_hardlink_repo(tmp_path: Path, run_lcb) -> Path:
    """A repo under an active direct-lane scope whose src/x.sql is a hard link of migrations/001.sql."""
    repo = init_git_repo(tmp_path / "repo", files=SCOPED_FILES)
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--locked-tests", "tests/test_app.py", "--verification-cmd", " ".join(PYTEST),
    )
    assert res.returncode == 0, res.stdout + res.stderr
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    return repo


def _multiedit(run_lcb, repo: Path, tool_input: dict[str, Any]) -> tuple[str, str]:
    """The permissionDecision (and reason) of a zcode PreToolUse hook for a multiedit payload."""
    payload = json.dumps({"cwd": str(repo), "tool_name": "multiedit", "tool_input": tool_input})
    res = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    out = json.loads(res.stdout)
    hook = out.get("hookSpecificOutput", {})
    return str(hook.get("permissionDecision")), str(hook.get("permissionDecisionReason", ""))


DELETE_PATCH = "*** Begin Patch\n*** Delete File: src/x.sql\n*** End Patch\n"


def test_multiedit_edited_paths_count_as_updates_for_the_delete_targets() -> None:
    """A multiedit payload's edited path (`filePath`, `notebook_path`, `edits[]`) makes a Delete header
    for it a content write, not a removal (on 40331b0 the multiedit keys were not counted)."""
    from lib.host_protocol import _apply_patch_delete_targets

    assert _apply_patch_delete_targets({"patch": DELETE_PATCH}) == {"src/x.sql"}
    assert _apply_patch_delete_targets({"patch": DELETE_PATCH, "filePath": "src/x.sql"}) == set()
    assert _apply_patch_delete_targets({"patch": DELETE_PATCH, "notebook_path": "src/x.sql"}) == set()
    assert _apply_patch_delete_targets({"patch": DELETE_PATCH, "edits": [{"filePath": "src/x.sql"}]}) == set()
    assert _apply_patch_delete_targets({"patch": DELETE_PATCH, "edits": [{"path": "src/x.sql"}]}) == set()


def test_multiedit_delete_of_an_edited_hardlinked_file_is_refused(tmp_path: Path, run_lcb) -> None:
    """End to end: a multiedit payload that edits src/x.sql and also deletes it rewrites the content in
    place, so the hard-link refusal must fire (on 40331b0 the delete skipped it and the call was allowed)."""
    repo = _scoped_hardlink_repo(tmp_path, run_lcb)
    tool_input = {"filePath": "src/x.sql", "edits": [{"oldText": "a", "newText": "b"}], "patch": DELETE_PATCH}
    decision, reason = _multiedit(run_lcb, repo, tool_input)
    assert decision == "deny" and "hard link" in reason and "Next:" in reason, (decision, reason)


def test_the_same_multiedit_without_the_delete_keeps_today_answer(tmp_path: Path, run_lcb) -> None:
    """The control: an edit-only multiedit of the hard-linked file was already refused, and still is."""
    repo = _scoped_hardlink_repo(tmp_path, run_lcb)
    tool_input = {"filePath": "src/x.sql", "edits": [{"oldText": "a", "newText": "b"}]}
    decision, reason = _multiedit(run_lcb, repo, tool_input)
    assert decision == "deny" and "hard link" in reason and "Next:" in reason, (decision, reason)

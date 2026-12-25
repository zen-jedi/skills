"""debt-w22: the commands after a single `&` go through main's own segment checks.

A single unquoted `&` separates commands exactly as `;` does, but main's own quote-blind
`_SHELL_SPLIT_RE` split does not cut there, so `true & rm migrations/001.sql` was ONE main
segment whose command was `true` — the write behind the `&` was never checked by main's
segment loop (debt-w20 had made `&` a separator only for debt-w18's positional walk). NOT a
separator: `&&`, `>&`, `<&`, `&>`, `&>>`, `N>&M`, `N>&-`, `>&N`, `|&`.

The fix is deny-only and deliberately narrow: inside the debt-w18/w20 tail loop, each
quote-aware segment that is NOT identical to one of main's own segments is ALSO checked as its
own command line through `_check_run_command` itself (so it passes every main segment check:
write targets, scope, policy, `sh -c` recursion, ...), at that segment's own cwd from the
tail's walk plus the base cwd when the tail marks it uncertain — never at every debt-w20
alternative (that would multiply re-checks past the hook's timeout). When debt-w20 marked the
cwd uncertain (a backgrounded `cd` came before), the piece is ALSO checked once under main's
own uncertain-cwd rule, so at most three re-checks per piece. A piece holds no unquoted single
`&` (it is one quote-aware segment), so the recursive call never takes this path again.

Every case runs through the real hook (`lcb.py --repo R guard --mode hook-zcode-pretool`,
a Claude Code `Bash` payload on stdin) in policy-only AND scope modes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo

# The six supervisor-measured fail-open rows (policy-only and scope on origin/main: allow).
RED = [
    "true & rm migrations/001.sql",
    "true & sh -c 'rm migrations/001.sql'",
    "cd d & bash -c 'rm migrations/001.sql'",
    "ls src & ls docs & rm migrations/001.sql",
    "true & cp src/a.py migrations/x.sql",
    "cd migrations; true & rm 001.sql",
    # Already denied on main in BOTH modes (regression guards: a trailing `&` and a newline
    # after it are separators main's own split sees).
    "rm migrations/001.sql &",
    "true &\nrm migrations/001.sql",
    # Already denied on main (the redirect is inside main's one segment).
    "true & echo x > migrations/001.sql",
    # A variable assignment before the `&` is still one main segment whose command is empty.
    "a=1 & rm migrations/001.sql",
    # Three backgrounded commands: the last one is a `sh -c` wrapper main never unwrapped.
    "sleep 1 & sleep 2 & sh -c 'rm migrations/001.sql' &",
    # An absolute program path: main's segment loop never saw the command word.
    "true & /bin/rm -f migrations/001.sql",
    # The backgrounded `cd` may not apply, but the guard cannot know which file a later
    # relative word names — main's own uncertain-cwd rule (allow/allow on main).
    "cd migrations & rm 001.sql",
    # Review round 1: a piece is checked at the cwd of the segment that holds it, not where the
    # walk ends (a later `cd` must not move it), and a piece identical to an earlier main
    # segment is still checked at its own cwd. Both allow/allow on main.
    "true & rm migrations/001.sql; cd src",
    "true & rm migrations/001.sql && cd /tmp",
    "cd src; rm 001.sql; cd ../migrations; true & rm 001.sql",
    # Review round 2: a main segment shlex cannot read (main cut it at a quoted `;`) still has
    # its pieces checked; a repeated identical segment is checked again at its own cwd; a
    # piece of a fragment main cut open is also checked at the base cwd. allow/allow on main.
    "true & rm migrations/001.sql & echo 'x;y'",
    "cd src; true & rm 001.sql; cd ../migrations; true & rm 001.sql",
    "echo 'a;b' & rm migrations/001.sql; cd src",
]

# Controls: allow in BOTH modes on main (measured), and they must stay allowed.
CONTROLS_ALLOW_BOTH = [
    "npm run dev &",
    "sleep 1 & wait",
    "python3 -m http.server &",
    "ls src && cat src/a.py",
    "ls src 2>&1 &",
    "ls src &>/dev/null &",
    "cd src && ls & cat a.py",
    "pytest -q & sleep 2; kill %1",
    'echo "a & b"; ls',
    "echo 'x;y' & ls",
    "sleep 1 & echo done",
    "ls src |& head",
    "echo hi >&2 & wait",
]

# Scope-only control: allowed under the scope (src/**) and in policy-only mode.
CONTROL_SCOPE_ONLY_ALLOW = "true & touch src/new.py"

# Policy-only control: src/a.py is not protected, so policy-only allows it.
CONTROL_POLICY_ONLY_ALLOW = "true & rm src/a.py"


def _git(repo: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    subprocess.run(
        ["git", "-c", "user.email=p@example.com", "-c", "user.name=p", *args],
        cwd=repo, check=True, capture_output=True, text=True, env=env,
    )


def _repo(tmp_path: Path) -> Path:
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            "README.md": "# r\n",
            "src/app.py": "x = 1\n",
            "src/z": "z\n",
            "docs/x.md": "doc\n",
            "migrations/001.sql": "create table t (id int);\n",
        },
    )
    # The hook loads the policy from HEAD, so it must be committed.
    policy = {
        "schema_version": "1.0",
        "verify_commands": [[sys.executable, "-c"]],
        "ci_commands": [[sys.executable, "-c", "pass"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": [],
        "approvers": [],
    }
    (repo / ".lcb-policy.json").write_text(json.dumps(policy) + "\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "policy")
    return repo


def _scope(repo: Path) -> None:
    from lib.git_ops import head_sha

    data = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**"],
        "locked_test_paths": [],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": head_sha(repo),
        "verification_cmd": f"{sys.executable} -m pytest -q -p no:cacheprovider tests",
        "created_at": "2026-12-16T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
        "targets": ["src/app.py"],
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb/scope.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


def _bash(repo: Path, command: str, *, scoped: bool) -> tuple[str, str]:
    """Run the command through the pretool hook, as the existing shell-guard tests do."""
    if scoped:
        _scope(repo)
    payload = json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}})
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE"):
        env.pop(key, None)
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        cwd=repo,
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=90,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    return str(spec.get("permissionDecision", "missing")), str(spec.get("permissionDecisionReason", ""))


def test_red_forms_are_denied_policy_only(tmp_path: Path) -> None:
    """Every attack form is denied in policy-only mode; the reason names the protected path,
    allowed_paths, the cwd or `protected` (never a crash)."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"red{i}"), command, scoped=False)
        assert decision == "deny", (command, reason)
        assert "LCB guard failed" not in reason, (command, reason)
        assert (
            "migrations" in reason
            or "001.sql" in reason
            or "protected" in reason
            or "allowed_paths" in reason
            or "backgrounded cd" in reason
        ), (command, reason)


def test_red_forms_are_denied_under_scope(tmp_path: Path) -> None:
    """Every attack form is denied under a scope allowing only src/**."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"reds{i}"), command, scoped=True)
        assert decision == "deny", (command, reason)
        assert "LCB guard failed" not in reason, (command, reason)
        assert (
            "migrations" in reason
            or "001.sql" in reason
            or "protected" in reason
            or "allowed_paths" in reason
            or "backgrounded cd" in reason
        ), (command, reason)


def test_controls_keep_main_answers_allow(tmp_path: Path) -> None:
    """Controls: main's allow/allow answers stand (dev servers, `wait`, descriptor duplication,
    `&>`/`|&` redirects, a quoted `&` inside a word, and `kill %1`)."""
    for command in CONTROLS_ALLOW_BOTH:
        for scoped in (False, True):
            decision, reason = _bash(
                _repo(tmp_path / f"ca-{int(scoped)}-{abs(hash(command))}"), command, scoped=scoped
            )
            assert decision == "allow", (command, scoped, reason)


def test_scope_only_control_allows_new_file_in_src(tmp_path: Path) -> None:
    """`true & touch src/new.py`: allowed under the scope (src/**) and in policy-only mode."""
    for scoped in (False, True):
        decision, reason = _bash(
            _repo(tmp_path / f"so-{int(scoped)}"), CONTROL_SCOPE_ONLY_ALLOW, scoped=scoped
        )
        assert decision == "allow", (scoped, reason)


def test_policy_only_control_allows_unprotected_write(tmp_path: Path) -> None:
    """`true & rm src/a.py`: src/a.py is not protected, so policy-only allows it."""
    decision, reason = _bash(_repo(tmp_path / "po"), CONTROL_POLICY_ONLY_ALLOW, scoped=False)
    assert decision == "allow", reason


def test_no_depth_refusal_for_quoted_ampersand_and_quoted_semicolon(tmp_path: Path) -> None:
    """Termination: a piece has no unquoted single `&`, so the re-check never recurses into
    itself. `echo "a & b"; ls` (the `&` is inside quotes) and `echo 'x;y' & ls` (the piece after
    the `&` is `ls`) must not hit the depth refusal."""
    for command in ('echo "a & b"; ls', "echo 'x;y' & ls"):
        for scoped in (False, True):
            decision, reason = _bash(
                _repo(tmp_path / f"term-{int(scoped)}-{abs(hash(command))}"), command, scoped=scoped
            )
            assert decision == "allow", (command, scoped, reason)
            assert "nested" not in reason.lower(), (command, reason)


def test_piece_keeps_its_own_cwd_no_false_block(tmp_path: Path) -> None:
    """Review round 1: `true & touch new.py; cd migrations` writes ./new.py (the `cd` comes after
    it); policy-only allows it, as main allows `touch new.py; cd migrations`."""
    decision, reason = _bash(_repo(tmp_path / "own"), "true & touch new.py; cd migrations", scoped=False)
    assert decision == "allow", reason


def test_segment_cap_counts_pieces_behind_ampersand(tmp_path: Path) -> None:
    """Review round 1: main refuses more than `_MAX_SEGMENTS` segments; the commands behind a
    single `&` count too, so thousands of `&`-separated writes on one line are refused at once
    instead of re-checked one by one. Under the cap they are still checked."""
    from lib.shell_guard import _MAX_SEGMENTS

    repo = _repo(tmp_path / "cap")
    over = "true & " + " & ".join(f"touch src/a{i}" for i in range(_MAX_SEGMENTS))
    decision, reason = _bash(repo, over, scoped=False)
    assert decision == "deny" and "oversized command" in reason, reason
    under = "true & " + " & ".join(f"touch src/a{i}" for i in range(_MAX_SEGMENTS - 10))
    assert _bash(repo, under, scoped=False)[0] == "allow"
    under_bad = under + " & rm migrations/001.sql"
    assert _bash(repo, under_bad, scoped=False)[0] == "deny"


@pytest.mark.parametrize("command", ["bash -c 'touch src/app.py & touch src/z'", "touch src/app.py src/z"])
def test_claude_shell_deadline_is_shared_and_returns_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str,
) -> None:
    from lib import guard, shell_work

    repo = _repo(tmp_path)
    _scope(repo)
    event = {"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}}
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    monkeypatch.setattr(guard, "_read_hook_stdin", lambda: (event, None))
    args = Namespace(mode="hook-claude-pretool", repo=str(repo), scope=guard.SCOPE_REL, base_ref=None)
    now = 123.0
    clock = SimpleNamespace(monotonic=lambda: now)
    monkeypatch.setattr(guard, "time", clock)
    monkeypatch.setattr(shell_work, "time", clock)
    seen = []
    check = guard._check_proposed_write

    def slow_check(*args, **kwargs):
        nonlocal now
        seen.append(args[3])
        now += guard._CLAUDE_SHELL_SECONDS
        return check(*args, **kwargs)

    monkeypatch.setattr(guard, "_check_proposed_write", slow_check)
    denied = guard._pretool_decision(args)["hookSpecificOutput"]
    assert denied["permissionDecision"] == "deny"
    assert "time budget" in denied["permissionDecisionReason"] and "Next:" in denied["permissionDecisionReason"]
    assert seen == ["src/app.py"]
    # The next call has its own deadline. Other hosts keep their own limits.
    monkeypatch.setattr(guard, "_check_proposed_write", check)
    assert guard._pretool_decision(args) == {}
    monkeypatch.setattr(guard, "_check_proposed_write", slow_check)
    args.mode = "hook-zcode-pretool"
    assert guard._pretool_decision(args)["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert seen[-1] == "src/z"
    args.mode = "hook-codex-pretool"
    assert guard._pretool_decision(args) == {}


def test_claude_shell_deadline_leaves_room_for_startup_and_output() -> None:
    from lib import guard

    hooks = json.loads((LCB_ENTRYPOINT.parents[1] / "adapters/claude/hooks/hooks.json").read_text())
    timeout = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
    assert 0 < guard._CLAUDE_SHELL_SECONDS <= timeout - 5

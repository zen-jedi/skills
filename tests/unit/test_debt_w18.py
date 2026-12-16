"""debt-w18: positional parameters in a shell `-c` script are substituted before it is checked.

A shell invoked as `<shell> -c '<script>' name arg1 ...` runs the script with `$0` = `name` and
`$1..$N` = the words after it, so `bash -c 'rm "$1"' x migrations/001.sql` deletes the migration
while the guard's script checks saw only `rm "$1"` — a dynamic operand every existing check either
ignored (policy-only mode) or refused only under a scope. Real bash runs the `rm` in every RED case
below (verified on bash 5.3, including `$10` reading as `${1}0`); on origin/main every one was
allowed in policy-only mode. The fix substitutes the argv words into the script (a quoted
occurrence becomes one single-quoted word with the argument's literal value) and re-checks it
through main's own command checker, so the substituted target goes through exactly the checks a
literal script goes through; a positional the guard cannot resolve — a value the shell would split
or glob, a missing argument, `$#`, an expansion with an operator, a script that re-binds the
positionals (`shift`, `set --`, `getopts`, `for f; do`), a positional inside a function body, or
argv words that come from xargs or find — refuses the line when it reaches a write position.

Controls keep main's answer: the read-only forms (`echo "$1"`, `cat "$1"`, `ls "$1"`) stay allowed,
the forms main already denies (`rm migrations/001.sql` literally, `shift; rm "$1"`) stay denied,
and `bash -c 'rm "$1"' x src/a.py` keeps the scope's deny (substitution may only add denials).
All denials run through the pretool hook, so the policy load and the write check run as on a real
harness.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo

# Every form below deletes migrations/001.sql (or moves/copies onto it) when run by real bash.
RED = [
    "bash -c 'rm \"$0\"' migrations/001.sql",
    "sh -c 'rm \"$1\"' x migrations/001.sql",
    "bash -c 'rm $@' x migrations/001.sql",
    "bash -c 'rm \"$@\"' x migrations/001.sql",
    "bash -c 'rm \"$*\"' x migrations/001.sql",
    "bash -c 'rm \"${1}\"' x migrations/001.sql",
    'bash -c "rm \\$1" x migrations/001.sql',
    "bash -c 'rm \"$2\"' x src/a.py migrations/001.sql",
    "bash -c 'rm \"$10\"' x a b c d e f g h i migrations/001.sql",
    "bash -c 'rm \"${10}\"' x a b c d e f g h i migrations/001.sql",
    "bash -c 'rm -- \"$1\"' x migrations/001.sql",
    "bash -c 'echo x > \"$1\"' x migrations/001.sql",
    "bash -c 'mv \"$1\" \"$2\"' x migrations/001.sql src/z",
    "sh -c 'cp src/a.py \"$1\"' x migrations/001.sql",
    "bash -c 'rm \"$1\"' x 'migrations/*.sql'",
    "bash -c 'rm $1' x 'migrations/*.sql'",
    "env bash -c 'rm \"$1\"' x migrations/001.sql",
    "xargs bash -c 'rm \"$1\"' x < /dev/null",
    "find src -exec sh -c 'rm \"$1\"' _ {} \\;",
    "bash -c 'for f; do rm \"$f\"; done' x migrations/001.sql",
]

# Main's answers on these stay unchanged in both modes.
CONTROLS_ALLOW = [
    "bash -c 'echo \"$1\"' x safe",
    "bash -c 'echo \"$0\" \"$@\"' x a b",
    "bash -c 'printf \"%s\\n\" \"$1\"' x migrations/001.sql",
    "bash -c 'cat \"$1\"' x migrations/001.sql",
    "bash -c 'ls src'",
    "bash -c 'echo \"$1\"' x 'hello world'",
    "sh -c 'ls \"$1\"' x src",
    "bash -c 'cat \"$@\"' x src/a.py docs/x.md",
]
CONTROLS_DENY = [
    "bash -c 'rm migrations/001.sql'",
    "bash -c 'shift; rm \"$1\"' x y migrations/001.sql",
]
# Main denies this under the scope (dynamic operand) and allows it policy-only; the scope's deny
# stays (deny-only: substitution never removes an existing denial).
SCOPE_STILL_DENY = ["bash -c 'rm \"$1\"' x src/a.py"]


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
    (repo / ".lcb" / "scope.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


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
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    return str(spec.get("permissionDecision", "missing")), str(spec.get("permissionDecisionReason", ""))


def _subdirs(tmp_path: Path, count: int) -> list[Path]:
    return [tmp_path / f"case{i}" for i in range(count)]


def test_red_forms_are_denied_policy_only(tmp_path: Path) -> None:
    """Every attack form is denied in policy-only mode (allowed on main) and the reason names the
    cause or the protected path."""
    repos = {i: _repo(d) for i, d in enumerate(_subdirs(tmp_path, len(RED)))}
    for i, command in enumerate(RED):
        decision, reason = _bash(repos[i], command, scoped=False)
        assert decision == "deny", (command, reason)
        assert "positional" in reason or "protected" in reason or "migrations" in reason, (command, reason)


def test_red_forms_are_denied_under_scope(tmp_path: Path) -> None:
    """Every attack form is denied under a scope allowing only src/**."""
    repos = {i: _repo(d) for i, d in enumerate(_subdirs(tmp_path, len(RED)))}
    for i, command in enumerate(RED):
        decision, reason = _bash(repos[i], command, scoped=True)
        assert decision == "deny", (command, reason)


def test_read_only_forms_stay_allowed(tmp_path: Path) -> None:
    """Controls: main's allows stand in both modes (a read of a protected path is not a write)."""
    for command in CONTROLS_ALLOW:
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"ro-{scoped}-{abs(hash(command))}"), command, scoped=scoped)
            assert decision == "allow", (command, scoped, reason)


def test_main_denials_stay_denied(tmp_path: Path) -> None:
    """Controls: the forms main already denies (a literal protected write, a shifted positional)
    stay denied in both modes."""
    for command in CONTROLS_DENY:
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"dn-{scoped}-{abs(hash(command))}"), command, scoped=scoped)
            assert decision == "deny", (command, scoped, reason)


def test_scope_dynamic_operand_deny_is_kept(tmp_path: Path) -> None:
    """`bash -c 'rm "$1"' x src/a.py`: main denies it under the scope (dynamic operand) and allows
    it policy-only; the scope's deny stays (deny-only: substitution never removes a denial)."""
    decision, reason = _bash(_repo(tmp_path / "scope-keep"), SCOPE_STILL_DENY[0], scoped=True)
    assert decision == "deny", reason

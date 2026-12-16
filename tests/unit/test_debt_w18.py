"""debt-w18: a shell `-c` script's trailing arguments are checked as write targets.

A shell invoked as `<shell> -c '<script>' name arg1 ...` runs the script with `$0` = `name` and
`$1..$N` = the words after it, so `bash -c 'rm "$1"' x migrations/001.sql` deletes the migration
while every guard check saw only `rm "$1"` — a dynamic operand policy-only mode ignored. The first
draft substituted the words into the script text; the review round 1 showed that rewriting the
text opens quotes of its own (a single quote injected inside a double-quoted word, `rm "./$1"`,
`rm "$1"/001.sql`, `rm "$@"` with several words, a backslash-escaped quote, a nested `bash -c`).
This round checks the arguments instead of rewriting the script: when the script text contains
positional syntax anywhere (`$[0-9@*#]`, `${[0-9@*#]`, `$argv`, a `for` loop over the positionals)
and contains a write (main's own write-target extraction, a removal/copy verb anywhere in the
script, or a redirect), every trailing word is checked as a write target with main's own write
check, resolved against the segment's own cwd, and a word that is an ancestor directory of a
protected pattern or of `.lcb`, or that escapes the repository, is denied too. Arguments the
guard cannot evaluate — xargs- or find-supplied words, or a word holding `$`, a backtick, `~`,
whitespace or a quote — deny when the script has positional syntax and a write. A script with no
positional syntax, or with no write, keeps today's answer byte-for-byte.

All denials run through the pretool hook, so the policy load and the write check run as on a real
harness. The controls keep main's answer in both modes; `bash -c 'rm "$1"' x src/a.py` keeps the
scope's deny (deny-only: checking arguments never removes an existing denial).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo

# Every form below deletes migrations/001.sql (or moves/copies onto it, or reaches LCB state)
# when run by real bash.
RED = [
    # the original round's forms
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
    # review round 1's fail-opens
    'bash -c \'rm "./$1"\' x migrations/001.sql',
    "bash -c 'rm \"$1\"/001.sql' x migrations",
    'bash -c \'rm "$@"\' x src/a.py migrations/001.sql',
    'bash -c \'rm \\"$1\\"\' x "a migrations/001.sql b"',
    'bash -c "bash -c \'rm \\"\\$1\\" x \\"\\$2\\"\'" y safe migrations/001.sql',
    "bash -c 'rm \"$1\"' x migrations/001.sql ; cd src",
    "bash -c 'rm \"$1\"' x migrations/001.sql && cd /tmp",
    'bash -c \'nice rm $1\' x "migrations/*.sql"',
    'bash -c \'f() { rm "$1"; }; f "$0"\' migrations/001.sql',
    "xargs env bash -c 'rm \"$1\"' x",
    "xargs --max-procs 2 bash -c 'rm \"$1\"' x",
    "find src -exec env sh -c 'rm \"$1\"' _ {} \\;",
    "find src -exec sh -c 'rm \"$1\"; :' _ {} \\;",
    "xargs bash -c 'rm \"$1\"; :' x",
    "true && bash -c 'rm \"$1\"; :' x migrations/001.sql",
    "X=1 bash -c 'rm \"$1\"; :' x migrations/001.sql",
    "env bash -c 'rm \"$1\"; :' x migrations/001.sql",
    'bash -c \'for f in "$@"; do rm "$f"; done\' x migrations/001.sql',
    "bash -c 'f=$1; rm $f' x migrations/001.sql",
    "bash -c 'rm \"$1\"' x .lcb/scope.json",
]

# Main's answers on these stay unchanged in both modes (policy-only; under a scope main denies
# the three dynamic-operand writes itself, which the scope test keeps).
CONTROLS_ALLOW = [
    "bash -c 'echo \"$1\"' x safe",
    'bash -c \'cat "$1"\' x migrations/001.sql',
    'bash -c \'printf "%s\\n" "$1"\' x migrations/001.sql',
    'bash -c "awk \'{print \\$1}\' src/a.py"',
    "find src -exec sh -c 'echo \"$1\"' _ {} \\;",
    'bash -c \'test -f "$1" && echo yes\' x src/a.py',
    'bash -c \'git add "$1"\' x src/a.py',
]
CONTROLS_DENY = [
    "bash -c 'rm migrations/001.sql'",
    "bash -c 'shift; rm \"$1\"' x y migrations/001.sql",
]
# Policy-only allow, scope deny (main's own dynamic-operand denial, kept: deny-only).
POLICY_ALLOW_SCOPE_DENY = ["bash -c 'rm \"$1\"' x src/a.py"]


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
        timeout=60,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    return str(spec.get("permissionDecision", "missing")), str(spec.get("permissionDecisionReason", ""))


def test_red_forms_are_denied_policy_only(tmp_path: Path) -> None:
    """Every attack form is denied in policy-only mode and the reason names the argument or the
    cause."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"red{i}"), command, scoped=False)
        assert decision == "deny", (command, reason)
        assert "positional" in reason or "protected" in reason or "migrations" in reason or ".lcb" in reason, (
            command, reason,
        )


def test_red_forms_are_denied_under_scope(tmp_path: Path) -> None:
    """Every attack form is denied under a scope allowing only src/**."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"reds{i}"), command, scoped=True)
        assert decision == "deny", (command, reason)


def test_read_only_forms_stay_allowed(tmp_path: Path) -> None:
    """Controls: main's policy-only allows stand (a read of a protected path is not a write, and
    a script with no write or no positional syntax keeps today's answer)."""
    for command in CONTROLS_ALLOW:
        decision, reason = _bash(_repo(tmp_path / f"ro-{abs(hash(command))}"), command, scoped=False)
        assert decision == "allow", (command, reason)


def test_main_denials_stay_denied(tmp_path: Path) -> None:
    """Controls: the forms main already denies (a literal protected write, a shifted positional)
    stay denied in both modes."""
    for command in CONTROLS_DENY:
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"dn-{scoped}-{abs(hash(command))}"), command, scoped=scoped)
            assert decision == "deny", (command, scoped, reason)


def test_policy_allow_scope_deny_is_kept(tmp_path: Path) -> None:
    """`bash -c 'rm "$1"' x src/a.py`: allowed policy-only (src/a.py is not protected) and denied
    under the scope as on main (deny-only: checking arguments never removes a denial)."""
    command = POLICY_ALLOW_SCOPE_DENY[0]
    decision, reason = _bash(_repo(tmp_path / "pasd-p"), command, scoped=False)
    assert decision == "allow", (command, reason)
    decision, reason = _bash(_repo(tmp_path / "pasd-s"), command, scoped=True)
    assert decision == "deny", (command, reason)


def test_large_script_is_checked_quickly(tmp_path: Path) -> None:
    """A 50k-character script with many `$1` finishes under 2 s (linear work, no quadratic
    rescans)."""
    script = 'rm "$1"; ' * 6000 + 'echo "$1"'
    command = "bash -c '" + script.replace("'", "'\\''") + "' x migrations/001.sql"
    assert len(command) > 50_000
    repo = _repo(tmp_path / "perf")
    start = time.monotonic()
    decision, reason = _bash(repo, command, scoped=False)
    elapsed = time.monotonic() - start
    assert decision == "deny", reason
    assert elapsed < 2.0, f"took {elapsed:.2f}s"

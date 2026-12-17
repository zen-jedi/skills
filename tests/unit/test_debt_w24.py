"""debt-w24: policy-only gaps — destructive `find` start points and `builtin`/`command` cd/pushd.

Two holes measured on origin/main through the real hook, in a repo with a committed policy
protecting `migrations/**` (policy-only) and under a scope allowing `src/**`:

1. `find <start> -delete` (and `-exec rm ...`) start points were checked only against LCB state
   and the scope's stop lane, never against the policy's protected paths, so `find migrations
   -delete` was allowed in policy-only mode. debt-w24 resolves each start point from the
   segment's cwd and compares it with `protected_tracked_files`, with a `-name`/`-iname` rule:
   a name filter that provably excludes every protected file below the start point keeps the
   allow (`find . -name '*.pyc' -delete`), anything else denies.
2. `builtin cd`/`command cd`/`builtin pushd`/`command pushd` did not move main's tracked cwd on
   0181f78 (`builtin cd migrations && rm 001.sql` was allowed in policy-only mode). P13.U25
   (#110) now tracks them in its token stream; those forms stay here as regression pins, and
   the find rule runs at the cwd U25 tracks.

Every case runs through the real hook (`lcb.py --repo R guard --mode hook-zcode-pretool`, a
Bash payload on stdin) in policy-only AND scope modes; the deny reasons must name the protected
path or allowed_paths, never "LCB guard failed".
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo

# The supervisor-measured table rows (policy-only: allow; scope: deny) plus the wave contract's
# other RED forms. Every one must be denied in BOTH modes after debt-w24.
RED = [
    # The supervisor's table.
    "find migrations -delete",
    "busybox find migrations -delete",
    "busybox find . -name '*.sql' -delete",
    "busybox find migrations -exec rm {} +",
    "builtin cd migrations && rm 001.sql",
    "command cd migrations && rm 001.sql",
    "builtin pushd migrations && rm 001.sql",
    "builtin cd migrations && busybox rm 001.sql",
    "cd docs; builtin cd ..; rm migrations/001.sql",
    # The contract's extra RED forms.
    "find . -delete",
    "find . -name '*.sql' -delete",
    "find migrations -name '*.sql' -exec rm -f {} \\;",
    "command -p cd migrations && rm 001.sql",
    "builtin cd migrations; truncate -s0 001.sql",
]

# Controls: allow in policy-only mode on main (measured); under the scope main's own answer
# stands (measured first, then asserted unchanged).
CONTROLS = [
    "find . -name '*.pyc' -delete",
    "find . -type d -name __pycache__ -exec rm -rf {} +",
    "find src -name '*.tmp' -delete",
    "find /tmp/x -delete",
    "busybox find src -name '*.pyc' -delete",
    "find migrations -name '*.sql'",
    "builtin cd src && rm a.py",
    "command cd src && ls",
    "builtin cd docs && cat ../README.md",
    "cd src && rm a.py",
]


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
            "src/a.py": "x = 1\n",
            "src/sub/b.py": "y = 2\n",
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
        "created_at": "2026-12-17T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
        "targets": ["src/a.py"],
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


def _deny_reason_ok(reason: str) -> bool:
    # The scope lane's own state denial (a destructive `find .` removes LCB state) names the
    # state, not the protected path; it is a genuine deny, so it counts too.
    return "LCB guard failed" not in reason and any(
        word in reason for word in ("migrations", "001.sql", "protected", "allowed_paths", "LCB state")
    )


def test_red_forms_are_denied_policy_only(tmp_path: Path) -> None:
    """Every RED form is denied in policy-only mode, with a reason naming the protected path."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"red{i}"), command, scoped=False)
        assert decision == "deny", (command, reason)
        assert _deny_reason_ok(reason), (command, reason)


def test_red_forms_are_denied_under_scope(tmp_path: Path) -> None:
    """Every RED form is denied under a scope allowing only src/**."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"reds{i}"), command, scoped=True)
        assert decision == "deny", (command, reason)
        assert _deny_reason_ok(reason), (command, reason)


def test_controls_keep_main_answers_policy_only(tmp_path: Path) -> None:
    """Controls stay allowed in policy-only mode (measured on main before the change)."""
    for i, command in enumerate(CONTROLS):
        decision, reason = _bash(_repo(tmp_path / f"ca{i}"), command, scoped=False)
        assert decision == "allow", (command, reason)


def test_controls_keep_main_answers_under_scope(tmp_path: Path) -> None:
    """Controls keep main's measured scope answers (measured on origin/main @ 0181f78 through
    this hook): allow for the src/docs rows and the non-destructive find, deny for the rows
    main itself denies under the scope (a destructive `find .` removes LCB state, and a write
    after a prefixed cd is checked at the base cwd, outside allowed_paths). debt-w24 is
    deny-only, so every main deny must stand."""
    scope_allows = {
        "find src -name '*.tmp' -delete",  # main: allow (inside src/**)
        "find /tmp/x -delete",  # main: allow (outside the root)
        "busybox find src -name '*.pyc' -delete",  # main: allow (inside src/**)
        "find migrations -name '*.sql'",  # main: allow (no action)
        "command cd src && ls",  # main: allow (read-only)
        "builtin cd docs && cat ../README.md",  # main: allow (read-only)
        "cd src && rm a.py",  # main: allow (inside src/**)
    }
    for i, command in enumerate(CONTROLS):
        decision, reason = _bash(_repo(tmp_path / f"cs{i}"), command, scoped=True)
        if command in scope_allows:
            assert decision == "allow", (command, reason)
        else:
            assert decision == "deny", (command, reason)
            assert "LCB guard failed" not in reason, (command, reason)


def test_dynamic_prefixed_cd_gets_mains_uncertain_cwd_rule(tmp_path: Path) -> None:
    """Review round 1 (B4): a dynamic destination (`builtin cd "$X"`) makes the tracked cwd
    uncertain, and the later segment is re-checked as `cd "$<unknown>" && <segment>`, so main's
    own uncertain-cwd rule applies, the answer main already gives the bare `cd "$X" && rm 001.sql`
    in policy-only mode. The first version re-checked at the base cwd only and pinned the allow.
    A redirect is not a destination (`builtin pushd migrations >/dev/null`)."""
    for i, command in enumerate((
        'builtin cd "$X" && rm 001.sql',
        'command cd "$X" && rm 001.sql',
        "builtin pushd migrations >/dev/null && rm 001.sql",
        "builtin cd migrations 2>/dev/null && rm 001.sql",
    )):
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"dyn{i}-{int(scoped)}"), command, scoped=scoped)
            assert decision == "deny", (command, scoped, reason)
            assert _deny_reason_ok(reason), (command, reason)


def test_prefixed_cd_into_src_then_write_keeps_main_answers(tmp_path: Path) -> None:
    """The tracked cwd follows a prefixed change, but debt-w24 is deny-only: policy-only keeps
    main's allow, and the scope keeps main's own deny (main checks the write at the base cwd,
    where it is outside allowed_paths; measured on origin/main)."""
    for i, command in enumerate((
        "builtin cd src && touch new.py",
        "command cd src && rm sub/b.py",
        "builtin pushd src && rm a.py",
    )):
        decision, reason = _bash(_repo(tmp_path / f"ok{i}"), command, scoped=False)
        assert decision == "allow", (command, reason)
        decision, reason = _bash(_repo(tmp_path / f"oks{i}"), command, scoped=True)
        assert decision == "deny", (command, reason)  # main's measured answer, unchanged
        assert "LCB guard failed" not in reason, (command, reason)


def test_prefixed_cd_then_destructive_find_is_checked_at_that_cwd(tmp_path: Path) -> None:
    """The policy-only find check runs at the cwd the tail tracks, so a prefixed change into
    docs still denies `find ../migrations -delete` in both modes."""
    for scoped in (False, True):
        decision, reason = _bash(
            _repo(tmp_path / f"fc-{int(scoped)}"), "builtin cd docs && find ../migrations -delete",
            scoped=scoped,
        )
        assert decision == "deny", (scoped, reason)
        assert _deny_reason_ok(reason), (scoped, reason)


def test_name_rule_allows_covered_deletes_policy_only(tmp_path: Path) -> None:
    """The `-name` rule: a filter that provably excludes every protected file below the start
    point keeps the policy-only allow, even when the start point is the repository root."""
    for i, command in enumerate((
        "find . -name '*.pyc' -delete",
        "find . -iname '*.PYC' -delete",
        "find . -type f -name '*.log' -delete",
        "find . -name '*.pyc' -o -name '*.log'",
    )):
        decision, reason = _bash(_repo(tmp_path / f"nr{i}"), command, scoped=False)
        assert decision == "allow", (command, reason)


def test_name_rule_denies_unreadable_predicates_policy_only(tmp_path: Path) -> None:
    """A predicate the rule cannot evaluate (`-o`, `-path`, ...) denies when a protected file
    lies below the start point, and a matching name filter denies."""
    for i, command in enumerate((
        "find . -name '*.pyc' -o -name '*.sql' -delete",
        "find . -path 'migrations/*' -delete",
        "find . -name '*.sql' -delete",
        "find . -name '001.sql' -delete",
    )):
        decision, reason = _bash(_repo(tmp_path / f"nu{i}"), command, scoped=False)
        assert decision == "deny", (command, reason)
        assert _deny_reason_ok(reason), (command, reason)


def test_name_rule_reads_basenames_and_evaluation_order(tmp_path: Path) -> None:
    """Supervisor review: `-iname` matches the basename case-insensitively, and a `-name` AFTER
    the action filters nothing (`find` evaluates left to right, so `-delete` already ran)."""
    for i, command in enumerate((
        "find migrations -iname '001.SQL' -delete",
        "find migrations -delete -name '*.pyc'",
        "find . -exec rm {} \\; -name '*.pyc'",
        "builtin cd migrations; bash -c 'rm 001.sql'",
    )):
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"ord{i}-{int(scoped)}"), command, scoped=scoped)
            assert decision == "deny", (command, scoped, reason)
            assert _deny_reason_ok(reason), (command, reason)


def test_dynamic_start_points_stay_open_policy_only(tmp_path: Path) -> None:
    """Supervisor review: a start point naming a variable, `~` or a substitution is left open in
    policy-only mode, as main leaves `rm -rf "$X"` (a scope refuses it); a name filter that
    selects no protected file clears any start point."""
    for i, command in enumerate((
        'find "$TMPDIR" -delete',
        "find ~/.cache -delete",
        "find \"$OUT\" -name '*.o' -delete",
        "find migrations -type f -name '*.bak' -delete",
    )):
        decision, reason = _bash(_repo(tmp_path / f"dyn{i}"), command, scoped=False)
        assert decision == "allow", (command, reason)


def test_review_round_one_find_forms_policy_only(tmp_path: Path) -> None:
    """Review round 1: an action in another `-o` branch (B1), `-exec rm -rf` on a matched
    directory (B2), bash-only bracket forms (B3), the `-exec ... \\;` form checked at its own cwd
    (B5), a backgrounded segment after a prefixed cd (B6), a start point above the root (B9)
    and `find -- DIR`."""
    for i, command in enumerate((
        "find . -name '*.pyc' -delete -o -delete",
        "find . -name migrations -exec rm -rf {} +",
        "find . -name migrations -execdir rm -r {} +",
        "find migrations -name '[^x]*' -delete",
        "find migrations -name '[[:digit:]]*' -delete",
        "find migration[^x] -delete",
        "find migration[[:alpha:]] -delete",
        "find migrations -exec rm {} \\; ; cd /tmp",
        "builtin cd migrations; find 001.sql -exec rm {} \\;",
        "builtin cd migrations; true & find 001.sql -delete",
        "cd src && find ../.. -name '*.sql' -delete",
        "cd docs && find -- ../migrations -delete",
        "find . -type d -exec rm -rf {} +",
        "find . ! -type d -delete",
    )):
        decision, reason = _bash(_repo(tmp_path / f"r1-{i}"), command, scoped=False)
        assert decision == "deny", (command, reason)
        assert _deny_reason_ok(reason), (command, reason)


def test_review_round_one_controls_policy_only(tmp_path: Path) -> None:
    """Review round 1 (d): common cleanup forms the name rule now reads stay allowed in
    policy-only mode: a pruned branch, a group of name alternatives, a negated path filter, and
    a `-exec rm` on a cache directory name."""
    for i, command in enumerate((
        "find . -path ./node_modules -prune -o -name '*.log' -delete",
        "find . -name '*.pyc' -not -path './.venv/*' -delete",
        "find . -type d -name __pycache__ -exec rm -rf {} +",
        "find . -name '*.pyc' -exec rm {} \\;",
        "builtin cd src; find . -name '*.pyc' -delete",
        "find . -type d -empty -delete",
    )):
        decision, reason = _bash(_repo(tmp_path / f"c1-{i}"), command, scoped=False)
        assert decision == "allow", (command, reason)


def test_last_round_name_rule_fails_closed(tmp_path: Path) -> None:
    """Last round (confirmation review): the name rule is one pass over a known-arity table and
    fails closed. A parenthesis or `-exec` read as an argument value no longer hides a top-level
    `-o` (1, 2); `-fprintf` takes two words (3); `-type d` inside a group or negated no longer
    clears (4); a name filter may select the repository itself from a start point above it (5);
    `-D <list>` before `--` (6). The accepted cost: a parenthesised name group now denies when a
    protected file lies below the start point."""
    repo_name = "repo"
    for i, command in enumerate((
        "find . -name '(' -o -printf ')' -delete",
        "find . -name '*.pyc' -printf -exec -o -delete -printf +",
        "find . -fprintf /dev/null -name -true -delete",
        "find . \\( -type d -o -type f \\) -delete",
        "find . ! \\( -type d \\) -delete",
        f"find .. -name {repo_name} -exec rm -rf {{}} +",
        "cd docs && find -D stat -- ../migrations -delete",
        "find . -newermt -name '*.pyc' -delete",
        "find . -frobnicate -name '*.pyc' -delete",
        "find . \\( -name '*.pyc' -o -name '*.pyo' \\) -delete",
    )):
        repo = _repo(tmp_path / f"lr{i}")
        assert repo.name == repo_name
        decision, reason = _bash(repo, command, scoped=False)
        assert decision == "deny", (command, reason)
        assert _deny_reason_ok(reason) or "repository" in reason, (command, reason)


def test_last_round_controls_policy_only(tmp_path: Path) -> None:
    """Last round: the parent session's controls stay allowed in policy-only mode."""
    for i, command in enumerate((
        "find src -name '*.pyc' -delete",
        "find . -name node_modules -prune -o -print",
        "find src -type f -exec grep -l x {} +",
        "find . -path ./node_modules -prune -o -name '*.log' -delete",
        "find . -type d -empty -delete",
        "find .. -name '*.pyc' -delete",
        "find . -newermt 2020-01-01 -name '*.log' -delete",
    )):
        decision, reason = _bash(_repo(tmp_path / f"lc{i}"), command, scoped=False)
        assert decision == "allow", (command, reason)

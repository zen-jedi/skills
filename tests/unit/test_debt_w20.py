"""debt-w20: single `&` as a separator and `builtin`/`command` cd in the positional checks.

Two fail-open holes in debt-w18's positional-parameter checks:
1. A single unquoted `&` separates commands exactly as `;` does (`true & rm "$1"`), but the
   quote-aware segment reader split only on `;`, `&&`, `||`, `|` and newline — a write hidden
   behind a `&` was never re-read. NOT a separator: `&&`, `>&`, `<&`, `&>`, `&>>`, `N>&M`,
   `N>&-`, `>&N`, and `|&` (one pipe separator). The write-target and writing-script readers
   now evaluate each quote-aware segment; the outer cwd re-walk treats a `cd` in a segment
   ending with a single `&` as making the following cwd uncertain (a background subshell).
2. `builtin cd` / `command cd` / `builtin pushd` / `command pushd` (and popd variants) count
   as directory changes in `_script_changes_dir` and the outer cwd re-walk; the prefixed form
   makes the cwd UNCERTAIN rather than resolved (deny-only: the guard does not model
   `builtin`/`command` option reading).
3. `_strip_redirect_words` drops a bare redirect operator word but KEEPS the following word
   unless it is exactly `/dev/null`, so a quoted `'<'` argument no longer hides
   `migrations/001.sql` (`bash -c 'rm "$2"' x '>' migrations/001.sql`).

The debt-w18 segment loop's raw quote-count skip (`seg.count("'") % 2`) is replaced by
shlex's own failure: a line whose apostrophes balance quote-awarely (3 of them: the two
script quotes plus one inside a `"'"` word) parsed fine but was skipped whole. Deny-only: no
main denial is ever removed; controls keep main's measured answers.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo

RED = [
    # Single `&` as a segment separator (exactly like `;`).
    "bash -c 'echo >/dev/null & nice truncate -s0 \"$1\"' x migrations/001.sql",
    "bash -c 'true & rm $1' x migrations/001.sql \"'\"",
    "bash -c 'true & rm \"$2\"' x '<' migrations/001.sql",
    # A quoted redirect-operator word no longer hides the argument after it.
    "bash -c 'rm \"$2\"' x '>' migrations/001.sql",
    # `builtin`/`command` cd/pushd at command position: the script changes directory.
    "bash -c 'builtin cd migrations && rm \"$1\"' x 001.sql",
    "bash -c 'command cd migrations && rm \"$1\"' x 001.sql",
    "bash -c 'builtin pushd migrations && rm \"$1\"' x 001.sql",
    # The outer cwd re-walk: a `cd` in a segment ending with a single `&` (background subshell)
    # makes the following cwd uncertain; `builtin cd`/`command cd` outside the script too.
    "bash -c 'true & cd migrations; rm \"$1\"' x migrations/001.sql",
    "true & bash -c 'rm \"$1\"' x migrations/001.sql",
    "builtin cd migrations && bash -c 'rm \"$1\"' x 001.sql",
    # Supervisor additions: the brief's relative form, a `cd` that a single `&` puts in a
    # background subshell (it does not move the parent's cwd, so the cwd after it is uncertain),
    # and an apostrophe inside a double-quoted `-c` script.
    "bash -c 'true & cd migrations; rm \"$1\"' x 001.sql",
    "cd src & bash -c 'rm \"$1\"' x migrations/001.sql",
    "cd migrations & bash -c 'rm \"$1\"' x 001.sql",
    "bash -c \"echo it's & rm \\\"\\$1\\\"\" x migrations/001.sql",
    # Review round 1: an `&` glued to a redirect's fd is still a separator; a bare `'>'` at `$0`
    # must not shift `$1` into `$0` under a scope; prefix chains before `cd`; a `cd` in a
    # fragment main's quote-blind split cut open (denied on main, allowed by round 0); the
    # debt-w18 residual closed by reading a script segment by segment.
    "bash -c 'true 2>&1& rm \"$1\"' x migrations/001.sql",
    "bash -c 'true >&2& rm \"$1\"' x migrations/001.sql",
    "bash -c 'true & rm \"$1\"' '>' migrations/001.sql",
    "bash -c 'command -p cd migrations && rm \"$1\"' x 001.sql",
    "builtin command cd migrations && bash -c 'rm \"$1\"' x 001.sql",
    "bash -c \"true; cd it\\'s; true\"; bash -c 'rm \"$1\"' x migrations/001.sql",
    "bash -c 'echo >/dev/null; for f do rm \"$f\"; done' x migrations/001.sql",
    # Review round 2: the earlier cwd survives a `cd` that may not run in this shell (N1; main
    # denies it, round 1 allowed it); a foreground `cd` after `&`; new files after a prefixed
    # or backgrounded `cd`.
    "cd migrations; bash -c \"true; cd ../it\\'s; true\"; bash -c 'touch \"$1\"' x 002.sql",
    "true & cd migrations; bash -c 'rm \"$1\"' x 001.sql",
    "command cd migrations && bash -c 'touch \"$1\"' x 002.sql",
    "cd migrations & bash -c 'touch \"$1\"' x 002.sql",
    # Final review: the subshell form of N1, a glued `|&cd` (a pipeline subshell), and a
    # trailing `3>` word that debt-w18 checks (all denied on main too: regression guards).
    "cd migrations; (true & cd ../docs); bash -c 'true; touch \"$1\"' x 002.sql",
    "true |&cd docs; bash -c 'true; rm \"$1\"' x migrations/001.sql",
    "cd migrations && bash -c 'touch \"$1\"' /tmp/x '3>'",
]
# Already denied on main in BOTH modes (kept as regression guards): the two `cd it\'s` rows.
# Already denied on main under a scope (main's own dynamic-operand or allowed_paths check), so
# their scope rows guard against regression only: `bash -c 'builtin cd migrations && rm "$1"'
# x 001.sql`, the `command cd`/`builtin pushd`/`command -p cd` script rows, `bash -c 'true & cd
# migrations; rm "$1"' x 001.sql`, `bash -c 'rm "$2"' x '>'/'<' migrations/001.sql`, and the
# outer `builtin cd`/`builtin command cd` rows, the outer `true & cd migrations;` row and the
# `command cd migrations && … touch` row.

# Controls: main's measured answers stay unchanged (measured on origin/main @ 1ab53c2, both
# modes). `bash -c 'sleep 1 & echo "$1"'` and `bash -c 'cat "$1" |& head'` were already
# deny/deny on main (the sleep form's script is not read-only for main's reader, the |& form
# hits main's own dynamic-operand denial under a scope and its pipe-split segment reading);
# they are kept as regression guards.
CONTROLS_ALLOW_BOTH = [
    "sleep 1 & echo done",
    "echo hi >&2",
    "ls src && cat src/a.py",
    "ls src &>/dev/null",
    "ls src |& head",
    "bash -c 'ls \"$1\" &>/dev/null' x migrations/001.sql",
    "bash -c 'cat \"$1\" >&2' x migrations/001.sql",
    "bash -c 'grep foo \"$1\" 2>&1' x migrations/001.sql",
    "builtin cd src && ls",
    "command cd src && cat a.py",
    "bash -c 'echo \"$1\" > /tmp/out' x 'hello world'",
    "bash -c 'echo \"$1\" & echo \"$2\"' x src/a.py migrations/001.sql",
    "bash -c 'echo a & echo b' x",
    "bash -c 'grep -c x \"$1\" 2>&- ' x migrations/001.sql",
    "echo \"a & b\" && bash -c 'cat \"$1\"' x migrations/001.sql",
    "python3 -m pytest -q & wait",
    "make -j4 build 2>&1 & ls src",
    # The sticky alternative cwds must not block ordinary directory use.
    "(cd docs && ls) ; touch src/a.py",
    "cd src && touch a.py",
    "cd src && bash -c 'touch \"$1\"' x new.py",
]
CONTROLS_DENY_BOTH = [
    "bash -c 'sleep 1 & echo \"$1\"' x migrations/001.sql",
    "bash -c 'cat \"$1\" |& head' x migrations/001.sql",
]
# Policy-only allow, scope deny — main's own dynamic-operand denial, kept (deny-only).
CONTROLS_POLICY_ALLOW_SCOPE_DENY = [
    "cd src & echo; touch src/new.py",  # main's own answer (its plain path does not split `&`)
    # debt-w22 closes the `&` split in main's own segment loop, so this form is now read as
    # `bash -c 'touch "$1"' x src/new.py`, which main itself denies under a scope ($1 outside
    # allowed_paths); policy-only keeps main's allow (src/new.py is not protected).
    "cd src & bash -c 'touch \"$1\"' x src/new.py",
    "bash -c 'builtin cd src && ls \"$1\"' x a.py",
    "bash -c 'rm -f \"$1\"' _ src/a.pyc > /dev/null",
    "bash -c 'rm -f \"$1\"' _ src/a.pyc 2> /dev/null",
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
    """Every attack form is denied in policy-only mode and the reason names the argument or the
    cause."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"red{i}"), command, scoped=False)
        assert decision == "deny", (command, reason)
        assert "LCB guard failed" not in reason, (command, reason)
        assert "positional" in reason or "protected" in reason or "migrations" in reason or ".lcb" in reason, (
            command, reason,
        )


def test_red_forms_are_denied_under_scope(tmp_path: Path) -> None:
    """Every attack form is denied under a scope allowing only src/**."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"reds{i}"), command, scoped=True)
        assert decision == "deny", (command, reason)
        assert "LCB guard failed" not in reason, (command, reason)
        assert (
            "positional" in reason
            or "protected" in reason
            or "migrations" in reason
            or ".lcb" in reason
            or "expansion" in reason
            or "allowed_paths" in reason
            or "xargs" in reason
            or "option" in reason
        ), (command, reason)


def test_controls_keep_main_answers_allow(tmp_path: Path) -> None:
    """Controls: main's allow/allow answers stand (a single `&` in a benign line, descriptor
    duplication, `&>`/`|&` redirects, and `builtin`/`command` cd to a safe directory)."""
    for command in CONTROLS_ALLOW_BOTH:
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"ca-{int(scoped)}-{abs(hash(command))}"), command, scoped=scoped)
            assert decision == "allow", (command, scoped, reason)


def test_controls_keep_main_answers_deny(tmp_path: Path) -> None:
    """Controls: the forms main already denies in both modes stay denied (regression guards:
    the `sleep 1 &` script is not read-only for main's reader, and `|&` hits main's own
    dynamic-operand denial under a scope)."""
    for command in CONTROLS_DENY_BOTH:
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"cd-{int(scoped)}-{abs(hash(command))}"), command, scoped=scoped)
            assert decision == "deny", (command, scoped, reason)


def test_controls_keep_main_answers_policy_allow_scope_deny(tmp_path: Path) -> None:
    """Controls: main's policy-allow / scope-deny answers stand (main's own dynamic-operand
    denial under a scope, kept: deny-only)."""
    for command in CONTROLS_POLICY_ALLOW_SCOPE_DENY:
        decision, reason = _bash(_repo(tmp_path / f"pd-{abs(hash(command))}"), command, scoped=False)
        assert decision == "allow", (command, reason)
        decision, reason = _bash(_repo(tmp_path / f"pds-{abs(hash(command))}"), command, scoped=True)
        assert decision == "deny", (command, reason)


def test_background_segments_mark_only_a_single_ampersand() -> None:
    """Only a segment that a single unquoted `&` ends is a background segment; `&&`, `|&` and
    the redirect spellings are not separators of that kind, and a quoted `&` is plain text."""
    from lib.positional_params import background_segments, quote_aware_segments

    line = "cd src & ls >&2 && cat a 2>&1 |& head; echo 'x & y' &>/dev/null"
    assert background_segments(line) == {"cd src"}
    assert quote_aware_segments(line) == [
        "cd src", "ls >&2", "cat a 2>&1", "head", "echo 'x & y' &>/dev/null",
    ]


def test_amp_after_a_redirect_fd_is_a_separator() -> None:
    """Only the character right before `&` makes it part of a redirect; digits do not."""
    from lib.positional_params import background_segments

    assert background_segments("true 2>&1& rm x") == {"true 2>&1"}
    assert background_segments("true >&2& rm x") == {"true >&2"}
    assert background_segments("true 2>&1 >&- &>>log") == set()


def test_dir_change_position() -> None:
    """`cd` counts only as a command: at command position or after `builtin`/`command` prefixes
    and their options; never as an argument (`ls -l cd`, `echo command cd`)."""
    from lib.positional_params import is_dir_change_at

    yes = [(["cd", "x"], 0), (["command", "-p", "cd", "x"], 2), (["builtin", "command", "cd"], 2),
           (["true", "&", "builtin", "cd"], 3), (["a", "&&", "pushd", "x"], 2)]
    no = [(["ls", "-l", "cd"], 2), (["echo", "cd"], 1), (["echo", "command", "cd"], 2),
          (["x", "command", "cd"], 2), (["-p", "cd"], 1)]
    for toks, i in yes:
        assert is_dir_change_at(toks, i), toks
    for toks, i in no:
        assert not is_dir_change_at(toks, i), toks


def test_debt_w18_split_is_kept_without_amp() -> None:
    """`amp=False` reproduces debt-w18's split: no single `&`, and `|&` is a `|` followed by a
    segment that starts with `&` (debt-w18's cwd walk must see exactly its old segments)."""
    from lib.positional_params import quote_aware_segments

    assert quote_aware_segments("true |&cd docs; ls", amp=False) == ["true", "&cd docs", "ls"]
    assert quote_aware_segments("cd src & ls", amp=False) == ["cd src & ls"]

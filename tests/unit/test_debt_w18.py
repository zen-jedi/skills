"""debt-w18: a shell `-c` script's trailing words are checked as write targets.

A shell invoked as `<shell> -c '<script>' name arg1 ...` runs the script with `$0` = `name` and
`$1..$N` = the words after it, so `bash -c 'rm "$1"' x migrations/001.sql` deletes the migration
while every guard check saw only `rm "$1"` — a dynamic operand policy-only mode ignored. The
arguments are checked, never rewritten into the script (rewriting opens quotes of its own):
whenever a recognised `-c` invocation has at least one trailing word and its script is a writing
script (NOT main's `_command_is_read_only`, or the script contains a redirect anywhere), each
trailing word goes through main's own write check with the segment's own cwd — glob- and
brace-expanded with main's `_glob_expand_words` (None or oversized denies), and under an unknown
cwd or a script that changes directory, relative words go through main's
`relative_target_may_hit` exactly as main does for literal operands. Words the guard cannot
evaluate (xargs- or find-supplied arguments, or a word holding `$`, a backtick, `~`, whitespace
or a quote) deny. Option reading reuses main's own readers: `_unwrap_command`/`_PREFIX_CMDS` for
wrappers (busybox stripped at every level as main does), `_shell_option_denial`'s option walk
for shell options (`-o`/`-O`/`+o`/`+O` values, clusters), `_xargs_command_word_index` for
xargs/parallel, and main's `_FIND_EXEC_ACTIONS` for find. Redirect words after the arguments
(`> /dev/null`) are not trailing words; a word under /tmp gets main's own /tmp answer. Under a
scope, `$0` is skipped unless the script references it or uses `$@`/`$*` (it is the process
name). A read-only script with no redirect, or a `-c` invocation with no trailing words, keeps
today's answer byte-for-byte; the check is deny-only, so no main denial is ever removed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo

# Round 0+1: the original attack forms and the review round-1 fail-opens.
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
    # Round 2: the remaining forms.
    'bash -c \'rm "${!#}"\' x migrations/001.sql',
    'bash -c \'for f do rm "$f"; done\' x migrations/001.sql',
    'bash -c \'for f\ndo rm "$f"\ndone\' x migrations/001.sql',
    'bash -c \'getopts f: o; rm "$OPTARG"\' x -f migrations/001.sql',
    'bash -c \'select f; do rm "$f"; break; done\' x migrations/001.sql < /dev/null',
    'zsh -c \'rm ${argv[1]}\' migrations/001.sql',
    'bash -c \'true; sed -i d "$1"\' x migrations/001.sql',
    'bash -c \'nice truncate -s0 "$1"\' x migrations/001.sql',
    'bash -c \'cd . && dd if=/dev/null of="$1"\' x migrations/001.sql',
    'bash -c \'true; ln -sf /dev/null "$1"\' x migrations/001.sql',
    'bash -c \'echo x>"$1"\' x migrations/001.sql',
    'bash -c \':>"$1"\' x migrations/001.sql',
    'pushd migrations && bash -c \'rm "$1"\' x 001.sql',
    'cd "$(dirname migrations/001.sql)" && bash -c \'rm "$1"\' x 001.sql',
    'bash -c \'rm "$1"\' x mig*/001.sql',
    'bash -c \'rm -r $1\' x \'m*\'',
    'bash -c \'rm "$1"\' x {migrations,src}/001.sql',
    'echo hi # don\'t\nbash -c \'rm "$1"\' x migrations/001.sql',
    'cat <<\'EOF\'\nit\'s\nEOF\nbash -c \'rm "$1"\' x migrations/001.sql',
    'bash -o errexit -c \'rm "$1"\' x migrations/001.sql',
    'sh -o pipefail -c \'rm "$1"\' x migrations/001.sql',
    'bash -O extglob -c \'rm "$1"\' x migrations/001.sql',
    'busybox busybox sh -c \'rm "$1"\' x migrations/001.sql',
    'printf \'migrations/001.sql\\n\' | xargs -t bash -c \'rm "$1"\' x',
    'xargs --replace bash -c \'rm "$1"\' x {}',
    'parallel --jobs 4 bash -c \'rm "$1"\' x ::: migrations/001.sql',
    'yes | find migrations -okdir sh -c \'rm "$1"\' _ {} \\;',
    'bash -c \'rm -rf "$1"/.lcb\' x .',
]

# Controls: main's answers stay unchanged (policy-only allows; under a scope main itself denies
# the dynamic-operand writes, the xargs/parallel option forms and the /tmp escape, which the
# scope test keeps).
CONTROLS_ALLOW = [
    "bash -c 'cat \"$1\"' x migrations/001.sql",
    "bash -c 'rm -f \"$1\"' _ src/a.pyc > /dev/null",
    "bash -c 'rm -f \"$1\"' _ src/a.pyc 2> /dev/null",
    "bash -o errexit -c 'echo \"$1\"' x migrations/001.sql",
    "printf 'a\\n' | xargs -t echo",
    "parallel --jobs 4 echo ::: a b",
    "bash -c 'cp \"$1\" \"$2\"' _ src/a.py /tmp/a.py",
    "sh -c 'echo \"$1\" > src/out' sh hi",
    "bash -c 'echo \"$0\" \"$@\"' x a b",
    "bash -c 'ls src'",
    "bash -c 'echo \"$1\"' x 'hello world'",
    "sh -c 'ls \"$1\"' x src",
    "bash -c 'cat \"$@\"' x src/a.py docs/x.md",
    'sh -c \'echo hi > "${LOG}"\'',
    'bash -c \'rm -rf "${TMPDIR:-/tmp}/build"\'',
    'bash -c \'set -e; rm -f "$TMPFILE"\'',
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
        assert "positional" in reason or "protected" in reason or "migrations" in reason or ".lcb" in reason, (
            command, reason,
        )


def test_red_forms_are_denied_under_scope(tmp_path: Path) -> None:
    """Every attack form is denied under a scope allowing only src/**."""
    for i, command in enumerate(RED):
        decision, reason = _bash(_repo(tmp_path / f"reds{i}"), command, scoped=True)
        assert decision == "deny", (command, reason)
        # The reason names the cause: the branch's positional-argument refusal, or main's own
        # dynamic-operand / protected-path / state refusal (main denies several of these forms
        # itself under a scope, and its reason is kept).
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


def test_read_only_forms_stay_allowed(tmp_path: Path) -> None:
    """Controls: main's policy-only allows stand (a read of a protected path is not a write, a
    redirect word is not an argument, /tmp gets main's own answer, and a read-only script with
    no redirect keeps today's answer)."""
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


def test_large_script_is_checked_quickly(tmp_path: Path, monkeypatch) -> None:
    """Keep the end-to-end decisions and bound the repeated work independently of machine load."""
    from lib import guard, positional_params, shell_commands, shell_guard, shell_tokens

    repo = _repo(tmp_path / "perf")
    prefix = "bash -c 'rm \"$1\"' x "
    decision, reason = _bash(repo, prefix + "migrations/001.sql", scoped=False)
    assert decision == "deny", reason
    assert "positional argument" in reason, reason
    command = prefix + "src/a.py " * 12000
    assert len(command) > 100_000
    decision, reason = _bash(repo, command, scoped=False)
    assert decision == "allow", reason

    decision, reason = _bash(repo, command + "migrations/001.sql", scoped=False)
    assert decision == "deny" and "positional argument" in reason and "migrations/001.sql" in reason, reason

    # A fast but incomplete implementation could just discard the tail. Exercise the real lexer,
    # pattern projection and write checks, counting work on the same input plus a final new path.
    policy = json.loads((repo / ".lcb-policy.json").read_text())
    parsed_chars = 0
    projected = 0
    checked: list[str] = []
    tokenize = shell_tokens.tokenize
    pattern = shell_commands._write_pattern
    check_word = positional_params._check_word

    def count_parse(source):
        nonlocal parsed_chars
        parsed_chars += len(source)
        return tokenize(source)

    def count_projection(word):
        nonlocal projected
        projected += 1
        return pattern(word)

    def count_check(root, cwd, scope, policy, word, *args, **kwargs):
        checked.append(str(word))
        return check_word(root, cwd, scope, policy, word, *args, **kwargs)

    monkeypatch.setattr(shell_tokens, "tokenize", count_parse)
    monkeypatch.setattr(shell_commands, "_write_pattern", count_projection)
    monkeypatch.setattr(positional_params, "_check_word", count_check)
    for n in (6000, 12000):
        line = prefix + "src/a.py " * n + "migrations/001.sql"
        parsed_chars = projected = 0
        checked.clear()
        denial = shell_guard._check_run_command(
            repo, repo, None, line, set(), policy, check_write=guard._check_proposed_write,
        )
        assert denial and "positional argument" in denial and "migrations/001.sql" in denial
        assert len(line) <= parsed_chars <= 2 * len(line)
        assert n <= projected <= 2 * (n + 2)
        assert sorted(checked) == ["migrations/001.sql", "src/a.py", "x"]


# A descriptor duplication/close or a /dev/null redirect writes no file, so it does not make a
# read-only script "writing" (main allows these); a write hidden next to one still counts.
FD_DUP_ALLOW = [
    "bash -c 'grep foo \"$1\" 2>&1' x migrations/001.sql",
    "bash -c 'cat \"$1\" >&2' x migrations/001.sql",
    "bash -c 'grep x \"$1\" 2>/dev/null' x migrations/001.sql",
    "bash -c 'cat \"$1\" 2>&-' x migrations/001.sql",
    "bash -c 'grep -q x \"$1\" >/dev/null 2>&1' x migrations/001.sql",
    "bash -c 'cat \"$1\" &>/dev/null' x migrations/001.sql",
]
FD_DUP_DENY = [
    "bash -c 'cat x 2>&1 >\"$1\"' x migrations/001.sql",
    "bash -c 'cat \"$1\" >&2; echo x>\"$1\"' x migrations/001.sql",
    "bash -c 'echo x >/dev/null>\"$1\"' x migrations/001.sql",
    "bash -c 'cat src/a.py >&\"$1\"' x migrations/001.sql",
]


def test_descriptor_duplication_is_not_a_write(tmp_path: Path) -> None:
    for i, command in enumerate(FD_DUP_ALLOW):
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"fd{i}-{int(scoped)}"), command, scoped=scoped)
            assert decision == "allow", (command, scoped, reason)


def test_write_next_to_descriptor_duplication_is_denied(tmp_path: Path) -> None:
    for i, command in enumerate(FD_DUP_DENY):
        for scoped in (False, True):
            decision, reason = _bash(_repo(tmp_path / f"fdw{i}-{int(scoped)}"), command, scoped=scoped)
            assert decision == "deny", (command, scoped, reason)

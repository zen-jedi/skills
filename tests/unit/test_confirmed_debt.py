"""Follow-ups replayed on 2026-12-30: false refusals taken from real sessions, and one directory bypass.

Every allowed command has a neighbour that really writes and must stay refused.
"""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

DIRECT = {
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
    "tampered": None,
}
TAMPERED = {**DIRECT, "allowed_paths": [], "tampered": ".lcb/scope.json is missing"}
POLICY = {"schema_version": "1.0", "protected_paths": ["migrations/**"], "verify_commands": [["true"]],
          "ci_commands": [["true"]], "locked_tests": [], "approvers": []}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("confirmed") / "repo", files={
        "src/a.py": "", "docs/x.md": "", "migrations/001.sql": "",
    })


def check(repo, line, scope, policy=None):
    return shell_guard._check_run_command(
        repo, repo, scope, line, policy, check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("line", [
    "ls 2>/dev/null", "cat src/a.py >/dev/null", "ls &>/dev/null", "ls >/dev/stderr",
    "git log --oneline 2>/dev/null | head -3", "grep -r x src 2>/dev/null || true",
])
def test_tampered_scope_allows_readers_that_discard_output(repo, line):
    assert check(repo, line, TAMPERED) is None


@pytest.mark.parametrize("line", [
    "ls > out.txt", "ls 2>/dev/null > out.txt", "rm src/a.py 2>/dev/null", "ls 2>/dev/null; touch src/z",
    "ls >/dev/null/../../src/z", "ls >/dev/nul", "sed -i s/a/b/ src/a.py 2>/dev/null",
    "bash -c 'rm src/a.py' 2>/dev/null", "tee src/a.py >/dev/null",
])
def test_tampered_scope_still_refuses_writes_beside_a_null_redirect(repo, line):
    assert "Next:" in (check(repo, line, TAMPERED) or "")


def test_unknown_directory_allows_a_reader_that_discards_output(repo):
    assert check(repo, 'cd "$X" && ls 2>/dev/null', DIRECT) is None
    for write in ("ls > z", "touch z 2>/dev/null"):
        assert "cannot prove" in (check(repo, f'cd "$X" && {write}', DIRECT) or "")


@pytest.mark.parametrize("line", ["unzip -l a.zip", "unzip -t a.zip", "unzip -Z1 a.zip", "unzip -v a.zip src/x"])
def test_unzip_list_and_test_modes_are_not_extraction(repo, line):
    assert check(repo, line, DIRECT) is None


@pytest.mark.parametrize("line", [
    "unzip a.zip", "unzip -o a.zip", "unzip -lo a.zip", "unzip a.zip -l", "unzip -l a.zip -d .", "unzip -q a.zip",
    'unzip $MODE a.zip', "unzip -l a.zip; unzip a.zip",
])
def test_unzip_extraction_and_unproven_modes_stay_refused(repo, line):
    assert "LCB state" in (check(repo, line, DIRECT) or "")


@pytest.mark.parametrize("line", [
    "touch -d '2 hours ago' src/a.py", "touch -t 202601010000 src/a.py", "touch -r docs/x.md src/a.py",
    "touch -cd yesterday src/a.py", "touch --reference docs/x.md src/a.py", "touch --date now src/a.py",
    "truncate -s 0 src/a.py", "truncate -cs 0 src/a.py", "truncate -r docs/x.md src/a.py",
])
def test_timestamp_and_size_values_are_not_written_files(repo, line):
    assert check(repo, line, DIRECT) is None


@pytest.mark.parametrize("line", [
    "touch -d now docs/x.md", "touch -r src/a.py docs/x.md", "touch -rd docs/x.md", "touch -dnow docs/x.md",
    "touch -c docs/x.md", "touch -- docs/x.md", "touch src/a.py -d now docs/x.md", "touch -- -d docs/x.md",
    "truncate -s0 docs/x.md", "truncate -o docs/x.md", "truncate -s 0 src/a.py docs/x.md",
    "rm -r docs/x.md", "rm -d docs/x.md", "shred -s docs/x.md",
    # The shell can expand the value into a value and more files.
    "truncate -r docs/* src/a.py", "touch -r docs/[xy].md src/a.py", "touch -r docs/x.md* src/a.py",
    "touch --reference docs/? src/a.py", "truncate -s {0,docs/x.md} src/a.py",
    # POSIX option order: after the first file, `-d` and its value are files too.
    "POSIXLY_CORRECT=1 touch src/a.py -d docs/new.md", "truncate -s0 src/a.py -s docs/x.md",
])
def test_files_after_option_values_are_still_checked(repo, line):
    assert "outside allowed_paths" in (check(repo, line, DIRECT) or "")


@pytest.mark.parametrize("line", [
    "bash -c 'truncate -s \"$@\" src/a.py' x 0 migrations/001.sql",
    "bash -c 'truncate -s $1 src/a.py' x '0 migrations/001.sql'",
    "for f in '0 migrations/001.sql'; do truncate -s $f src/a.py; done",
    "X='0 migrations/001.sql'; truncate -s $X src/a.py", "truncate -s $(echo 0 migrations/001.sql) src/a.py",
    "touch -d `echo now migrations/new.sql` src/a.py", 'touch -d "$WHEN" src/a.py',
])
def test_expanded_option_values_stay_refused_under_a_scope(repo, line):
    assert "Next:" in (check(repo, line, DIRECT) or "")


@pytest.mark.parametrize("command", ["grep -n x", "head -2", "tail -n1", "sha256sum", "ls -l", "stat"])
def test_xargs_null_input_reaches_known_readers(repo, command):
    assert check(repo, f"git ls-files -z | xargs -0 {command}", DIRECT) is None


@pytest.mark.parametrize("command", [
    "rm", "touch", "sed -i s/a/b/", "sort -o out", "python3 x.py", "sh -c 'rm \"$@\"' _", "env head", "head > out",
])
def test_xargs_null_input_still_refuses_everything_else(repo, command):
    assert "Next:" in (check(repo, f"git ls-files -z | xargs -0 {command}", DIRECT) or "")


@pytest.mark.parametrize("line", [
    "time cd migrations; rm 001.sql", "time -p cd migrations && touch 002.sql", "time cd src; rm ../migrations/001.sql",
    "time builtin cd migrations; rm 001.sql", "bash -c 'time cd migrations; touch \"$1\"' x 002.sql",
    "time pushd migrations; rm 001.sql",
])
def test_timed_directory_changes_reach_protected_paths(repo, line):
    assert "protected" in (check(repo, line, None, POLICY) or "")


@pytest.mark.parametrize("line", [
    "time cd src && touch new.py", "time cd docs; ls", "time make", "echo time cd migrations; rm src/a.py",
])
def test_timed_commands_elsewhere_stay_allowed(repo, line):
    assert check(repo, line, None, POLICY) is None


def test_external_time_does_not_move_the_caller(repo):
    """`command time cd src` runs in a child, so the next relative write is still judged from the root."""
    assert "protected" in (check(repo, "command time cd src; rm migrations/001.sql", None, POLICY) or "")


# Commands FOLLOWUPS recorded as allowed although they change migrations/. Each one was run in an isolated copy
# on 2026-12-30 and did change it. The guard now refuses all of them, so the entries are closed by this list.
RECORDED_BYPASSES = [
    'cd "$X" && touch 002.sql',
    "env -iu Q -C migrations rm 001.sql",
    "rm migrations/[[:digit:]]*.sql",
    "find migrations/[^z]* -delete",
    "bash -c 'echo >/dev/null; for f do rm \"$f\"; done' x migrations/001.sql",
    "bash -c 'rm \"$1\"' x migrations/001.sql # it's",
    "bash -c 'rm \"$2\"' x '>' migrations/001.sql",
    "bash -c '(cd migrations && rm \"$1\")' x 001.sql",
    "bash -c 'rm \"${!#}\"' migrations/001.sql",
    "bash -c 'rm \"${@:0}\"' migrations/001.sql",
    "true & bash -c 'rm \"$1\"' x migrations/001.sql",
    "( bash -c 'rm \"$1\"' x migrations/001.sql )",
    "{ bash -c 'rm \"$1\"' x migrations/001.sql; }",
    "if true; then bash -c 'rm \"$1\"' x migrations/001.sql; fi",
    "! bash -c 'rm \"$1\"' x migrations/001.sql",
    "echo $(bash -c 'rm \"$1\"' x migrations/001.sql)",
    "</dev/null bash -c 'rm \"$1\"' x migrations/001.sql",
    'for f in migrations/001.sql; do rm "$f"; done',
    'f(){ rm "$1"; }; f migrations/001.sql',
    'function g { rm "$1"; }; g migrations/001.sql',
    "$'rm' migrations/001.sql",
    "bash -c $'rm migrations/001.sql'",
    "bash -c 'builtin cd migrations && rm \"$1\"' x 001.sql",
    "cd src & rm migrations/001.sql",
    "bash -c 'if cd migrations; then touch \"$1\"; fi' x 002.sql",
    "bash -c 'while cd migrations; do touch \"$1\"; break; done' x 002.sql",
    "bash -c '! cd migrations; touch \"$1\"' x 002.sql",
    "builtin cd migrations && busybox rm 001.sql",
    "command cd migrations && command time -o 001.sql true",
    "pushd migrations && busybox rm 001.sql",
    "command time <<< word -o migrations/001.sql true",
    "command time {-o,migrations/001.sql,true}",
    "echo 'p;q & rm 001.sql & r'; cd migrations; echo 'a;b' & rm 001.sql",
    "true |& sh -c 'rm migrations/001.sql; true'",
    "true |&>/tmp/x sh -c 'rm migrations/001.sql'",
    "find . -name '*.pyc' -exec rm -rf migrations \\;",
    "cd docs && find - ../migrations -delete",
    "find . -name src -exec rm -rf {}/../migrations \\;",
    "git config --file migrations/001.sql key.name value",
    "GIT_CONFIG=migrations/001.sql git config a.b c",
    " ".join(f"cd d{n} &" for n in range(20)) + " cd migrations; touch 002.sql",
]


@pytest.mark.parametrize("scope", [None, DIRECT], ids=["policy", "scope"])
@pytest.mark.parametrize("line", RECORDED_BYPASSES)
def test_recorded_bypasses_no_longer_reproduce(repo, line, scope):
    reason = check(repo, line, scope, POLICY)
    assert reason and "Next:" in reason and "LCB guard failed" not in reason


# Refused by design or judged too costly to read. An accepted limit that starts to pass should be noticed.
@pytest.mark.parametrize("line", [
    "cat .lcb/scope.json | python3 -m json.tool", "python3 -c \"print('.lcb')\"",
    "bash -euo pipefail -c 'python3 -c 1'", "unzip -p a.zip x",
])
def test_accepted_false_refusals_are_pinned(repo, line):
    assert "Next:" in (check(repo, line, DIRECT) or "")


@pytest.mark.parametrize("line", [
    "A=$(( $(date +%s) + 1 ))", 'sed -n "$(( $(grep -n x src/a.py | cut -d: -f1) + 5 )),+4p" src/a.py',
    'echo "$(( ($(date +%s)-START)/60 )) min"', "echo $(( $(( $(date +%s) )) + ${N:-$(date +%s)} ))",
])
def test_a_reading_command_inside_arithmetic_is_allowed(repo, line):
    assert check(repo, line, DIRECT, POLICY) is None


@pytest.mark.parametrize("line", [
    "echo $(( $(rm migrations/001.sql) + 1 ))", 'echo "$(( 1 + $(( $(rm migrations/001.sql) )) ))"',
    "echo $(( ${N:-$(rm migrations/001.sql)} ))", "echo $(( `rm migrations/001.sql` ))", "echo $(( $(rm .lcb/scope.json) ))",
    "echo $((rm migrations/001.sql); $(ls src))",
    "cat <<E\n$(( $(rm migrations/001.sql) ))\nE",
])
def test_a_writing_command_inside_arithmetic_is_refused(repo, line):
    assert "Next:" in (check(repo, line, DIRECT, POLICY) or "")


@pytest.mark.parametrize("line", [
    'rm -rf "$X"', 'find "$X" -delete', "git ls-files migrations | xargs rm", "bash x.sh", "git reset --hard HEAD~1",
    "export GIT_CONFIG=migrations/001.sql; git config a.b c",
])
def test_accepted_policy_only_limits_are_pinned(repo, line):
    """Without a scope the guard judges named targets only. CI compares the change with the base policy."""
    assert check(repo, line, None, POLICY) is None

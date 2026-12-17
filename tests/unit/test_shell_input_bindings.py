"""W18 and W22 follow-ups. Inputs are data for the pretool guard, never executed."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib import guard, policy, shell_guard, shell_tokens

POLICY = {"protected_paths": ["migrations/**"], "locked_tests": []}
SCOPE = {
    "lane": "direct", "allowed_paths": ["**"], "locked_test_paths": [],
    "max_nontest_files": 10, "tampered": None,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    root = init_git_repo(tmp_path_factory.mktemp("inputs") / "repo", files={
        "src/i/001.sql": "", "src/log": "", "migrations/001.sql": "", "docs/guide.md": "",
    })
    (root / "src/a").symlink_to("../migrations")
    (root / "src/[id]").symlink_to("../migrations")
    return root


def check(repo, source, scope=None, rules=POLICY, budget=None):
    return shell_guard._check_run_command(
        repo, repo, scope, source, set(), rules, check_write=guard._check_proposed_write,
        _work_budget=budget,
    )


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
@pytest.mark.parametrize("source", [
    "bash -s -- migrations/001.sql <<'EOF'\nrm \"$1\"\nEOF",
    "sh -s migrations/001.sql <<-\"DOC\"\n\ttouch \"$1\"\n\tDOC",
    """bash -es -- src/log migrations/001.sql <<< 'rm "$2"'""",
    """dash -s migrations/001.sql <<< 'tee "$1"'""",
    """busybox sh -s -- migrations/001.sql <<< 'rm "$@"'""",
    """env bash -s -- migrations/001.sql <<< 'rm "$1"'""",
    """nice -n 5 sh -s migrations/001.sql <<< 'touch "$1"'""",
    """bash -o pipefail -s -- migrations/001.sql <<< 'touch "$1"'""",
    """bash -s -- -c ignored migrations/001.sql <<< 'touch "$3"'""",
    """cd migrations && sh -s -- new.sql <<< 'touch "$1"'""",
    """env -C migrations bash -s -- new.sql <<< 'touch "$1"'""",
    """env -S 'bash -s --' migrations/001.sql <<< 'touch "$1"'""",
    """sh -s -- 001.sql <<< 'cd migrations && rm "$1"'""",
    """bash -s -- migrations/001.sql <<< 'cat "$1"'; bash -s -- migrations/001.sql <<< 'rm "$1"'""",
    "cat <<'A'; bash -s migrations/001.sql <<'B'\ncat \"$1\"\nA\nrm \"$1\"\nB",
    """sh -s -- migrations/001.sql <<< 'echo ok; rm "$1"'""",
    """bash -s -- migrations/001.sql <<< 'echo hi > "$1"'""",
    """bash -s -- src/[^i]/001.sql <<< 'touch "$1"'""",
    """bash -c 'touch "$1"' name src/[^i]/001.sql""",
    """bash -c 'touch "$1"' name src/'[id]'/*.sql""",
    """bash -c 'touch "$1"' name src/[[:alpha:]]/001.sql""",
])
def test_positional_writes(repo, source, scope):
    reason = check(repo, source, scope)
    assert reason and "Next:" in reason, (source, reason)
    assert any(term in reason for term in ("positional", "migrations", "POSIX", "dynamic cd", "expansion", "redirect target")), reason


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
@pytest.mark.parametrize("source", [
    """bash -s -- migrations/001.sql <<< 'cat "$1"'""",
    """sh -s -- migrations/001.sql <<< 'printf "%s" "$@"'""",
    """bash -s -- migrations/001.sql <<< 'touch src/log'""",
    """bash -s -- src/log <<< 'touch "$1"'""",
    """env bash -s -- src/log <<< 'touch "$1"'""",
    """bash -c cat migrations/001.sql <<< 'rm "$1"'""",
    """bash -sc cat migrations/001.sql <<< 'rm "$1"'""",
    """bash -cs cat migrations/001.sql <<< 'rm "$1"'""",
    """cat -s migrations/001.sql <<< 'rm "$1"'""",
    """sh script.sh -s migrations/001.sql <<< 'echo ok'""",
    """sh -s -- migrations/001.sql <<< 'cat "$1"'; sh -s -- src/log <<< 'touch "$1"'""",
    """bash -c 'touch "$1"' name src/[ij]/001.sql""",
    """bash -c 'cat "$1"' name src/[[:alpha:]]/001.sql""",
    "cat <<'A'; bash -s migrations/001.sql <<'B'\nrm \"$1\"\nA\ncat \"$1\"\nB",
])
def test_reads_and_static_writes(repo, source, scope):
    assert check(repo, source, scope) is None


def test_stdin_has_no_name_slot(repo):
    reason = check(repo, """bash -s -- migrations/001.sql <<< 'touch "$1"'""", SCOPE)
    assert reason and "positional" in reason and "migrations/001.sql" in reason, reason
    assert "-c" not in reason.split(":", 1)[0]


def test_no_enrollment(repo):
    assert check(repo, """bash -s -- migrations/001.sql <<< 'rm "$1"'""", rules=None) is None


def test_stdin_uses_shared_work_limit(repo):
    source = """bash -s -- src/log src/i/001.sql <<< 'rm "$@"'"""
    assert check(repo, source, budget=[3]) is None
    reason = check(repo, source, budget=[2])
    assert reason and "positional" in reason and "Next:" in reason, reason


def test_stdin_source_is_parsed_once_per_occurrence(repo, monkeypatch):
    original = shell_tokens.tokenize
    seen = []

    def record(source):
        seen.append(str(source))
        return original(source)

    monkeypatch.setattr(shell_tokens, "tokenize", record)
    line = """bash -s -- src/log <<< 'touch "$1"'; bash -s -- migrations/001.sql <<< 'rm "$1"'"""
    reason = check(repo, line)
    assert seen == [line, 'touch "$1"', 'rm "$1"']
    assert reason and "migrations" in reason, reason


def test_tracked_protection_is_read_once_per_invocation(tmp_path, monkeypatch):
    root = init_git_repo(tmp_path / "repo", files={"src/log": "", "migrations/001.sql": ""})
    calls = []
    original = policy.run_git

    def record(root, args, *pos, **kwargs):
        if "ls-files" in args and "-z" in args:
            calls.append(tuple(args))
        return original(root, args, *pos, **kwargs)

    monkeypatch.setattr(policy, "run_git", record)
    source = """bash -c 'cd src && touch "$1"' name later.sql; sh -c 'cd src && rm "$1"' name later.sql"""
    assert check(root, source) is None
    assert len(calls) == 1, calls
    (root / "migrations/later.sql").touch()
    git_run(root, "add", "migrations/later.sql")
    reason = check(root, source)
    assert reason and "later.sql" in reason
    assert len(calls) == 2, calls

def test_existing_scoped_dynamic_removal_still_wins(repo):
    reason = check(repo, """bash -s -- src/log <<< 'rm "$1"'""", SCOPE)
    assert reason and "expansion" in reason, reason


def test_scoped_first_input_outside_allowed_paths(repo):
    scope = {**SCOPE, "allowed_paths": ["src/**", "$1"]}
    reason = check(repo, """bash -s -- docs/guide.md <<< 'touch "$1"'""", scope)
    assert reason and "docs/guide.md" in reason and "outside allowed_paths" in reason, reason


@pytest.mark.parametrize("source", [
    """bash -s -- migrations/001.sql 3<<< 'touch "$1"' <<< 'cat "$1"'""",
    """sh -s migrations/001.sql <<< 'touch "$1"' 0<<< 'cat "$1"'""",
    """env -C src sh -s -- log <<< 'touch "$1"'""",
    """env -S 'sh -s' src/log <<< 'touch "$1"'""",
])
def test_only_the_active_stdin_receives_argument_bindings(repo, source):
    assert check(repo, source) is None


@pytest.mark.parametrize("source", [
    """bash -s -- migrations/001.sql 00<<< 'touch "$1"' 3<<< 'cat "$1"'""",
    """bash -s -- migrations/001.sql <<< 'cat "$1"' <<< 'touch "$1"'""",
    """env -C migrations -S 'bash -s --' new.sql <<< 'touch "$1"'""",
])
def test_effective_stdin_and_changed_directory(repo, source):
    reason = check(repo, source)
    assert reason and "migrations" in reason, reason


def test_find_and_nested_scripts_share_the_index(repo, monkeypatch):
    original = policy.run_git
    calls = []

    def record(root, args, *pos, **kwargs):
        if "ls-files" in args and "-z" in args:
            calls.append(tuple(args))
        return original(root, args, *pos, **kwargs)

    monkeypatch.setattr(policy, "run_git", record)
    line = """find src -name '*.pyc' -delete; bash -c 'cd src && touch "$1"' x log"""
    assert check(repo, line) is None
    assert len(calls) == 1, calls
    assert check(repo, "find migrations -delete")
    assert len(calls) == 2, calls


@pytest.mark.parametrize("source", [
    """nice env -C migrations bash -s -- new.sql <<< 'touch "$1"'""",
    """timeout 5 env -S 'sh -s --' migrations/001.sql <<< 'touch "$1"'""",
    """bash -c 'touch "$@"' name 'src/[[:alpha:]]/001.sql' src/[[:alpha:]]/001.sql""",
    """sh -s -- 'src/[[:alpha:]]/001.sql' src/[[:alpha:]]/001.sql <<< 'touch "$@"'""",
])
def test_nested_wrappers_and_distinct_quote_maps(repo, source):
    reason = check(repo, source)
    assert reason and ("migrations" in reason or "POSIX" in reason), reason


def test_repeated_identically_quoted_inputs_do_not_spend_the_budget_twice(repo):
    source = """bash -s -- 'src/[[:alpha:]]/001.sql' 'src/[[:alpha:]]/001.sql' <<< 'touch "$@"'"""
    assert check(repo, source, budget=[2]) is None


def test_bash_named_fd_is_not_stdin(repo):
    source = """bash -s -- migrations/001.sql <<< 'touch "$1"' {log}<<< 'cat "$1"'"""
    reason = check(repo, source)
    assert reason and "migrations/001.sql" in reason, reason
    assert check(repo, """bash -s -- migrations/001.sql <<< 'cat "$1"' {log}<<< 'touch "$1"'""") is None


def test_nonzero_fd_does_not_supply_a_script_to_a_pipeline(repo):
    reason = check(repo, "printf x | bash -s 3<<< 'cat'")
    assert reason and "pipeline" in reason and "Next:" in reason

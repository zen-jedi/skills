"""The new-path rule follows real writer arguments through shell wrappers."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("inputs") / "project", files={
        "migrations/001.sql": "", "src/main.py": "", "docs/index": "",
    })


def check(repo, source, rule="migrations/*.sql", *, budget=None):
    return shell_guard._check_run_command(
        repo, repo, None, source, set(), {"protected_paths": [rule], "locked_tests": []},
        check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize("line", [
    """bash -c 'touch "$1"' _ 002.sql""",
    """sh -c 'touch "${1}"' _ 002.sql""",
    """sh -c 'touch "$0"' 002.sql""",
    """bash -c 'touch "$2"' _ notes 002.sql""",
    """sh -c 'touch "$@"' _ notes 002.sql""",
    """sh -c 'cp "$1" "$2"' _ notes 002.sql""",
    """sh -c 'env touch "$1"' _ 002.sql""",
    """env bash -c 'touch "$1"' _ 002.sql""",
    """busybox sh -c 'touch "$1"' _ 002.sql""",
    """sh -s -- 002.sql <<< 'touch "$1"'""",
    """sh -s -- 002.sql <<'EOF'
touch "$1"
EOF""",
    """sh -c 'touch "$1"' _ project/migrations/002.sql""",
    """bash -c 'touch "$1"' _ notes; bash -c 'touch "$1"' _ 002.sql""",
    "/usr/bin/time -o 002.sql true", "time --output=002.sql true", "env time -ao002.sql true",
    "/usr/bin/time -o project/migrations/002.sql true", "timeout 5 touch 002.sql",
])
def test_protected_destinations_after_dynamic_cd(repo, line):
    reason = check(repo, 'cd "$X" && ' + line)
    assert reason and "protected" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("source", [
    """sh -c 'cd "$DIR"; touch "$1"' _ 002.sql""",
    """bash -c 'cd "$X" && touch "$0"' 002.sql""",
    """sh -s -- 002.sql <<< 'cd "$X"; touch "$1"'""",
    """bash -c 'cd "$X" && time -o 002.sql true'""",
    """sh -c 'cd "$X" && cp notes "$1"' _ 002.sql""",
])
def test_dynamic_change_in_the_script(repo, source):
    assert "protected" in (check(repo, source) or "")


@pytest.mark.parametrize("line", [
    """bash -c 'cat "$1"' _ 002.sql""",
    """bash -c 'touch "$1"' 002.sql notes""",
    """sh -c 'cp "$1" "$2"' _ 002.sql notes""",
    """sh -c 'touch "$1"' _ notes 002.sql""",
    """sh -c 'touch "$1"' _ notes; sh -c 'touch "$1"' _ output""",
    """sh -c 'rm "$1"' _ 002.sql""",
    """sh -s -- 002.sql <<< 'cat "$1"'""",
    "time -o notes true", "/usr/bin/time -f 002.sql true", "time -o /tmp/002.sql true",
    "time -o project/002.sql true",
])
def test_unused_slots_readers_and_unrelated_outputs(repo, line):
    assert check(repo, 'cd "$X" && ' + line) is None


@pytest.mark.parametrize("line", [
    """bash -c 'touch "$1"' _ project/001.sql""",
    """env bash -c 'touch "$1"' _ project/src/main.py""",
    """sh -s -- project/src/main.py <<< 'touch "$1"'""",
    """bash -c 'touch "$1"' _ /tmp/a""",
])
def test_parameter_names_are_not_new_files(repo, line):
    assert check(repo, 'cd "$X" && ' + line, "migrations/**") is None


def test_static_script_cd_does_not_turn_into_an_arbitrary_directory(repo):
    assert check(repo, """sh -c 'cd src && touch "$1"' name 002.sql""") is None
    assert check(repo, """sh -c 'touch "$1"; cd "$DIR"' name 002.sql""") is None
    assert check(repo, """cd src || env touch 002.sql""") is None
    assert check(repo, """cd src || /usr/bin/time -o 002.sql true""") is None


@pytest.mark.parametrize("writer", ["touch 002.sql", "env touch 002.sql", "/usr/bin/time -o 002.sql true"])
def test_literal_pushd_retains_its_actual_alternative(repo, writer):
    assert check(repo, "pushd src && " + writer) is None
    reason = check(repo, "pushd migrations && " + writer)
    assert reason and "protected" in reason, reason
    assert check(repo, 'pushd "$DIR" && ' + writer)
    assert check(repo, "pushd +1 && " + writer)
    assert check(repo, 'cd "$X" && pushd src && ' + writer)


@pytest.mark.parametrize("body", [
    "for i in a; do touch notes; done", "for i in a; do rm file; done", "f() { rm file; }; f",
])
def test_nested_compound_guard_keeps_its_conservative_cwd(repo, body):
    reason = check(repo, f"cd src || sh -c '{body}'")
    assert reason and "loop or function" in reason, reason


@pytest.mark.parametrize("line", [
    'cd "$X" && time -o report true',
    'cd "$X" && /usr/bin/time --output=report true',
    'cd "$X" && env time -ao report true',
    'pushd "$X" && time -o report true',
])
def test_scope_including_every_path_cannot_override_the_creation_policy(repo, line):
    scope = {
        "lane": "direct", "allowed_paths": ["**"], "locked_test_paths": [],
        "max_nontest_files": 10, "tampered": None,
    }
    rules = {"protected_paths": ["migrations/**"], "locked_tests": []}

    def scoped(source):
        return shell_guard._check_run_command(
            repo, repo, scope, source, set(), rules, check_write=guard._check_proposed_write,
        )

    assert "protected" in (scoped(line) or "")
    assert scoped("cd src && time -o report true") is None
    assert scoped("pushd src && time -o report true") is None
    assert scoped('cd "$X" && time -f report true') is None

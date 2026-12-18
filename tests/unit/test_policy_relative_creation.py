"""Untracked destinations under a committed protection rule after a dynamic cd."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, policy, shell_guard


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    root = init_git_repo(tmp_path_factory.mktemp("creation") / "project", files={
        "migrations/001.sql": "", "migrations/archive/.keep": "", "docs/index": "",
        "src/main.py": "", "db/tenant-a/schema/.keep": "", "secrets/.keep": "",
    })
    (root / "migrations/local.sql").touch()
    (root / "empty").mkdir()
    return root


def check(repo, command, rules=("migrations/**",), *, budget=None):
    return shell_guard._check_run_command(
        repo, repo, None, command, set(),
        None if rules is None else {"protected_paths": list(rules), "locked_tests": []},
        check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize("prefix", [
    'cd "$X" && ', 'cd "${location}" ; ', 'cd "$(pwd)" && ', 'cd ~/work && ',
    'command cd "$X" && ', 'builtin cd "$X" && ', 'pushd "$X" && ', 'popd && ',
    'if true; then cd "$X"; fi; ', 'cd "$X" && cd docs && ',
])
def test_creating_an_untracked_sibling_after_directory_change(repo, prefix):
    reason = check(repo, prefix + "touch 002.sql")
    assert reason and "protected" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("line", [
    "touch local.sql", "touch ./new", "touch archive/new.sql", "touch project/migrations/new.sql",
    "touch docs/../002.sql", "touch 'new file'", "touch -- 002.sql",
    "touch first second", "cp /dev/null 002.sql", "install /dev/null 002.sql",
    "tee 002.sql", "dd if=/dev/null of=002.sql", "truncate -s 0 002.sql",
    "ln -s /tmp/source 002.sql", "mv /tmp/source 002.sql", "rsync /tmp/source 002.sql",
    "echo ok >002.sql", "printf x >>002.sql", "cat 2>002.sql", "rm notes.txt >002.sql",
    ">002.sql", "env touch 002.sql", "sh -c 'touch 002.sql'", "(touch 002.sql)",
    "find src -fprint 002.sql", r"find src -exec touch 002.sql \;",
])
def test_creation_destinations_include_redirects_and_nested_commands(repo, line):
    reason = check(repo, 'cd "$X" && ' + line)
    assert reason and "protected" in reason and "Next:" in reason, reason


@pytest.mark.parametrize(("pattern", "word"), [
    ("migrations/*.sql", "002.sql"), ("migrations/**/new.???", "new.sql"),
    ("migrations/[0-9]*.sql", "002.sql"), ("migrations/", "draft"),
    ("migrations", "draft"), ("db/*/schema/*.sql", "002.sql"),
    ("db/**/schema/*.sql", "schema/002.sql"), ("empty/*.sql", "002.sql"),
    ("secrets/server.key", "server.key"), ("secrets/server.key", "server.{crt,key}"),
    ("**/config.lock", "config.lock"), ("migrations/*.sql", "project/migrations/002.sql"),
])
def test_match_the_real_rule_even_without_an_existing_matching_file(repo, pattern, word):
    reason = check(repo, 'cd "$X" && touch ' + word, [pattern])
    assert reason and "protected" in reason, reason


@pytest.mark.parametrize("line", [
    'cd $HOME && touch x', 'cd "$HOME" && touch x', 'cd "$X" && rm notes.txt',
    'cd "$X" && unlink notes.txt', 'cd "$X" && rmdir notes', 'cd "$X" && cat 002.sql',
    'cd "$X" && echo 002.sql', 'cd "$X" && test -f 002.sql',
    'cd "$X" && echo x > /tmp/report', 'cd "$X" && touch project/001.sql',
    'cd "$X" && touch project/src/main.py', 'cd "$X" && touch nonexistent/002.sql',
    'cd "$X" && touch docs/index', 'cd src && touch 002.sql', 'cd src || touch 002.sql',
    '(cd "$X"); touch 002.sql', 'touch 002.sql', 'cd "$X" > 002.sql',
])
def test_readers_and_known_unrelated_targets_stay_allowed(repo, line):
    assert check(repo, line) is None


@pytest.mark.parametrize(("rule", "target"), [
    ("migrations/*.sql", "notes.txt"), ("migrations/*.sql", "archive/002.sql"),
    ("migrations/*.sql", "project/002.sql"), ("db/*/schema/*.sql", "schema/notes"),
    ("secrets/server.key", "client.key"), ("no-such-dir/*.sql", "002.sql"),
    ("*.sql", "notes"), ("secrets/[a-b].key", "c.key"),
])
def test_near_misses_do_not_inherit_the_directory_rule(repo, rule, target):
    assert check(repo, 'cd "$X" && touch ' + target, [rule]) is None


def test_policy_and_working_directory_boundaries(repo):
    assert check(repo, 'cd "$X" && touch 002.sql', None) is None
    assert check(repo, 'cd "$X" && touch 002.sql', []) is None
    assert check(repo, f'cd "$X" && cd "{repo}/src" && touch 002.sql') is None
    assert check(repo, 'cd $HOME && touch 001.sql')
    assert check(repo, 'HOME=migrations; cd "$HOME" && touch 002.sql')
    assert check(repo, 'cd "$X" && touch .lcb-policy.json')


def test_one_snapshot_for_a_nested_walk_and_a_fresh_one_for_the_next(repo, monkeypatch):
    reads = []
    original = policy.run_git

    def record(root, args, *pos, **kwargs):
        if "ls-files" in args:
            reads.append(args)
        return original(root, args, *pos, **kwargs)

    monkeypatch.setattr(policy, "run_git", record)
    command = """cd "$X" && touch notes.txt && sh -c 'touch 002.sql'"""
    assert check(repo, command, ["migrations/*.sql"])
    assert len(reads) == 1
    assert check(repo, command, ["migrations/*.csv"]) is None
    assert len(reads) == 2

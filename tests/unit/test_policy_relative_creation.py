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


@pytest.mark.parametrize("line", [
    "touch -r 002.sql notes", "touch -t 202601020304 notes",
    "truncate --size 1024 notes", "truncate -r 002.sql notes", "mv 002.sql notes",
    "ln 002.sql notes", "cp 002.sql notes", "cat 002.sql >notes",
    "find src -name -fprint -print", r"find src -exec echo -fprint 002.sql \;",
])
def test_read_operands_are_not_new_destinations(repo, line):
    assert check(repo, 'cd "$X" && ' + line, ["migrations/*.sql", "migrations/1024", "migrations/202601020304"]) is None


@pytest.mark.parametrize("line", [
    "touch -- -new.sql", "touch -r notes 002.sql", "truncate -s 0 002.sql",
    "touch -- 002.sql", "cp -t archive /tmp/002.sql", "mv -t archive /tmp/002.sql",
])
def test_creation_operands_still_work_after_options(repo, line):
    reason = check(repo, 'cd "$X" && ' + line, ["migrations/**/*.sql"])
    assert reason and "protected" in reason, reason


def test_home_is_checked_at_its_actual_location(repo, monkeypatch):
    monkeypatch.setenv("HOME", str(repo / "migrations"))
    assert check(repo, 'cd "$HOME" && touch new.sql')
    assert check(repo, 'cd "$HOME" && touch 001.sql')


def test_nested_parents_and_work_limit(tmp_path):
    repo = init_git_repo(tmp_path / "r", files={"migrations/v1/region/.keep": ""})
    assert check(repo, 'cd "$X" && touch region/002.sql')
    assert check(repo, 'cd "$X" && touch notes', ["migrations/*.sql"], budget=[0])


@pytest.mark.parametrize("line", [
    "ln -t migrations /tmp/002.new", "ln -st migrations /tmp/002.new",
    "ln -stmigrations /tmp/002.new", "ln --target-directory=migrations /tmp/002.new",
    "ln -s --target-directory migrations /tmp/other /tmp/002.new",
    "ln -s /tmp/002.new migrations", "ln -s /tmp/002.new", "ln -t . /tmp/002.new",
    "ln -t migrations -- /tmp/002.new", "ln -sT /tmp/other 002.new",
])
def test_link_destination_is_the_new_entry_not_just_the_option_value(repo, line):
    reason = check(repo, 'cd "$X" && ' + line, ["migrations/*.new"])
    assert reason and "protected" in reason, reason


@pytest.mark.parametrize("line", [
    "ln -st migrations /tmp/other", "ln -s /tmp/002.new other", "ln -s /tmp/002.new docs",
    "ln -t docs /tmp/002.new", "touch -ar 002.new notes", "touch -amr 002.new notes",
    "touch -cr 002.new notes", "touch -mr002.new notes", "truncate -cr 002.new notes",
])
def test_option_arguments_and_unrelated_link_entries_stay_allowed(repo, line):
    assert check(repo, 'cd "$X" && ' + line, ["migrations/*.new"]) is None


@pytest.mark.parametrize("pattern", ["**/config.lock", "tenants/*/*.sql"])
def test_leaf_misses_do_not_spend_the_budget_once_per_directory(tmp_path, pattern):
    repo = init_git_repo(tmp_path / "project", files={f"tenants/t{i}/file": "" for i in range(500)})
    assert check(repo, 'cd "$X" && touch a b c d e f g h i j', [pattern]) is None
    name = "config.lock" if pattern.endswith(".lock") else "002.sql"
    assert "protected" in (check(repo, 'cd "$X" && touch ' + name, [pattern]) or "")


@pytest.mark.parametrize("writer", ["cp", "mv", "install"])
def test_implicit_directory_destination_adds_the_source_basename(repo, writer):
    rule = ["migrations/*.new"]
    assert check(repo, f'cd "$X" && {writer} /tmp/002.new migrations', rule)
    assert check(repo, f'cd "$X" && {writer} /tmp/002.new docs', rule) is None
    assert check(repo, f'cd "$X" && {writer} -T /tmp/002.new migrations', rule) is None


@pytest.mark.parametrize("writer", ["touch", "truncate -s0", "tee"])
def test_find_selection_is_not_an_invented_literal_brace_filename(repo, writer):
    command = 'cd "$X" && find project/src -exec ' + writer
    assert check(repo, command + r" {} \;") is None
    assert check(repo, command + r" {} new.sql \;")

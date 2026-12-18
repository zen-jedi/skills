"""A protected directory does not need a tracked child to exist."""

from __future__ import annotations

import os

import pytest

from conftest import init_git_repo
from lib import guard, policy, shell_guard


@pytest.fixture
def repo(tmp_path):
    return init_git_repo(tmp_path / "repo", files={"db/README": "", "src/main.py": ""})


def check(repo, source, rules=("db/*/schema/*.sql",), *, budget=None):
    return shell_guard._check_run_command(
        repo, repo, None, source, set(), {"protected_paths": list(rules), "locked_tests": []},
        check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize(("pattern", "parent"), [
    ("db/*/schema/*.sql", "db/team-a/schema"),
    ("db/team-?/schema/*.sql", "db/team-a/schema"),
    ("db/team-[ab]/schema/*.sql", "db/team-b/schema"),
    ("db/team-[ab]/schema/*.sql", "db/team-[ab]/schema"),
    ("db/team-[!a]/schema/*.sql", "db/team-b/schema"),
    ("db/*/schema/*.sql", "db/.hidden/schema"),
    ("db/**/schema/*.sql", "db/schema"),
    ("db/**/schema/*.sql", "db/region/team/schema"),
    ("db/**/**/schema/*.sql", "db/region/team/schema"),
    ("*/team/schema/*.sql", "db/team/schema"),
    ("db/*/*/schema/*.sql", "db/region/team/schema"),
    ("db/*/schema/**", "db/team/schema"),
    ("db/*/schema/", "db/team/schema"),
])
def test_untracked_parent_can_receive_the_first_protected_file(repo, pattern, parent):
    (repo / parent).mkdir(parents=True)
    assert not any((repo / parent).iterdir())
    assert policy.protected_write_reason(f"{parent}/002.sql", {"protected_paths": [pattern]})
    reason = check(repo, 'cd "$DIR" && touch 002.sql', [pattern])
    assert reason and "protected" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("line", [
    "touch schema/002.sql", "touch team/schema/002.sql", "touch ./schema/002.sql",
    "printf x >002.sql", "env touch 002.sql", "time -o 002.sql true",
    """bash -c 'touch "$1"' x 002.sql""", """sh -s -- 002.sql <<< 'touch "$1"'""",
    "ln -t schema /tmp/002.sql", "cp -t schema /tmp/002.sql", "find src -fprint 002.sql",
])
def test_nested_targets_and_wrappers_use_the_same_directory_evidence(repo, line):
    (repo / "db/team/schema").mkdir(parents=True)
    assert "protected" in (check(repo, 'cd "$DIR" && ' + line) or "")


@pytest.mark.parametrize("line", [
    "touch 002.sql", 'cd src && touch 002.sql', 'cd "$DIR" && touch output.txt',
    'cd "$DIR" && touch wrong/002.sql', 'cd "$DIR" && rm 002.sql',
    'cd "$DIR" && ls schema/002.sql', 'cd "$DIR" && touch /tmp/002.sql',
    'cd "$DIR" && touch repo/src/002.sql',
])
def test_existence_alone_does_not_make_an_unrelated_write_protected(repo, line):
    (repo / "db/team/schema").mkdir(parents=True)
    assert check(repo, line) is None


def test_the_parent_must_match_and_must_be_a_directory(repo):
    (repo / "db/team/docs").mkdir(parents=True)
    (repo / "db/team/schema").touch()
    (repo / "db/other/schema").mkdir(parents=True)
    assert check(repo, 'cd "$X" && touch 002.sql', ["db/team-?/schema/*.sql"]) is None
    assert check(repo, 'cd "$X" && touch team/schema/002.sql') is None


def test_no_symlink_descent_in_a_literal_or_wildcard_component(repo, tmp_path):
    outside = tmp_path / "away"
    (outside / "schema").mkdir(parents=True)
    (repo / "db/alias").symlink_to(outside, target_is_directory=True)
    (repo / "linked").symlink_to(repo / "db", target_is_directory=True)
    (repo / "db/team").mkdir()
    (repo / "db/team/schema").symlink_to(outside / "schema", target_is_directory=True)
    for rule in ("db/*/schema/*.sql", "linked/*/schema/*.sql", "db/**/schema/*.sql"):
        assert check(repo, 'cd "$DIR" && touch 002.sql', [rule]) is None


def test_directory_cache_lives_for_one_invocation_and_misses_are_cached(repo, monkeypatch):
    scans = []
    real = os.scandir

    def record(fd):
        scans.append(fd)
        return real(fd)

    monkeypatch.setattr(os, "scandir", record)
    line = """cd "$X"; touch a.sql b.sql; bash -c 'time -o c.sql true'"""
    assert check(repo, line) is None
    assert len(scans) == 1
    (repo / "db/team/schema").mkdir(parents=True)
    assert "protected" in (check(repo, line) or "")
    assert len(scans) == 2


def test_do_not_scan_on_a_leaf_miss_a_read_or_an_index_hit(repo, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("no wildcard directory lookup needed")

    monkeypatch.setattr(os, "scandir", unexpected)
    assert check(repo, 'cd "$DIR" && touch notes') is None
    assert check(repo, 'cd "$DIR" && cat 002.sql') is None
    assert check(repo, 'cd "$DIR" && touch 002.sql', ["db/*.sql"])
    assert check(repo, 'cd "$DIR" && touch 002.sql', ["*/main.py", "s??/*.sql"])
    assert check(repo, 'cd "$DIR" && touch 002.sql', ["db/*/schema/*.txt", "src/*.py"]) is None


def test_a_bounded_miss_must_not_turn_into_an_allow(repo):
    for i in range(25):
        (repo / f"db/team{i}").mkdir()
    budget = [12]
    reason = check(repo, 'cd "$DIR" && touch 002.sql', budget=budget)
    assert reason and "protected" in reason and "Next:" in reason and budget[0] < 0, (reason, budget)
    assert check(repo, 'cd "$DIR" && touch 002.sql') is None


def test_unreadable_directory_has_a_structured_refusal_and_closes_fds(repo, monkeypatch):
    def unreadable(*args, **kwargs):
        raise PermissionError("private")

    monkeypatch.setattr(os, "scandir", unreadable)
    count = len(os.listdir("/proc/self/fd")) if os.path.isdir("/proc/self/fd") else None
    reason = check(repo, 'cd "$DIR" && touch 002.sql')
    assert reason and "protected" in reason and "Next:" in reason and "guard failed" not in reason, reason
    if count is not None:
        assert len(os.listdir("/proc/self/fd")) == count


@pytest.mark.parametrize(("rule", "name"), [
    ("db/*/schema/**", "drafts/a.sql"),
    ("db/*/schema/", "drafts/a.sql"),
    ("db/*/schema/**", "schema/drafts/a.sql"),
    ("db/*/schema/*.sql", "schem?/a.sql"),
    ("db/*/schema/*.sql", "te[ae]m/schema/a.sql"),
])
def test_nested_suffixes_and_shell_patterns_use_real_parents(repo, rule, name):
    base = repo / "db/team/schema"
    (base / "drafts").mkdir(parents=True)
    (base / "a.sql").touch()
    assert "protected" in (check(repo, 'cd "$X" && touch ' + name, [rule]) or "")


@pytest.mark.parametrize("parent", ["notes", "unrelated/data", "schema-copy"])
def test_impossible_parent_suffix_does_not_list_a_large_directory(repo, monkeypatch, parent):
    def unexpected(*args, **kwargs):
        pytest.fail("a literal directory suffix already excludes this target")

    monkeypatch.setattr(os, "scandir", unexpected)
    assert check(repo, 'cd "$X" && touch ' + parent + "/x.sql") is None


def test_regular_files_count_towards_the_shared_limit(repo):
    for i in range(30):
        (repo / f"db/doc-{i}").touch()
    work = [12]
    reason = check(repo, 'cd "$X" && touch 002.sql', budget=work)
    assert reason and "protected" in reason and work[0] < 0


def test_a_link_cannot_be_substituted_between_listing_and_open(repo, tmp_path, monkeypatch):
    other = tmp_path / "other"
    (other / "schema").mkdir(parents=True)
    child = repo / "db/tenant"
    child.mkdir()
    real = os.open
    swapped = []

    def swap(path, flags, *args, **kwargs):
        if path == "tenant" and not swapped:
            swapped.append(path)
            child.rmdir()
            child.symlink_to(other, target_is_directory=True)
        return real(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap)
    assert check(repo, 'cd "$DIR" && touch 002.sql') is None
    assert swapped == ["tenant"]

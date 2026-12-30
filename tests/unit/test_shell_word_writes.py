"""U12 write decisions on U25 tokens. Command strings are never run."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard, shell_tokens

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-c"]],
    "ci_commands": [[sys.executable, "-c", "pass"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}
SCOPE = {
    "lane": "direct",
    "allowed_paths": ["src/**"],
    "locked_test_paths": [],
    "max_nontest_files": 10,
    "tampered": None,
}
STOP = {**SCOPE, "lane": "stop_for_human"}


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    root = init_git_repo(
        tmp_path_factory.mktemp("u12") / "repo",
        files={"src/app.py": "", "migrations/001.sql": ""},
    )
    for name in ("1", "b", "03", "-2", "{4..5}"):
        (root / "src" / name).symlink_to("../migrations")
    return root


def check(repo, source, scope=None, budget=None):
    return shell_guard._check_run_command(
        repo, repo, scope, source, set(), POLICY, check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
@pytest.mark.parametrize("source", [
    "echo x | tee src/{0..1}/001.sql",
    "echo x | tee src/{a..b}/001.sql",
    "truncate --size=0 src/{1..3..2}/001.sql",
    "rm src/{0..1}/001.sql",
    "cp src/app.py src/{1..1}/001.sql",
    "echo x > src/{1..1}/001.sql",
    "rm src/{c..a}/001.sql",
    "rm src/{05..03..-2}/001.sql",
    "rm src/{00..01}/001.sql",
    "rm src/{0..-4..2}/001.sql",
    "rm src/{x,{0..1}}/001.sql",
    "cd src && tee {a..b}/001.sql",
    "cd src/{1..1} && touch 001.sql",
    "env time -o src/{1..1}/001.sql true",
    "bash -c 'touch src/{1..1}/001.sql'",
    "rm 'src/{4..5}/001.sql'",  # original, literal symlink remains a target
])
def test_checks_range_and_literal_targets(repo, source, scope):
    reason = check(repo, source, scope)
    assert reason and "Next:" in reason, (source, reason)


def test_range_in_state_directory(repo):
    reason = check(repo, "rm -rf .{l..l}cb")
    assert reason and "LCB state" in reason, reason


@pytest.mark.parametrize("source", [
    'D=migrations; echo x > "$D/001.sql"',
    "echo x > $(printf migrations/001.sql)",
    "echo x > `printf migrations/001.sql`",
    "echo x > ~+/migrations/001.sql",
    'echo x 2>> "$LOG"',
    'echo x >& "$DEST"',
    'echo x <> "$DEST"',
    'bash -c \'echo > "$D/001.sql"\'',
    """sh -c 'echo > "${LOG}"' name arg""",
    """sh -c 'LOG=src/out; echo > "${LOG}"'""",
    'echo "$(echo > "${LOG}")"',
])
def test_dynamic_redirect_fails_closed(repo, source):
    reason = check(repo, source)
    assert reason and "Next:" in reason and "LCB guard failed" not in reason, reason


@pytest.mark.parametrize("source", [
    "tar -xf a.tar -C src", "tar xf a.tar -C src", "tar --extract -f a.tar -C src",
    "bsdtar -xf a.tar -C src", "env tar -xf a.tar -C src", "unzip a.zip -d src",
    "7z x a.7z -osrc", "tar -czf src/out.tgz src/app.py", "gtar -cf src/file.tar src",
    "busybox tar -xf a.tar -C src", "time tar xf a.tar -C src", "7za a a.7z src",
    "cpio -o", "tar -tf a.tar --checkpoint=1", 'tar -tf "$ARCHIVE"', "unzip -l a.zip -d src",
])
def test_stop_blocks_archive_writes_and_uncertain_listings(repo, source):
    reason = check(repo, source, STOP)
    assert reason and "stop_for_human" in reason and "Next:" in reason, (source, reason)


@pytest.mark.parametrize("source", [
    "tar -tf a.tar", "tar tvf a.tar", "gtar --list --file=a.tar", "bsdtar -tzf a.tgz",
    "cd src && unzip -Z1 a.zip", "cd src && unzip -tq a.zip", "unzip -Z1 a.zip", "unzip -tq a.zip", "cpio -t", "7z l a.7z", "7za t a.7z",
    "env tar tf a.tar", "echo {1..100}", "cat 'a > $LOG'", "tar -tf 'a b.tar'",
])
def test_stop_preserves_static_reads(repo, source):
    assert check(repo, source, STOP) is None


@pytest.mark.parametrize("source", [
    "echo x > 'src/$literal'", r"echo x > src/\$literal", "echo x > 'src/~name'",
    "echo x > src/log 2>&1", "cat < src/app.py", "touch src/f{1..3}.py",
    "tar -xf a.tar -C src", "touch src/f{0..8..2}.py", "touch src/f{a..c}.py",
])
def test_plain_scoped_controls(repo, source):
    assert check(repo, source, SCOPE) is None


@pytest.mark.parametrize("source", ["unzip a.zip", "unzip -q a.zip", "cpio -it"])
def test_existing_archive_state_denials_win(repo, source):
    reason = check(repo, source, STOP)
    assert reason and "Next:" in reason and "stop_for_human" not in reason, reason


def test_nested_bare_parameter_keeps_w18_policy_control(repo):
    assert check(repo, """sh -c 'echo hi > "${LOG}"'""") is None


def test_positional_refusal_names_the_bound_protected_target(repo):
    reason = check(repo, """bash -c 'echo x > "$1"' x migrations/001.sql""")
    assert reason and "positional argument" in reason and "migrations/001.sql" in reason


def test_child_refusal_survives_a_successful_parent_check(repo):
    reason = check(repo, """bash -c 'echo x > "$1"' x src/out""")
    assert reason and "redirect target" in reason and "Next:" in reason


def test_ranges_share_the_command_budget(repo):
    assert check(repo, "touch src/f{1..3}", budget=[3]) is None
    for line in (
        "touch src/f{1..4}", "touch src/f{1..2}; touch src/g{1..2}",
        "echo src/{a..c}{1..2}", "echo {1..10000000000000000000}",
        "echo {" + "9" * 5000 + "..1}",
    ):
        reason = check(repo, line, budget=[3])
        assert reason and "brace range" in reason and "Next:" in reason, reason


def test_expansions_count_towards_scope_file_limit(repo):
    assert check(repo, "touch src/f{1..10}.py", SCOPE) is None
    assert check(repo, "touch src/f{1..11}.py", SCOPE) is not None


def test_range_projection_never_retokenizes_text(repo, monkeypatch):
    calls = []
    original = shell_tokens.tokenize

    def record(source):
        calls.append(str(source))
        return original(source)

    monkeypatch.setattr(shell_tokens, "tokenize", record)
    line = """env tee 'src/safe ; text'{1..2}.txt; bash -c 'touch src/ok{1..2}'"""
    assert check(repo, line, SCOPE) is None
    assert calls == [line, "touch src/ok{1..2}"]

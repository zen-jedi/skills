"""Additional U25 invariants. Shell input is only inspected, never executed."""

from __future__ import annotations

import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard, shell_tokens

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-c"]],
    "ci_commands": [[sys.executable, "-c"]],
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


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    return init_git_repo(
        tmp_path_factory.mktemp("shell") / "repo",
        files={
            "src/a.py": "a = 1\n",
            "docs/guide": "",
            "migrations/001.sql": "",
        },
    )


def decision(repo, line, scope=None, budget=None):
    return shell_guard._check_run_command(
        repo,
        repo,
        scope,
        line,
        set(),
        POLICY,
        check_write=guard._check_proposed_write,
        _work_budget=budget,
    )


def test_provenance_survives_cooking_and_projection():
    line = r"""printf '' "" a' b' src/\* src/* "$name" '$name' 2>log"""
    parsed = shell_tokens.program(line)
    (command,) = parsed.commands
    assert command.argv == ("printf", "", "", "a b", "src/*", "src/*", "$name", "$name")
    assert command.argv[1].token.quoted and command.argv[2].token.quoted
    assert command.argv[4].token.parts[-1].quoted and not command.argv[5].token.quoted
    assert command.argv[6].dynamic and not command.argv[7].dynamic
    assert command.outputs == ("log",)
    assert next(t.value for t in parsed.tokens if t.kind == "REDIR") == "2>"
    with pytest.raises(FrozenInstanceError):
        parsed.tokens[0].value = "changed"


def test_same_script_at_two_offsets_has_two_streams_and_two_cwds(repo, monkeypatch):
    line = """bash -c 'touch 001.sql'; cd migrations; bash -c 'touch 001.sql'"""
    seen = []
    original = shell_tokens.tokenize

    def trace(source):
        seen.append(source)
        return original(source)

    monkeypatch.setattr(shell_tokens, "tokenize", trace)
    assert decision(repo, line)
    assert seen == [line, "touch 001.sql", "touch 001.sql"]


def test_multiple_wrapper_readers_share_one_child_stream(repo, monkeypatch):
    line = """env -C src bash -c 'cat "$1"' x 'a b'"""
    seen = []
    original = shell_tokens.tokenize

    def trace(source):
        seen.append(source)
        return original(source)

    monkeypatch.setattr(shell_tokens, "tokenize", trace)
    assert decision(repo, line) is None
    assert seen == [line, 'cat "$1"']


@pytest.mark.parametrize(
    "line",
    [
        "cat <<EOF\n$(touch migrations/001.sql)\nEOF",
        "sh <<'EOF'\ntouch migrations/001.sql\nEOF",
        "env sh <<'EOF'\ntouch migrations/001.sql\nEOF",
        "f(){ touch 002.sql; }; cd migrations; f",
        "function go { cd migrations; }; go; touch 002.sql",
        "echo $(cat <<EOF)",
        "cat <<'EOF' | sh\nls\nEOF",
        "printf hello > '&/../.lcb/scope.json'",
        "sh <<< 'touch migrations/001.sql'",
        'echo "$(touch migrations/001.sql)"',
        "echo `touch migrations/001.sql`",
        "cd migrations; echo $(touch 001.sql)",
        "cd src && ls & touch migrations/001.sql",
        "if true; then cd migrations; else ls; fi; touch 002.sql",
        "builtin cd migrations; bash -c 'touch 002.sql'",
        "{ cd migrations; }; touch 002.sql",
        "case x in a) ls ;; *) touch migrations/001.sql ;; esac",
        "echo ok |",
        "echo ok &&",
        "ls " + "$(" * 70 + "true" + ")" * 70,
    ],
)
def test_denies_nested_effects_or_unbounded_input(repo, line):
    reason = decision(repo, line)
    assert reason and "Next:" in reason


@pytest.mark.parametrize(
    "line",
    [
        "cat <<'EOF'\n$(touch migrations/001.sql)\nEOF",
        "cat <<EOF\n$(ls src)\nEOF",
        "git commit -m \"$(cat <<'EOF'\nfix: it's done\nEOF\n)\"",
        "bash -c cat <<'EOF'\ntouch migrations/001.sql\nEOF",
        "function show { ls; }; cd src; show",
        "cat <<< 'done ; for'",
        "echo 'done' for case in",
        "for ((i=0;i<3;i++)); do echo $i; done",
        "case x in a|b) ls ;; *) cat src/a.py ;; esac",
        "cd docs & true; cd src; bash -c 'touch \"$1\"' x new.py",
        "git commit -m 'fix; tests' & wait",
        "(cd migrations && ls); touch src/a.py",
    ],
)
def test_reads_and_known_locations_keep_their_decisions(repo, line):
    assert decision(repo, line, SCOPE) is None


def test_substitutions_spend_the_parent_budget_before_descent(repo):
    reason = decision(repo, 'echo "$(ls)" "$(ls)"', budget=[1])
    assert reason and "cannot check that many" in reason and "Next:" in reason


def test_heredoc_text_remains_data_even_when_an_old_scope_refusal_is_pinned(repo):
    line = "cat > src/new.txt <<'EOF'\nit's a body with > inside\nEOF"
    assert len(shell_tokens.program(line).commands) == 1
    assert decision(repo, line) is None
    assert decision(repo, line, SCOPE)

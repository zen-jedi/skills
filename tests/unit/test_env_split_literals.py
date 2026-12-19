"""W14. env -S splits its own value once and appends the remaining arguments verbatim."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard, shell_tokens


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("env-tail") / "repo", files={"src/in": "", "db/in": ""})


def check(repo, line, scoped):
    scope = {
        "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
        "tampered": None, "max_nontest_files": 10,
    } if scoped else None
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), {"protected_paths": ["db/**"]},
        check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("line", [
    r"""env -Secho 'cost $5'""", r"""env -S 'printf %s' 'a\b'""", r"""env --split-string=echo "\$NAME" """,
    r"""env -S cat 'src/a\b'""", r"""env -S cat 'src/$name'""", """env -Secho "it's" """,
    r"""env -S 'printf %s' 'a $b\c'""", r"""env -S 'printf %s' \$NAME""",
])
def test_literal_tail_does_not_invalidate_the_split_value(repo, line):
    for scoped in (False, True):
        assert check(repo, line, scoped) is None


@pytest.mark.parametrize("line", [
    r"""env -S 'echo $VAR' text""", r"""env -S 'echo a\b' text""", r"""env -Secho "$NAME" """,
    r"""env -iSecho 'cost $5'""", r"""env -iS echo 'cost $5'""",
    r"""env -S touch 'db/$name'""", r"""env -S touch 'db/a\b'""", r"""env -S 'touch' 'src/$x' db/out""",
    r"""env -S 'printf %s' '$foo' > db/out""", r"""env -C db -Stouch 'a\b'""",
])
def test_dynamic_tails_split_syntax_and_protected_targets_are_still_checked(repo, line):
    for scoped in (False, True):
        assert "Next:" in (check(repo, line, scoped) or "")


def test_only_exact_projected_words_can_supply_literal_tail_data():
    word = shell_tokens.program(r"""echo 'a $b\c'""").commands[0].argv[1]
    result = shell_guard._env_split_argv(["printf %s", word])
    assert result == ["printf", "%s", word] and result[-1] is word
    assert isinstance(shell_guard._env_split_argv(["printf %s", str(word)]), str)

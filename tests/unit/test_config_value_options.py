"""Scoped git config checks for detached, abbreviated long options (FOLLOWUPS 53)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import init_git_repo
from lib import guard
from lib.shell_guard import _check_run_command

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-m", "pytest"]],
    "ci_commands": [[sys.executable, "-m", "pytest"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}

SCOPE: dict[str, Any] = {
    "lane": "plan",
    "locked_test_paths": [],
    "allowed_paths": ["src/**", "tests/**"],
    "tampered": None,
    "max_nontest_files": 10,
}


def _run(root: Path, cmd: str, scope: dict[str, Any] | None, policy: dict[str, Any] | None = None) -> str | None:
    return _check_run_command(root, root, scope, cmd, set(), policy, check_write=guard._check_proposed_write)


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    return init_git_repo(
        tmp_path_factory.mktemp("config") / "repo",
        files={
            "README.md": "# r\n",
            "src/app.py": "x = 1\n",
            "tests/test_a.py": "def test_a():\n    pass\n",
            "migrations/001.sql": "create table t (id int);\n",
        },
    )


@pytest.mark.parametrize(
    "cmd",
    [
        "git config --fil .git/config include.path local",
        "git config set --fil .git/config include.path local",
        "git config --unset --fil .git/config include.path",
        "git config --ty bool include.path /tmp/x",
        "git config --typ bool include.path /tmp/x",
        "git config --t bool include.path /tmp/x",
        "git config set --ty bool include.path /tmp/x",
        "git config set --v old include.path local",
        "git config set --val old include.path local",
        "git config --fil cfg --ty path include.path local",
        "git config set --comm -- --fil cfg include.path local",
        "git config --def x include.path /tmp/x",
        "git config --de x include.path /tmp/x",
        "git config --d x include.path /tmp/x",
        "git config set --comm c include.path /tmp/x",
        "git config set --co c include.path /tmp/x",
        "git config set --c c include.path /tmp/x",
        "git config --blo HEAD:.gitmodules include.path /tmp/x",
        "git config --bl HEAD:.gitmodules include.path /tmp/x",
        "git config --fil .git/config includeif.gitdir:foo/.path local",
    ],
)
def test_abbreviated_value_options_cannot_displace_include_key(repo: Path, cmd: str) -> None:
    reason = _run(repo, cmd, SCOPE)
    assert reason is not None and "Next:" in reason, (cmd, reason)


@pytest.mark.parametrize(
    "cmd",
    [
        "git config --fil=.git/config include.path local",
        "git config set --ty=bool include.path /tmp/x",
        "git config set --def=x include.path /tmp/x",
        "git config set --comm=c include.path /tmp/x",
        "git config --blo=HEAD:.gitmodules include.path /tmp/x",
        "git config -f.git/config include.path local",
    ],
)
def test_attached_forms_cannot_displace_include_key(repo: Path, cmd: str) -> None:
    # Attached spellings carry the value in the same token, so main's own grammar already keeps
    # the key in the first operand; they stay denied with and without the normalization.
    reason = _run(repo, cmd, SCOPE)
    assert reason is not None and "Next:" in reason, (cmd, reason)


def test_abbreviated_file_option_cannot_hide_the_edit_flag(repo: Path) -> None:
    # `--fil .git/config` displaces `.git/config` into the operand slot, so main never sees the
    # verbless `-e` edit form (the exact `--file` spelling is denied as edit).
    assert _run(repo, "git config --file .git/config -e", SCOPE) is not None
    assert _run(repo, "git config --fil .git/config -e", SCOPE) is not None


@pytest.mark.parametrize(
    "cmd",
    [
        "git config --fil .git/config core.hooksPath /tmp/h",
        "git config --file .git/config core.hooksPath /tmp/h",
        "git config --ty bool core.hooksPath /tmp/h",
        "git config set --ty bool core.hooksPath /tmp/h",
        "git config --def x core.hooksPath /tmp/h",
        "git config set --comm c core.hooksPath /tmp/h",
        "git config --fil .git/config rename-section core.hooksPath x",
    ],
)
def test_abbreviated_value_options_cannot_displace_hooks_path_key(repo: Path, cmd: str) -> None:
    reason = _run(repo, cmd, SCOPE)
    assert reason is not None and "Next:" in reason, (cmd, reason)


@pytest.mark.parametrize(
    "cmd",
    [
        "git config get --file .git/config user.name",
        "git config get --fil .git/config user.name",
        "git config get --fil .git/config include.path",
        "git config --fil cfg --get core.hooksPath",
        "git config get --ur https://example.test include.path",
        "git config --file .git/config --get user.name",
        "git config --fil .git/config --get user.name",
        "git config get --type bool user.name",
        "git config get --ty bool user.name",
        "git config get --default x user.missing",
        "git config get --def x user.missing",
        "git config --file .git/config --list",
        "git config --fil .git/config --list",
        "git config list --file .git/config",
        "git config list --fil .git/config",
        "git config --list --ty bool",
        "git config --get include.path",
        "git config get include.path",
        "git config --get core.hooksPath",
    ],
)
def test_reads_with_abbreviated_value_options_stay_allowed(repo: Path, cmd: str) -> None:
    assert _run(repo, cmd, SCOPE) is None, cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "git config --file .git/config user.name x",
        "git config --fil .git/config user.name x",
        "git config --ty bool user.name true",
        "git config set --ty bool user.name true",
        "git config --def x user.missing y",
        "git config set --comm c user.name x",
        "git config --blo HEAD:.gitmodules user.name x",
        "git config -f .git/config user.name x",
        "git config -f.git/config user.name x",
        "git config user.email a@b.c",
        "git config set --fil=cfg user.name include.path",
        "git config set --ty path user.name core.hooksPath",
        "git config --fil cfg -- user.name include.path",
        "git config set user.email a@b.c",
    ],
)
def test_benign_writes_with_abbreviated_value_options_stay_allowed(repo: Path, cmd: str) -> None:
    assert _run(repo, cmd, SCOPE) is None, cmd


def test_dash_dash_still_ends_option_parsing(repo: Path) -> None:
    # After `--`, `--fil` is a key-like operand (a weird but benign key), not an option: nothing
    # is consumed and nothing is displaced, exactly as with the exact spellings.
    assert _run(repo, "git config -- --fil x", SCOPE) is None
    assert _run(repo, "git config -- --file x", SCOPE) is None


def test_abbreviations_git_rejects_stay_out_of_scope(repo: Path) -> None:
    # git itself rejects `--f`/`--fi` (ambiguous with --fixed-value) and `--b` (ambiguous with
    # --bool/--bool-or-int), so the guard does not resolve them either: main's classification of
    # the raw words stands (the command cannot run), and only unambiguous prefixes are expanded.
    assert _run(repo, "git config --f .git/config include.path local", SCOPE) is None
    assert _run(repo, "git config --fi .git/config include.path local", SCOPE) is None
    assert _run(repo, "git config --b HEAD:.gitmodules include.path local", SCOPE) is None


def test_exact_value_option_spellings_keep_current_decisions(repo: Path) -> None:
    # The exact spellings were already handled by the shared grammar; both decisions stand.
    assert _run(repo, "git config --file .git/config include.path local", SCOPE) is not None
    assert _run(repo, "git config --file .git/config user.name x", SCOPE) is None
    assert _run(repo, "git config -f .git/config include.path local", SCOPE) is not None
    assert _run(repo, "git config -f .git/config user.name x", SCOPE) is None


def test_policy_only_mode_stays_allowed(repo: Path) -> None:
    # The state lane is scope-only; policy-only mode keeps its own checks.
    assert _run(repo, "git config --fil .git/config include.path local", None, POLICY) is None
    assert _run(repo, "git config --ty bool include.path /tmp/x", None, POLICY) is None

@pytest.mark.parametrize("key", ["include.path", "core.hooksPath", "core.worktree"])
def test_prior_denials_for_key_like_file_names_are_preserved(repo: Path, key: str) -> None:
    assert _run(repo, f"git config --fil {key} user.name value", SCOPE) is not None

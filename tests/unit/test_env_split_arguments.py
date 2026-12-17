"""FOLLOWUPS line 52: `env -S` operand word boundaries.

`_read_wrapper_options` returns the `-S` value followed by every argv word after it, and
`_wrapper_chdir_denial` joins them with `" ".join` before `shlex.split`, so a trailing operand
that itself contains spaces is re-split into two words: `env -S touch "src/keep me"` (the policy
lists `src/keep me` as protected) is checked as `touch src/keep me` and allowed in policy-only
mode, while plain `touch "src/keep me"` is denied. GNU env splits only the option value and
appends the remaining argv verbatim.

These tests pin a bounded, deny-only second check that splits only the `-S` value and appends the
remaining argv words with their boundaries preserved, using the existing shlex/guard machinery: no
new parser, no change to main's own reading (the joined check and every main denial stay), and no
duplicate fan-out for a nested `env -S` inside the split value.
"""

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
    "protected_paths": ["src/keep me", "migrations/**"],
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


def _run(root: Path, cmd: str, scope: dict[str, Any] | None, policy: dict[str, Any] | None = POLICY) -> str | None:
    return _check_run_command(root, root, scope, cmd, set(), policy, check_write=guard._check_proposed_write)


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    return init_git_repo(
        tmp_path_factory.mktemp("env") / "repo",
        files={
            "README.md": "# r\n",
            "src/app.py": "x = 1\n",
            "src/keep me": "protected\n",
            "tests/test_a.py": "def test_a():\n    pass\n",
            "migrations/001.sql": "create table t (id int);\n",
        },
    )


# --- the reproduced bypass: allowed on main, denied after the fix ------------------------------------------


def test_env_split_operand_with_space_is_denied_in_policy_only_mode(repo: Path) -> None:
    reason = _run(repo, 'env -S touch "src/keep me"', None)
    assert reason is not None and "Next:" in reason, reason


def test_env_attached_split_operand_with_space_is_denied(repo: Path) -> None:
    reason = _run(repo, 'env -Stouch "src/keep me"', None)
    assert reason is not None and "Next:" in reason, reason


def test_env_split_operand_with_space_is_denied_under_scope(repo: Path) -> None:
    reason = _run(repo, 'env -S touch "src/keep me"', SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_env_cluster_split_operand_with_space_is_denied(repo: Path) -> None:
    reason = _run(repo, 'env -iS touch "src/keep me"', None)
    assert reason is not None and "Next:" in reason, reason


# --- main's answers stay: the plain command and the joined reading ----------------------------------------


def test_plain_operand_with_space_is_denied(repo: Path) -> None:
    reason = _run(repo, 'touch "src/keep me"', None)
    assert reason is not None and "Next:" in reason, reason


def test_env_split_joined_dangerous_command_stays_denied(repo: Path) -> None:
    # The existing joined reading already denies this; it must not be relaxed.
    reason = _run(repo, "env -S 'rm migrations/001.sql'", None)
    assert reason is not None and "Next:" in reason, reason


def test_env_split_joined_state_removal_stays_denied(repo: Path) -> None:
    assert _run(repo, "env -S 'rm -rf .l?b .g?t/l?b'", SCOPE) is not None


# --- benign and read controls: no false positives ---------------------------------------------------------


def test_env_split_benign_command_stays_allowed(repo: Path) -> None:
    assert _run(repo, "env -S 'echo hi' there", None) is None
    assert _run(repo, "env -S echo hi", None) is None


def test_env_split_operand_in_allowed_paths_stays_allowed(repo: Path) -> None:
    assert _run(repo, 'env -S touch "src/plain.py"', SCOPE) is None
    assert _run(repo, 'env -Stouch "src/plain.py"', SCOPE) is None


def test_env_split_read_command_stays_allowed(repo: Path) -> None:
    assert _run(repo, 'env -S cat "src/keep me"', None) is None


def test_no_scope_no_policy_stays_allowed(repo: Path) -> None:
    assert _run(repo, 'env -S touch "src/keep me"', None, None) is None


# --- bounded: no duplicate recursive fan-out for a nested split command ------------------------------------


def test_nested_env_split_is_handled_by_the_recursion(repo: Path) -> None:
    # A nested `env -S` inside the split value is handled by the existing inner recursion only;
    # the boundary-preserving check must not fan out into it again (the work budget stays bounded).
    reason = _run(repo, "env -S 'env -S rm migrations/001.sql'", None)
    assert reason is not None and "Next:" in reason, reason


def test_nested_env_split_benign_stays_allowed(repo: Path) -> None:
    assert _run(repo, "env -S 'env -S echo hi' there", None) is None


def test_boundary_check_uses_split_value_only(repo: Path) -> None:
    # The trailing operand is appended verbatim: `env -S 'touch' 'src/keep me'` runs
    # `touch 'src/keep me'`, not `touch src/keep me`.
    reason = _run(repo, "env -S touch 'src/keep me'", None)
    assert reason is not None and "Next:" in reason, reason


@pytest.mark.parametrize("cmd", [
    'env --split-string=touch "src/keep me"',
    'env -C src -Stouch "keep me"',
    'env -S "-C src touch" "keep me"',
    'env -iS\'touch "src/keep me"\'',
    'env -S "VAR=value touch" "src/keep me"',
])
def test_exact_operand_at_the_effective_cwd(repo: Path, cmd: str) -> None:
    reason = _run(repo, cmd, None)
    assert reason and "src/keep me" in reason, reason


@pytest.mark.parametrize("cmd", [
    'env -C src -Stouch "other file"',
    'env -S "cat" "src/keep me"',
    'env -S echo "src/keep me"',
    'env -S "touch" "src/other file"',
])
def test_other_spaced_arguments_stay_allowed(repo: Path, cmd: str) -> None:
    assert _run(repo, cmd, None) is None

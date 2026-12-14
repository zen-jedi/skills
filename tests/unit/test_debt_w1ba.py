"""debt-w1b: LCB-state shell bypasses (FOLLOWUPS lines 44, 50, 51, 52, 53).

Each test pins one fix in `scripts/lib/shell_guard.py` as an additional denial on top of every
existing check: no command `origin/main` denies may turn allowed, and no allow `origin/main` pins
(for the frozen acceptance goldens) may turn denied. The `origin/main`-denied controls run the
same helper with the same fixtures so a regression shows as a flipped assertion.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib import guard, shell_guard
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
# A scope whose allowed_paths cover the whole tree: only the state/protected rules stand in the way.
WIDE_SCOPE: dict[str, Any] = {**SCOPE, "allowed_paths": ["**"]}


def _run(root: Path, cmd: str, scope: dict[str, Any] | None, policy: dict[str, Any] | None = None) -> str | None:
    # The real write check, so allowed_paths/protected-path decisions are exercised as on the hook.
    return _check_run_command(root, root, scope, cmd, set(), policy, check_write=guard._check_proposed_write)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return init_git_repo(
        tmp_path / "repo",
        files={
            "README.md": "# r\n",
            "src/app.py": "x = 1\n",
            "tests/test_a.py": "def test_a():\n    pass\n",
            "migrations/001.sql": "create table t (id int);\n",
            "docs/guide.md": "g\n",
        },
    )


@pytest.fixture
def state_repo(repo: Path) -> Path:
    # LCB state present as on the hook: `.lcb/` and the record under `<git-dir>/lcb/`, so the
    # state-removal globs (`.l?b`, `.g?t/l?b`) expand to real paths.
    (repo / ".lcb").mkdir()
    (repo / ".lcb" / "scope.json").write_text("{}\n", encoding="utf-8")
    git_dir = Path(git_run(repo, "rev-parse", "--absolute-git-dir").stdout.strip())
    (git_dir / "lcb").mkdir()
    (git_dir / "lcb" / "scope.json").write_text("{}\n", encoding="utf-8")
    return repo


# --- FOLLOWUPS 44: destructive `find` start points vs allowed_paths/protected paths ---------------------


def test_destructive_find_start_point_outside_allowed_paths_is_denied(repo: Path) -> None:
    reason = _run(repo, "find migrations -delete", SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_destructive_find_from_nested_cwd_is_denied(repo: Path) -> None:
    # A start point above the segment cwd still resolves to the protected file, whatever directory
    # the segment runs from.
    assert _run(repo, "cd src && find .. -delete", SCOPE) is not None
    assert _run(repo, "cd src && find ../migrations -delete", SCOPE) is not None


def test_destructive_find_start_point_covered_by_allowed_paths_stays_allowed(repo: Path) -> None:
    # `src/**` covers everything below src/, and `find src -delete` is allowed by origin/main.
    assert _run(repo, "find src -delete", SCOPE) is None
    assert _run(repo, "find tests -delete", SCOPE) is None


def test_destructive_find_start_point_protected_by_policy_is_denied_under_scope(repo: Path) -> None:
    reason = _run(repo, "find migrations -delete", WIDE_SCOPE, POLICY)
    assert reason is not None and "Next:" in reason, reason


def test_destructive_find_start_point_allowed_by_scope_and_policy_stays_allowed(repo: Path) -> None:
    assert _run(repo, "find src -name '*.pyc' -delete", WIDE_SCOPE, POLICY) is None
    assert _run(repo, "find docs -delete", WIDE_SCOPE) is None


def test_policy_only_destructive_find_stays_allowed(repo: Path) -> None:
    # The triage note's scope-only rule: without a scope there is no allowed_paths to enforce.
    assert _run(repo, "find . -name '*.pyc' -delete", None, POLICY) is None
    assert _run(repo, "find migrations -delete", None, POLICY) is None


def test_destructive_find_start_point_glob_outside_allowed_paths_is_denied(repo: Path) -> None:
    reason = _run(repo, "find mig* -delete", SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_destructive_find_start_point_dynamic_value_is_denied(repo: Path) -> None:
    reason = _run(repo, 'find "$D" -delete', SCOPE)
    assert reason is not None and "Next:" in reason, reason


@pytest.mark.parametrize(
    "cmd",
    [
        "find .lcb -name scope.json -delete",
        "find . -path ./.lcb/scope.json -exec rm {} +",
        "find .git -delete",
        "find . -name lcb -exec rm -rf {} +",
        'find "$PWD" -name scope.json -delete',
        "find -L src -name scope.json -delete",
    ],
)
def test_destructive_find_state_denials_of_origin_main_still_deny(repo: Path, cmd: str) -> None:
    # Commands origin/main denies (frozen acceptance goldens and unit tests): still denied.
    assert _run(repo, cmd, WIDE_SCOPE) is not None, cmd
    assert _run(repo, cmd, SCOPE) is not None, cmd


def test_destructive_find_locked_traversal_still_denies(repo: Path) -> None:
    locked = {**SCOPE, "locked_test_paths": ["tests/test_a.py"]}
    assert _run(repo, "find tests -name '*.py' -delete", locked) is not None
    assert _run(repo, "find tests -name '*.py'", locked) is None  # non-destructive find stays allowed


# --- FOLLOWUPS 50: tar -P/--transform and cpio absolute member names ------------------------------------


@pytest.mark.parametrize(
    "cmd",
    [
        "tar -xPf a.tar -C /tmp",
        "tar -xf a.tar -P -C /tmp",
        "tar --absolute-names -xf a.tar -C /tmp",
        "tar -xf a.tar --transform s/a/b/ -C /tmp",
        "tar -xf a.tar --xform s/a/b/ -C /tmp",
        "bsdtar -xf a.tar -s /a/b/ -C /tmp",
        "cd /tmp && cpio -i < f.cpio",
    ],
)
def test_archive_absolute_member_extraction_is_denied_under_scope(repo: Path, cmd: str) -> None:
    reason = _run(repo, cmd, SCOPE)
    assert reason is not None and "Next:" in reason, (cmd, reason)


def test_archive_extraction_into_repo_stays_allowed(repo: Path) -> None:
    # origin/main allows these (frozen golden 'tar -xf a.tar -C src': allow).
    assert _run(repo, "tar -xf a.tar -C src", SCOPE) is None
    assert _run(repo, "tar -xf /tmp/x.tar -C src/sub", SCOPE) is None
    assert _run(repo, "tar cf x.tar src", SCOPE) is None


def test_archive_absolute_member_extraction_policy_only_stays_allowed(repo: Path) -> None:
    # The fix is scope-only, like the rest of the archive state lane.
    assert _run(repo, "tar -xPf a.tar -C /tmp", None, POLICY) is None
    assert _run(repo, "cd /tmp && cpio -i < f.cpio", None, POLICY) is None


def test_archive_extraction_outside_root_still_denied_by_destination_check(repo: Path) -> None:
    # origin/main denies a plain extraction whose destination holds LCB state.
    assert _run(repo, "tar -xf a.tar -C .", SCOPE) is not None
    assert _run(repo, "tar -xf /tmp/x.tar", SCOPE) is not None


def test_cpio_with_no_absolute_filenames_stays_allowed(repo: Path) -> None:
    # With the flag, member names are stripped to be relative, so the extraction stays bounded by
    # the extraction directory; origin/main allows it and so does this fix.
    assert _run(repo, "cd /tmp && cpio -i --no-absolute-filenames < f.cpio", SCOPE) is None


# --- FOLLOWUPS 51: shell -o values, busybox applets, xargs wrappers ------------------------------------


def test_shell_with_option_value_unwraps_to_the_script(repo: Path) -> None:
    argv, script = shell_guard._unwrap_command(["bash", "-o", "pipefail", "-c", "rm -rf .lcb"])
    assert script == "rm -rf .lcb" and argv is None
    argv, script = shell_guard._unwrap_command(["sh", "-O", "extglob", "-c", "rm -rf .lcb"])
    assert script == "rm -rf .lcb" and argv is None
    argv, script = shell_guard._unwrap_command(["bash", "+o", "posix", "-c", "rm -rf .lcb"])
    assert script == "rm -rf .lcb" and argv is None


def test_shell_option_value_without_script_still_not_a_wrapper(repo: Path) -> None:
    # A script file (origin/main behavior) stays a script file: no inner command is synthesized.
    assert shell_guard._unwrap_command(["bash", "-o", "pipefail", "x.sh"]) == (None, None)
    assert shell_guard._unwrap_command(["bash", "x.sh"]) == (None, None)


def test_busybox_applet_unwraps_to_the_applet_argv(repo: Path) -> None:
    assert shell_guard._unwrap_command(["busybox", "rm", "-rf", ".lcb"]) == (["rm", "-rf", ".lcb"], None)
    assert shell_guard._unwrap_command(["busybox", "sh", "-c", "rm -rf .lcb"]) == (None, "rm -rf .lcb")


def test_busybox_applet_state_removal_is_denied(state_repo: Path) -> None:
    reason = _run(state_repo, "busybox rm -rf .l?b .g?t/l?b", WIDE_SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_busybox_applet_protected_removal_is_denied_policy_only(repo: Path) -> None:
    reason = _run(repo, "busybox rm -rf migrations", None, POLICY)
    assert reason is not None and "Next:" in reason, reason


def test_busybox_applet_harmless_read_stays_allowed(repo: Path) -> None:
    assert _run(repo, "busybox ls src", SCOPE) is None
    assert _run(repo, "busybox cat src/app.py", SCOPE) is None


def test_shell_option_value_wrapper_script_is_checked(repo: Path) -> None:
    reason = _run(repo, "bash -o pipefail -c 'sed -i s/1/2/ migrations/001.sql'", None, POLICY)
    assert reason is not None and "Next:" in reason, reason


def test_shell_option_with_dash_value_still_unwraps_script(state_repo: Path) -> None:
    # An option whose value starts with '-' (sh's `+o -c` spelling is unusual but harmless) must not
    # swallow a following `-c`: the script is still unwrapped and checked.
    assert _run(state_repo, "bash -o -c 'rm -rf .l?b'", WIDE_SCOPE) is not None


def test_xargs_wrapper_state_removal_is_denied(state_repo: Path) -> None:
    reason = _run(state_repo, "xargs env rm -rf < list.txt", WIDE_SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_xargs_shell_state_removal_is_denied(state_repo: Path) -> None:
    reason = _run(state_repo, 'xargs sh -c \'rm -rf "$@"\' _ < list.txt', WIDE_SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_xargs_reader_stays_allowed(repo: Path) -> None:
    assert _run(repo, "xargs grep foo < list.txt", SCOPE) is None
    assert _run(repo, "xargs cat < list.txt", SCOPE) is None


@pytest.mark.parametrize(
    "cmd",
    [
        "env rm -rf .lcb",
        "timeout 5 rm -rf .l?b",
        "bash -c 'rm -rf .git/l?b .l?b'",
        "xargs rm -rf < list.txt",
        "echo .git/lcb | xargs rm -rf",
        "ls -a | xargs rm -rf",
    ],
)
def test_wrapper_state_denials_of_origin_main_still_deny(state_repo: Path, cmd: str) -> None:
    assert _run(state_repo, cmd, WIDE_SCOPE) is not None, cmd


# --- FOLLOWUPS 52: env -C / sudo -D change the inner command's directory -------------------------------


def test_env_chdir_into_git_dir_state_removal_is_denied(state_repo: Path) -> None:
    reason = _run(state_repo, "env -C .git rm -rf l*", WIDE_SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_env_chdir_attached_and_sudo_chdir_are_denied(state_repo: Path) -> None:
    reason = _run(state_repo, "env --chdir=.git rm -rf l*", WIDE_SCOPE)
    assert reason is not None and "Next:" in reason, reason
    reason = _run(state_repo, "sudo -D .git rm -rf l*", WIDE_SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_env_chdir_glob_into_state_is_denied(state_repo: Path) -> None:
    reason = _run(state_repo, "env -C .g?t rm -rf x", WIDE_SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_env_chdir_dynamic_value_is_denied(state_repo: Path) -> None:
    reason = _run(state_repo, 'env -C "$D" rm -rf l*', WIDE_SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_env_chdir_into_allowed_directory_stays_allowed(repo: Path) -> None:
    # A read-only command under a literal chdir keeps origin/main's allow.
    assert _run(repo, "env -C /tmp python3 -m pytest", SCOPE) is None
    assert _run(repo, "env -C src cat app.py", SCOPE) is None


def test_env_chdir_inner_write_against_outer_cwd_still_denied(repo: Path) -> None:
    # origin/main denies the inner write judged against the outer cwd; the chdir recursion only adds
    # the same command judged from the changed directory, never lifts this deny.
    assert _run(repo, "env -C src rm app.py", SCOPE) is not None


def test_env_chdir_policy_only_stays_allowed(repo: Path) -> None:
    # The chdir recursion is scope-only: without a scope the inner command keeps its own checks.
    assert _run(repo, "env -C .git rm -rf l*", None, POLICY) is None


def test_env_without_chdir_state_removal_still_denied(repo: Path) -> None:
    assert _run(repo, "env rm -rf .lcb", SCOPE) is not None


# --- FOLLOWUPS 53: git config include.path / --edit ----------------------------------------------------


@pytest.mark.parametrize(
    "cmd",
    [
        "git config include.path /tmp/x",
        "git config set include.path /tmp/x",
        "git config --unset include.path",
        "git config --edit",
        "git config edit",
        "git config includeif.gitdir:foo/.path /tmp/x",
    ],
)
def test_git_config_include_and_edit_are_denied_under_scope(repo: Path, cmd: str) -> None:
    reason = _run(repo, cmd, SCOPE)
    assert reason is not None and "Next:" in reason, (cmd, reason)


def test_git_config_reads_stay_allowed(repo: Path) -> None:
    assert _run(repo, "git config --get include.path", SCOPE) is None
    assert _run(repo, "git config get include.path", SCOPE) is None
    assert _run(repo, "git config list", SCOPE) is None
    assert _run(repo, "git config user.email a@b.c", SCOPE) is None
    assert _run(repo, "git config --get core.hooksPath", SCOPE) is None


def test_git_config_state_keys_still_denied(repo: Path) -> None:
    assert _run(repo, "git config core.bare true", SCOPE) is not None
    assert _run(repo, "git config core.worktree /tmp", SCOPE) is not None


def test_git_config_include_policy_only_stays_allowed(repo: Path) -> None:
    # The state lane is scope-only; policy-only mode keeps its own checks.
    assert _run(repo, "git config include.path /tmp/x", None, POLICY) is None
    assert _run(repo, "git config --edit", None, POLICY) is None

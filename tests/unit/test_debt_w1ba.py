"""debt-w1b: LCB-state shell bypasses (FOLLOWUPS lines 44, 50, 51, 52, 53).

The original wave pinned additional denials in `scripts/lib/shell_guard.py`. Except for the explicitly
adjudicated literal env chdir below, no command `origin/main` denies may turn allowed, and no allow `origin/main` pins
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
    # debt-w24 narrows this: a start point whose traversal would delete a protected file is
    # denied in policy-only mode too, unless a `-name` filter provably excludes it.
    assert _run(repo, "find . -name '*.pyc' -delete", None, POLICY) is None
    assert _run(repo, "find migrations -name '*.pyc' -delete", None, POLICY) is None
    assert _run(repo, "find migrations -delete", None, POLICY) is not None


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
    # the extraction directory; origin/main allows it and so does this fix. The extraction
    # directory is a fresh sibling of the repo, never an ancestor of it (a /tmp path would hold
    # the repo's LCB state when tmp_path itself lives under /tmp, as in CI).
    dest = repo.parent / "dest"
    dest.mkdir(exist_ok=True)
    assert _run(repo, f"cd {dest} && cpio -i --no-absolute-filenames < f.cpio", SCOPE) is None


# --- FOLLOWUPS 51: shell -o values, busybox applets, xargs wrappers ------------------------------------


def test_shell_with_option_value_unwraps_to_the_script(repo: Path) -> None:
    # main's _unwrap_command is untouched: `-o pipefail` before `-c` reads as a script file there.
    # The NEW _shell_option_denial recovers the script; its denial is pinned by the _run tests.
    argv, script = shell_guard._unwrap_command(["bash", "-o", "pipefail", "-c", "rm -rf .lcb"])
    assert (argv, script) == (None, None)
    argv, script = shell_guard._unwrap_command(["bash", "+o", "posix", "-c", "rm -rf .lcb"])
    assert (argv, script) == (None, None)


def test_shell_option_value_without_script_still_not_a_wrapper(repo: Path) -> None:
    # A script file (origin/main behavior) stays a script file: no inner command is synthesized.
    assert shell_guard._unwrap_command(["bash", "x.sh"]) == (None, None)
    # main's _unwrap_command returns the word right after `-c` (`-o`); the NEW check resolves the
    # real script (first non-option word after the options) — pinned by the _run tests below.


def test_busybox_applet_unwraps_to_the_applet_argv(repo: Path) -> None:
    # main's _unwrap_command is untouched: a busybox applet is (None, None) there; the deny-only
    # checks in the state lane and _shell_option_denial cover the applet and shell spellings.
    assert shell_guard._unwrap_command(["busybox", "rm", "-rf", ".lcb"]) == (None, None)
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


# FOLLOWUPS 321 (round-3 note, part a): the refusals of `sh -O extglob -c '<destructive cmd>'` and
# `bash +o posix -c '<same>'` end to end through the whole hook path — the round-1 `_unwrap_command`
# tests above pin only main's `(None, None)`, which alone would leave the inner command unchecked.
def test_sh_dash_O_extglob_script_write_is_denied(repo: Path) -> None:
    reason = _run(repo, "sh -O extglob -c 'rm -rf migrations'", SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_bash_plus_o_posix_script_write_is_denied(repo: Path) -> None:
    reason = _run(repo, "bash +o posix -c 'rm -rf migrations'", SCOPE)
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


@pytest.mark.parametrize(
    "cmd",
    [
        "env -C src rm app.py",
        "env -Csrc touch app.py",
        "env -C src /bin/cp app.py copy.py",
        "env -C src mv app.py renamed.py",
        "env -C src tee output.txt",
        "env -C src rmdir old",
        "env -C src unlink old",
        "env -C src truncate -s0 app.py",
        "env -C src install app.py copy.py",
        "env --chdir src rm -- app.py",
        "/usr/bin/env --chdir=src touch 'new file.py'",
    ],
)
def test_env_chdir_checks_literal_write_from_child_cwd(repo: Path, cmd: str) -> None:
    # FOLLOWUPS 316: the old outer-cwd assertion pinned a false refusal.
    assert _run(repo, "rm app.py", SCOPE, POLICY) is not None
    assert _run(repo, cmd, SCOPE, POLICY) is None


def test_env_chdir_uses_actual_directory_and_scope(repo: Path) -> None:
    sub = repo / "src" / "two words"
    sub.mkdir()
    for lane in ("direct", "plan", "wave"):
        assert _run(repo, f'env -C "{sub}" touch new.py', {**SCOPE, "lane": lane}) is None
    assert _run(repo, "env -C tests touch test_a.py", {**SCOPE, "locked_test_paths": ["tests/test_a.py"]})
    assert _run(repo, "env -C migrations touch 001.sql", WIDE_SCOPE, POLICY)
    assert _run(repo, "env -C src touch app.py", {**SCOPE, "lane": "stop_for_human"})
    at_cap = {**SCOPE, "max_nontest_files": 1}
    assert _run(repo, "env -C src touch app.py", at_cap) is None
    assert _run(repo, "env -C src touch app.py new.py", at_cap)
    assert _run(repo, "env -C src touch app.py", {**SCOPE, "tampered": "changed"})


@pytest.mark.parametrize(
    "cmd",
    [
        "env -C src touch ../README.md",
        "env -C docs touch src/app.py",
        "env -C src touch app.py > README.md",
        "env -C src > README.md",
        "env -C src/missing touch x",
        "env -C src/app.py touch x",
        'env -C "$dir" touch app.py',
        "env -C s?c touch app.py",
        "env -C src touch *.py",
        "env -C src -C src touch app.py",
        "env -C src env touch app.py",
        "sudo -D src touch app.py",
    ],
)
def test_env_chdir_retains_other_refusals(repo: Path, cmd: str) -> None:
    assert _run(repo, cmd, SCOPE, POLICY) is not None


def test_env_chdir_does_not_rebase_outer_redirection_or_follow_directory_alias(repo: Path) -> None:
    assert _run(repo, "env -C src cat app.py > src/log", SCOPE) is None
    assert _run(repo, "env -C src cat app.py > log", SCOPE) is not None
    (repo / "alias").symlink_to("src", target_is_directory=True)
    assert _run(repo, "env -C alias touch app.py", SCOPE) is not None


def test_env_chdir_policy_only_stays_allowed(repo: Path) -> None:
    # The chdir recursion also runs under a policy alone; here the inner command's own checks
    # (a state-free directory, a read) keep the allow.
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


# --- review round 1 additions (deny-only) ----------------------------------------

# 4. busybox -c keeps main's shell path (the script is checked, not treated as an applet argv).
def test_busybox_dash_c_script_is_checked(state_repo: Path) -> None:
    assert _run(state_repo, "busybox -c 'rm -rf .l?b .g?t/l?b'", WIDE_SCOPE) is not None
    assert _run(state_repo, "busybox -xc 'rm -rf .l?b .g?t/l?b'", WIDE_SCOPE) is not None


# L51: shell option spellings.
def test_shell_option_cluster_with_value_is_denied(state_repo: Path) -> None:
    # `-euo pipefail` carries `o`: the script position cannot be located exactly.
    assert _run(state_repo, "bash -euo pipefail -c 'rm -rf .l?b .g?t/l?b'", WIDE_SCOPE) is not None


def test_shell_dash_c_before_options_script_is_checked(state_repo: Path) -> None:
    # `bash -c -o pipefail 'script'`: the script is the first non-option word after the options.
    assert _run(state_repo, "bash -c -o pipefail 'rm -rf .l?b .g?t/l?b'", WIDE_SCOPE) is not None


def test_busybox_repeated_and_ash_hush_shells_unwrap(state_repo: Path) -> None:
    # main's _unwrap_command stays (None, None) for these; the NEW _shell_option_denial reads them.
    assert shell_guard._unwrap_command(["busybox", "busybox", "rm", "-rf", "x"]) == (None, None)
    # ash/hush are not in main's _SHELLS, so main returns (None, None); the NEW check reads them.
    assert shell_guard._unwrap_command(["busybox", "ash", "-c", "rm -rf x"]) == (None, None)
    assert shell_guard._unwrap_command(["busybox", "hush", "-c", "rm -rf x"]) == (None, None)
    assert _run(state_repo, "busybox ash -c 'rm -rf .l?b .g?t/l?b'", WIDE_SCOPE) is not None
    assert _run(state_repo, "busybox hush -c 'rm -rf .l?b .g?t/l?b'", WIDE_SCOPE) is not None
    assert _run(state_repo, "busybox busybox rm -rf .l?b .g?t/l?b", WIDE_SCOPE) is not None


def test_shell_option_cluster_without_scope_stays_allowed(repo: Path) -> None:
    # No scope and no policy: the unevaluable cluster keeps the no-scope allow.
    assert _run(repo, "bash -euo pipefail -c 'rm -rf x'", None) is None


# L51: xargs/parallel unknown options.
def test_xargs_parallel_unknown_option_is_denied(state_repo: Path) -> None:
    assert _run(state_repo, "parallel -j 4 env rm -rf .l?b .g?t/l?b", WIDE_SCOPE) is not None
    assert _run(state_repo, "xargs --max-procs 4 env rm -rf < list.txt", WIDE_SCOPE) is not None


def test_xargs_known_options_stay_allowed(repo: Path) -> None:
    # The value options the deep check knows keep origin/main's allow for a benign command.
    assert _run(repo, "xargs -n 2 -P 4 echo < list.txt", SCOPE) is None


# L52: env/sudo chdir spellings.
@pytest.mark.parametrize(
    "cmd",
    [
        "env -C .g?t rm -rf [sl][rc][cb]",
        "env -C.g?t rm -rf [sl][rc][cb]",
        "env -iC .g?t rm -rf [sl][rc][cb]",
        "env --chdir=.g?t rm -rf [sl][rc][cb]",
        "env --chd=.g?t rm -rf [sl][rc][cb]",
        "env --chdir .g?t rm -rf [sl][rc][cb]",
        "sudo -D .g?t rm -rf [sl][rc][cb]",
        "sudo --chdir .g?t rm -rf [sl][rc][cb]",
        "sudo --chdir=.g?t rm -rf [sl][rc][cb]",
        "env -u FOO -C .g?t rm -rf [sl][rc][cb]",
        "sudo -u root -D .g?t rm -rf [sl][rc][cb]",
        "env -S 'rm -rf .g?t/l?b'",
    ],
)
def test_wrapper_chdir_spellings_are_denied(state_repo: Path, cmd: str) -> None:
    assert _run(state_repo, cmd, WIDE_SCOPE) is not None, cmd


def test_wrapper_value_options_without_chdir_stay_allowed(repo: Path) -> None:
    assert _run(repo, "env -u FOO rm src/app.py", SCOPE) is None
    assert _run(repo, "sudo -u root cat src/app.py", SCOPE) is None


# L50: tar/cpio spellings and TAR_OPTIONS.
@pytest.mark.parametrize(
    "cmd",
    [
        "tar xPf a.tar -C /tmp",
        "tar -xPf a.tar -C /tmp",
        "tar xf a.tar --abs -C /tmp",
        "tar xf a.tar --absolute-n -C /tmp",
        "tar xf a.tar --tr=s/X/Y/ -C /tmp",
        "tar xf a.tar --xform s/X/Y/ -C /tmp",
        "tar -xs /x/y -C /tmp",
        "bsdtar -xf a.tar -s /x/y -C /tmp",
        "tar --extract --absolute-names -f a.tar -C /tmp",
        "TAR_OPTIONS=--absolute-names tar -xf a.tar -C /tmp",
        "TAR_OPTIONS=-P tar -xf a.tar -C /tmp",
        "TAR_OPTIONS=--transform,s/X/Y/ tar -xf a.tar -C /tmp",
    ],
)
def test_archive_member_spellings_are_denied(repo: Path, cmd: str) -> None:
    assert _run(repo, cmd, SCOPE) is not None, cmd


def test_tar_options_benign_stays_allowed(repo: Path) -> None:
    # A fresh sibling of the repo as the extraction directory: never an ancestor of the repo, so
    # the destination check treats it the same wherever tmp_path lives.
    dest = repo.parent / "dest"
    dest.mkdir(exist_ok=True)
    assert _run(repo, f"TAR_OPTIONS=--verbose tar -xf a.tar -C {dest}", SCOPE) is None


# L53: git config -e and rename/copy-section.
@pytest.mark.parametrize(
    "cmd",
    [
        "git config -e",
        "git config --edit",
        "git config rename-section include core",
        "git config rename-section core include",
        "git config rename-section includeif.gitdir:/x.path core",
        "git config copy-section include core",
    ],
)
def test_git_config_edit_and_section_rename_are_denied(repo: Path, cmd: str) -> None:
    assert _run(repo, cmd, SCOPE) is not None, cmd


# L44: empty subdirectories and symlinks as find start points (FOLLOWUPS 321, part b: with
# `migrations/001.sql` still under the start point these tests could not fail — the sql file's
# denial answered for whatever the empty directory or the symlink was meant to pin — so each now
# makes its named thing the start point itself, the only operand the check can refuse).
def test_find_start_point_empty_subdir_outside_scope_is_denied(repo: Path) -> None:
    # The empty subdirectory IS the start point: nothing else is under it, so only the
    # empty-directory branch of the start-point check (the directory word itself is checked when
    # the traversal finds no entries under it) can produce the denial.
    (repo / "migrations" / "empty").mkdir()
    assert _run(repo, "find migrations/empty -delete", SCOPE) is not None


def test_find_start_point_empty_subdir_beside_an_allowed_file_is_denied(repo: Path) -> None:
    # The start point holds an allowed file (docs/guide.md under `docs/*.md`) and an empty
    # subdirectory outside the scope: the start point itself is not empty, so only `_files_under`
    # listing the subdirectory (its `dirs` loop) can produce the denial.
    (repo / "docs" / "empty").mkdir()
    scope = {**SCOPE, "allowed_paths": ["docs/*.md", *SCOPE["allowed_paths"]]}
    assert _run(repo, "find docs -delete", scope) is not None
    assert _run(repo, "find docs/guide.md -delete", scope) is None  # the allowed file alone passes


def test_find_start_point_symlink_outside_scope_is_denied(repo: Path) -> None:
    # The start point holds only a symlink to a file the scope allows (src/app.py): the write
    # check resolves through the link and allows it, so only the link's own relative path —
    # outside allowed_paths — can produce the denial.
    notes = repo / "notes"
    notes.mkdir()
    (notes / "link").symlink_to("../src/app.py")
    assert _run(repo, "find notes -delete", SCOPE) is not None


# L44: nontest accounting parity — a covered find is not denied by max_nontest_files.
def test_find_start_point_nontest_count_matches_literal_targets(repo: Path) -> None:
    # src holds 3 non-test files; the cap is 10, so the traversal over them stays allowed exactly
    # like the equivalent literal rm of each file.
    for i in range(3):
        (repo / "src" / f"m{i}.py").write_text("x = 1\n", encoding="utf-8")
    assert _run(repo, "find src -name '*.pyc' -delete", SCOPE) is None


def test_find_start_point_over_nontest_cap_is_denied(repo: Path) -> None:
    # 12 non-test files under src exceed the cap of 10: the same denial the literal targets get.
    for i in range(12):
        (repo / "src" / f"m{i}.py").write_text("x = 1\n", encoding="utf-8")
    assert _run(repo, "find src -delete", SCOPE) is not None


# Work budget: a traversal over more entries than the new checks may visit is refused.
def test_find_start_point_over_work_budget_is_denied(repo: Path) -> None:
    for i in range(5000):
        (repo / "src" / f"m{i}.py").write_text("x = 1\n", encoding="utf-8")
    assert _run(repo, "find src -delete", SCOPE) is not None


# FOLLOWUPS 321 (round-3 note, part c): `_recurse_script` charges the work budget even with no
# scope and no policy. The charge is NOT a no-op there: the recursion it pays for is the only
# thing that applies main's own oversized-glob refusal to a script hidden behind an option
# spelling main's `_unwrap_command` cannot read — so the charge stays, and this test pins why.
def test_hidden_oversized_glob_script_is_denied_without_scope_or_policy(repo: Path) -> None:
    # An oversized glob (> _MAX_GLOB_EXPANSION matches) inside a script behind `sh -O extglob -c`:
    # with neither a scope nor a policy nothing else is enforced, yet the line is refused, and
    # only through the budget-charging recursion (main's unwrap reads these tokens as a script
    # file, so its own loop never sees the pattern).
    big = repo / "big"
    big.mkdir()
    for i in range(5000):
        (big / f"f{i}").write_text("x = 1\n", encoding="utf-8")
    reason = _run(repo, "sh -O extglob -c 'rm -f big/*'", None)
    assert reason is not None and "cannot see all its targets" in reason, reason
    # The same pattern spelled where main's own loop sees it is refused the same way (control).
    assert _run(repo, "rm -f big/*", None) is not None

# --- review round 2 additions (main's parsers untouched) -------------------------

# The review's bypass: env -uC is "unset C", not a chdir; main's unwrap still checks rm -rf ...
def test_env_dash_uC_is_unset_not_chdir(state_repo: Path) -> None:
    assert _run(state_repo, "env -uC rm -rf .l?b .g?t/l?b", WIDE_SCOPE) is not None


# Work budget: one budget per top-level command across chdir fan-out.
def test_chdir_fanout_over_work_budget_is_denied(repo: Path) -> None:
    # A tree of glob chdirs: each env -C '*/*' fans out over d*/e* (3600 < the glob cap of 4096,
    # so the glob expansion itself succeeds), and from each d*/e* the next '*/*' matches f* — the
    # per-command work budget (4096) is exceeded before any other cap refuses.
    base = repo / "fan"
    base.mkdir()
    for i in range(60):
        for j in range(60):
            leaf = base / f"d{i}" / f"e{j}"
            leaf.mkdir(parents=True)
            (leaf / "f0").mkdir()
            (leaf / "f1").mkdir()
    reason = _run(repo, "cd fan && env -C '*/*' env -C '*/*' env -C '*/*' true", SCOPE)
    assert reason is not None and "cannot check that many" in reason, reason


# L44: a start point outside the repository root goes through check_write like rm on the same path.
def test_find_start_point_outside_root_is_denied(repo: Path) -> None:
    # A start point written from outside the root that resolves into it (`../repo/migrations`):
    # the write check denies it wherever tmp_path lives (migrations/ is outside allowed_paths),
    # and the denial comes from the new start-point check — main's own write-target loop does not
    # look at `find` operands. The `rm -rf` control shows main denies the same path for `rm`.
    assert _run(repo, "find ../repo/migrations -delete", SCOPE) is not None
    assert _run(repo, "rm -rf ../repo/migrations", SCOPE) is not None
    # A truly-outside start point (`../outside`): the `..` disables the write check's /tmp
    # allowance and realpath_in_repo refuses the escape, so the verdict holds wherever tmp_path
    # lives. This is the only test of the outside-root branch of the start-point check; the
    # `rm -rf` control pins main's own denial of the same path.
    outside = repo.parent / "outside"
    outside.mkdir(exist_ok=True)
    (outside / "f.txt").write_text("x\n", encoding="utf-8")
    assert _run(repo, "find ../outside -delete", SCOPE) is not None
    assert _run(repo, "rm -rf ../outside", SCOPE) is not None


# L44: an empty start directory is itself checked, not only its contents.
def test_find_start_point_empty_directory_only_is_denied(repo: Path) -> None:
    empty = repo / "migrations" / "only_empty"
    empty.mkdir()
    # migrations/ holds only the empty subdirectory: no file anywhere under the start point.
    for p in (repo / "migrations").rglob("*"):
        if p.is_file():
            p.unlink()
    assert _run(repo, "find migrations -delete", SCOPE) is not None


def test_find_start_point_symlink_only_is_denied(repo: Path) -> None:
    # migrations/ holds only a symlink: no regular file under the start point.
    for p in (repo / "migrations").rglob("*"):
        if p.is_file():
            p.unlink()
    (repo / "migrations" / "only_link").symlink_to("../src/app.py")
    assert _run(repo, "find migrations -delete", SCOPE) is not None


# L53: --rename-sec.../--copy-sec... abbreviations count.
@pytest.mark.parametrize(
    "cmd",
    [
        "git config --rename-sec include core",
        "git config --rename-section include core",
        "git config --copy-sec include core",
    ],
)
def test_git_config_section_verb_abbreviations_are_denied(repo: Path, cmd: str) -> None:
    assert _run(repo, cmd, SCOPE) is not None, cmd


# L50: cpio --ext... counts as extraction.
def test_cpio_extract_abbreviation_without_no_absolute_is_denied(repo: Path) -> None:
    assert _run(repo, "cd /tmp && cpio --ext < f.cpio", SCOPE) is not None


# L50: export TAR_OPTIONS earlier in the same command line.
def test_export_tar_options_then_tar_is_denied(repo: Path) -> None:
    assert _run(repo, "export TAR_OPTIONS=--absolute-names && tar -xf a.tar -C /tmp", SCOPE) is not None


# env -S carrying a chdir.
def test_env_split_string_with_chdir_is_denied(state_repo: Path) -> None:
    assert _run(state_repo, "env -S '-C .git rm -rf l*'", WIDE_SCOPE) is not None


# nearby main-denied controls stay denied.
def test_nearby_main_denials_stay_denied(state_repo: Path) -> None:
    assert _run(state_repo, "env rm -rf .l?b .g?t/l?b", WIDE_SCOPE) is not None
    assert _run(state_repo, "bash -c 'rm -rf .l?b .g?t/l?b'", WIDE_SCOPE) is not None
    assert _run(state_repo, "xargs rm -rf < list.txt", WIDE_SCOPE) is not None
    assert _run(state_repo, "tar -xPf a.tar -C /tmp", SCOPE) is not None
    assert _run(state_repo, "git config include.path /tmp/x", SCOPE) is not None

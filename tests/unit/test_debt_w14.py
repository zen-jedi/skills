"""debt-w14: env/sudo short option clusters hid a split string or a chdir.

`_wrapper_chdir_value` and `_wrapper_inner_line` only recognized a value option (`-S`, `-C`, `-u`)
when it was the first letter of a short-option word, so a cluster like `env -iS'rm …'` (the `S` is
a split string) or `env -iu X -C src rm …` (the `u` hides the chdir view behind it) was read as
plain flags and the wrapper ran with no chdir/split-string check at all. Both functions now read a
cluster the way the tool itself reads it (GNU getopt): the flag letters come first, and the first
value-taking letter takes the rest of the word or, when the word ends there, the next word.

Every denial here fails on origin/main (measured: the four `env` cluster allows, the `-iu X -C src`
chdir bypass, and `sudo -uD /`/`sudo -nR /` were allowed); the controls keep main's answer. All
cases run through the pretool hook, as the existing shell-guard tests do, so the scope lock, the
policy load and the write check all run as on a real harness. Deny-only: nothing main denies turns
allowed, and policy-free repositories are unchanged.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, git_run, init_git_repo
from lib.git_ops import head_sha

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-c"]],
    "ci_commands": [[sys.executable, "-c", "pass"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}


def _repo(tmp_path: Path) -> Path:
    """A repository with the policy committed at HEAD (the hook reads the policy from git, never
    from the working tree), so the protected-path rules are enforced as on a real harness."""
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            "README.md": "# r\n",
            "src/app.py": "x = 1\n",
            "migrations/001.sql": "create table t;\n",
        },
    )
    (repo / ".lcb-policy.json").write_text(json.dumps(POLICY, indent=2) + "\n", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", "policy")
    return repo


def _scope(repo: Path) -> None:
    data = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**"],
        "locked_test_paths": [],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": head_sha(repo),
        "verification_cmd": f"{sys.executable} -m pytest -q -p no:cacheprovider tests",
        "created_at": "2026-12-16T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
        "targets": ["src/app.py"],
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


def _bash(repo: Path, command: str, *, scoped: bool = True) -> tuple[str, str]:
    """Run the command through a pretool hook, as the existing shell-guard tests do."""
    if scoped:
        _scope(repo)
    payload = json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}})
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE"):
        env.pop(key, None)
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        cwd=repo,
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    return str(spec.get("permissionDecision", "missing")), str(spec.get("permissionDecisionReason", ""))


# --- the measured bypasses: each was allowed on origin/main --------------------------------------------------


def test_env_cluster_with_split_string_is_denied(tmp_path: Path) -> None:
    """`env -iS'rm …'`: the `S` after the flag `i` is a split string, so real env runs `rm` on the
    protected file; main read the cluster as plain flags and allowed it."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -iS'rm migrations/001.sql'")
    assert decision == "deny", reason
    assert "protected path" in reason, reason


def test_env_cluster_v_flag_split_string_is_denied(tmp_path: Path) -> None:
    """`env -vS'rm …'`: `-v` is a plain flag, `S` the split string; allowed on main."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -vS'rm migrations/001.sql'")
    assert decision == "deny", reason


def test_env_cluster_i0_split_string_is_denied(tmp_path: Path) -> None:
    """`env -i0S'rm …'`: two flags then the split string; allowed on main."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -i0S'rm migrations/001.sql'")
    assert decision == "deny", reason


def test_env_cluster_iv_split_string_is_denied(tmp_path: Path) -> None:
    """`env -ivS'rm …'`: allowed on main."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -ivS'rm migrations/001.sql'")
    assert decision == "deny", reason


def test_env_cluster_hidden_chdir_is_denied(tmp_path: Path) -> None:
    """`env -iu X -C src rm ../README.md` under scope `src/**`: the cluster hides the `-u`, so
    main's chdir scan stopped at `X` and never saw the chdir out of the scope (draft p13.u18)."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -iu X -C src rm ../README.md")
    assert decision == "deny", reason
    assert "outside allowed_paths" in reason, reason


def test_sudo_cluster_hidden_chdir_is_denied(tmp_path: Path) -> None:
    """`sudo -kD / rm …`: the flag `k` hides the `-D` chdir (sudo(1) `-D directory, --chdir`), so
    main's chdir scan never saw it; measured allowed on main (the same reading as `-iD`, which
    main already caught only by accident of its `D`-scan, while `-kD` slipped through)."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "sudo -kD / rm migrations/001.sql")
    assert decision == "deny", reason


def test_sudo_cluster_hidden_chroot_is_denied(tmp_path: Path) -> None:
    """`sudo -nR / rm …`: the cluster hides an `-R` chroot (sudo(1) `-R directory, --chroot`);
    measured allowed on main."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "sudo -nR / rm migrations/001.sql")
    assert decision == "deny", reason


# --- controls: main's answer is kept ------------------------------------------------------------------------


def test_env_without_cluster_stays_allowed(tmp_path: Path) -> None:
    """`env -i rm src/a.py` under scope `src/**`: allowed on main, still allowed."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -i rm src/a.py")
    assert decision == "allow", reason


def test_env_cluster_split_string_echo_stays_allowed(tmp_path: Path) -> None:
    """`env -iS'echo hi'`: a split string that changes nothing stays allowed."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -iS'echo hi'")
    assert decision == "allow", reason


def test_env_detached_value_option_stays_allowed(tmp_path: Path) -> None:
    """`env -u X true`: a value option spelled separately stays allowed."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -u X true")
    assert decision == "allow", reason


def test_env_split_string_spellings_main_denies_stay_denied(tmp_path: Path) -> None:
    """The already-denied forms keep main's denial."""
    repo = _repo(tmp_path)
    for cmd in (
        "env -S'rm migrations/001.sql'",
        "env -i -S'rm migrations/001.sql'",
        "env --split-string='rm migrations/001.sql'",
        "env -uX -S'rm migrations/001.sql'",
    ):
        decision, reason = _bash(repo, cmd)
        assert decision == "deny", (cmd, reason)


def test_env_attached_chdir_cluster_stays_denied(tmp_path: Path) -> None:
    """`env -iCmigrations rm 001.sql` (an attached chdir inside a cluster) stays denied."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -iCmigrations rm 001.sql")
    assert decision == "deny", reason


# --- fail-closed: a cluster the guard cannot read exactly ---------------------------------------------------


def test_env_value_letter_at_end_of_argv_is_denied(tmp_path: Path) -> None:
    """`env -iu` (a value letter with no word left): unreadable, so the guard refuses under a
    policy or a scope instead of guessing at the value it hides."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -iu")
    assert decision == "deny", reason
    assert "cannot read exactly" in reason and "Next:" in reason, reason


def test_env_unknown_letter_cluster_is_denied(tmp_path: Path) -> None:
    """`env -q rm src/a.py` (`q` is not an env option): the cluster cannot be read, so it is
    refused under a policy even though the inner command writes inside the scope."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "env -q rm src/a.py")
    assert decision == "deny", reason
    assert "cannot read exactly" in reason, reason


def test_unreadable_cluster_without_scope_or_policy_stays_allowed(tmp_path: Path) -> None:
    """Without a policy and without a scope, an unreadable cluster keeps main's allow (the hook
    reads the policy from git, so a repository with no committed policy at all is policy-free)."""
    repo = init_git_repo(
        tmp_path / "bare",
        files={"README.md": "# r\n", "src/app.py": "x = 1\n"},
    )
    decision, reason = _bash(repo, "env -q rm src/a.py", scoped=False)
    assert decision == "allow", reason

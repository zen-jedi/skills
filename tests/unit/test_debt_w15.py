"""debt-w15: a shell whose leading long or `+` options hide the `-c` script from the guard.

Bash runs `parse_long_options` over the words before the script: `--rcfile x` and `-rcfile x`
consume the value word, a `+` option word is an option too, and after `-c` a word starting with
`-` or `+` is still parsed as an option, so the script bash runs is the next NON-option word —
not the word the guard's `_unwrap_command` reads. Real bash runs the `rm` in every case below
(verified on bash 5.3); on origin/main every one of the five attack forms was allowed because the
guard either read no wrapper at all (`--rcfile x -c`, `+e -o pipefail -c`) or read the wrong word
as the script (`-rcfile x -c` reads `x`, `-c +e` reads `+e`). Under a policy or a scope such a
command is now denied with a `Next:` hint; the harmless forms the guard already reads exactly
(`bash -c 'echo hi'`, `bash -e -c 'echo hi'`, `bash script.sh`, `bash --norc -c 'echo hi'`) keep
main's answer. All denials run through the pretool hook, so the policy load and the write check
run as on a real harness.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo

RM = "rm migrations/001.sql"


def _repo(tmp_path: Path) -> Path:
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            "README.md": "# r\n",
            "src/app.py": "x = 1\n",
            "migrations/001.sql": "create table t (id int);\n",
        },
    )
    # The hook loads the policy from HEAD, so it must be committed.
    policy = {
        "schema_version": "1.0",
        "verify_commands": [[sys.executable, "-c"]],
        "ci_commands": [[sys.executable, "-c", "pass"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": [],
        "approvers": [],
    }
    (repo / ".lcb-policy.json").write_text(json.dumps(policy) + "\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "policy")
    return repo


def _git(repo: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    subprocess.run(
        ["git", "-c", "user.email=p@example.com", "-c", "user.name=p", *args],
        cwd=repo, check=True, capture_output=True, text=True, env=env,
    )


def _bash(repo: Path, command: str) -> tuple[str, str]:
    """Run the command through the pretool hook, as the existing shell-guard tests do."""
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


# --- the five attack forms: denied here, allowed on origin/main -----------------------------------------


def test_rcfile_value_word_hides_script(tmp_path: Path) -> None:
    """`--rcfile x` consumes `x` as its value, so the guard reads no wrapper at all while bash
    runs the `rm` as the `-c` script."""
    decision, reason = _bash(_repo(tmp_path), f"bash --rcfile x -c '{RM}'")
    assert decision == "deny", reason
    assert "Next:" in reason, reason


def test_single_dash_rcfile_value_word_hides_script(tmp_path: Path) -> None:
    """`-rcfile x` is the same long option with one dash: bash consumes `x`, the guard reads `x`
    as the script and never sees the `rm`."""
    decision, reason = _bash(_repo(tmp_path), f"bash -rcfile x -c '{RM}'")
    assert decision == "deny", reason
    assert "Next:" in reason, reason


def test_init_file_value_word_hides_script(tmp_path: Path) -> None:
    """`--init-file x` consumes `x` as its value, exactly like `--rcfile`."""
    decision, reason = _bash(_repo(tmp_path), f"bash --init-file x -c '{RM}'")
    assert decision == "deny", reason
    assert "Next:" in reason, reason


def test_plus_option_before_c_hides_script(tmp_path: Path) -> None:
    """`+e -o pipefail` are option words to bash, so the `-c` script still runs; the guard's
    reader stops at the `+` word and reads no wrapper at all."""
    decision, reason = _bash(_repo(tmp_path), f"bash +e -o pipefail -c '{RM}'")
    assert decision == "deny", reason
    assert "Next:" in reason, reason


def test_plus_option_after_c_hides_script(tmp_path: Path) -> None:
    """After `-c`, bash still parses `+e` as an option, so the script bash runs is the next word;
    the guard reads `+e` as the script and never sees the `rm`."""
    decision, reason = _bash(_repo(tmp_path), f"bash -c +e '{RM}'")
    assert decision == "deny", reason
    assert "Next:" in reason, reason


# --- paired harmless forms: denied (a false block, listed in FOLLOWUPS) or kept -------------------------


def test_harmless_rcfile_form_is_denied(tmp_path: Path) -> None:
    """Paired harmless form: allowed on main (the guard reads no wrapper), denied by the fix —
    a false block, listed in FOLLOWUPS."""
    decision, reason = _bash(_repo(tmp_path), "bash --rcfile x -c 'echo hi'")
    assert decision == "deny", reason
    assert "Next:" in reason, reason


def test_harmless_plus_option_form_is_denied(tmp_path: Path) -> None:
    """Paired harmless form: allowed on main, denied by the fix — a false block, listed in
    FOLLOWUPS."""
    decision, reason = _bash(_repo(tmp_path), "bash +e -o pipefail -c 'echo hi'")
    assert decision == "deny", reason
    assert "Next:" in reason, reason


def test_harmless_script_word_plus_option_form_is_denied(tmp_path: Path) -> None:
    """Paired harmless form: allowed on main, denied by the fix — a false block, listed in
    FOLLOWUPS."""
    decision, reason = _bash(_repo(tmp_path), "bash -c +e 'echo hi'")
    assert decision == "deny", reason
    assert "Next:" in reason, reason


def test_harmless_single_dash_rcfile_form_is_denied(tmp_path: Path) -> None:
    """Paired harmless form of `-rcfile x -c`: allowed on main, denied by the fix (a false block)."""
    decision, reason = _bash(_repo(tmp_path), "bash -rcfile x -c 'echo hi'")
    assert decision == "deny", reason


def test_harmless_init_file_form_is_denied(tmp_path: Path) -> None:
    """Paired harmless form of `--init-file x -c`: allowed on main, denied by the fix (a false block)."""
    decision, reason = _bash(_repo(tmp_path), "bash --init-file x -c 'echo hi'")
    assert decision == "deny", reason


def test_plus_c_runs_the_command_string(tmp_path: Path) -> None:
    """bash sets its pending-command flag for `+c` exactly as for `-c`, so `bash +c 'rm ...'` runs
    the `rm`; the `+` word is refused."""
    decision, reason = _bash(_repo(tmp_path), f"bash +c '{RM}'")
    assert decision == "deny", reason


def test_double_dash_after_c_stays_denied(tmp_path: Path) -> None:
    """Control: after `-c`, `--` ends bash's options and the next word is the command string; main's
    `_shell_option_denial` already reads it (it skips `--` after `-c`), so this stays denied."""
    decision, reason = _bash(_repo(tmp_path), f"bash -c -- '{RM}'")
    assert decision == "deny", reason


def test_zsh_emulate_value_hides_script(tmp_path: Path) -> None:
    """zsh's `--emulate MODE` takes the next word as its value, so the `-c` script still runs
    (reviewed against zsh's `parseopts`; zsh is not installed on the lead's host). Every zsh
    `--word` is refused; the harmless form is a false block."""
    for sub, command in (("attack", f"zsh --emulate sh -c '{RM}'"), ("harmless", "zsh --emulate sh -c 'echo hi'")):
        decision, reason = _bash(_repo(tmp_path / sub), command)
        assert decision == "deny", (command, reason)


# --- controls: forms the guard already reads exactly keep main's answer ---------------------------------


def test_plain_dash_c_stays_allowed(tmp_path: Path) -> None:
    decision, reason = _bash(_repo(tmp_path), "bash -c 'echo hi'")
    assert decision == "allow", reason


def test_short_option_before_c_stays_allowed(tmp_path: Path) -> None:
    decision, reason = _bash(_repo(tmp_path), "bash -e -c 'echo hi'")
    assert decision == "allow", reason


def test_script_file_stays_allowed(tmp_path: Path) -> None:
    decision, reason = _bash(_repo(tmp_path), "bash script.sh")
    assert decision == "allow", reason


def test_no_value_long_option_before_c_stays_allowed(tmp_path: Path) -> None:
    """`--norc` takes no value, so the guard skips it exactly as bash does and keeps main's
    allow for the harmless form."""
    decision, reason = _bash(_repo(tmp_path), "bash --norc -c 'echo hi'")
    assert decision == "allow", reason


# --- controls: the forms main already denies stay denied ------------------------------------------------


def test_plus_e_before_c_stays_denied(tmp_path: Path) -> None:
    decision, reason = _bash(_repo(tmp_path), f"bash +e -c '{RM}'")
    assert decision == "deny", reason


def test_norc_before_c_with_rm_stays_denied(tmp_path: Path) -> None:
    decision, reason = _bash(_repo(tmp_path), f"bash --norc -c '{RM}'")
    assert decision == "deny", reason


def test_posix_before_c_with_rm_stays_denied(tmp_path: Path) -> None:
    decision, reason = _bash(_repo(tmp_path), f"bash -posix -c '{RM}'")
    assert decision == "deny", reason

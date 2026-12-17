"""Guard extraction against TAR_OPTIONS supplied by env or a later assignment.

Exercise the guard only. No shell payload is run.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from conftest import init_git_repo
from lib import guard
from lib.shell_guard import _check_run_command

POLICY: dict[str, Any] = {
    "schema_version": "1.0",
    "verify_commands": [["python3", "-m", "pytest"]],
    "ci_commands": [["python3", "-m", "pytest"]],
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


# --- RED: the three spellings the follow-up names -------------------------------------------------------


def test_env_wrapped_tar_options_is_denied(repo: Path) -> None:
    reason = _run(repo, "env TAR_OPTIONS=--absolute-names tar -xf a.tar -C src", SCOPE)
    assert reason is not None and "Next:" in reason, reason


@pytest.mark.parametrize(
    "cmd",
    [
        "env TAR_OPTIONS=-P tar -xf a.tar -C src",
        "env -- TAR_OPTIONS=-P tar -xf a.tar -C src",
        "env TAR_OPTIONS=-P /usr/bin/tar -xf a.tar -C src",
        "env TAR_OPTIONS=--transform,s/X/Y/ tar -xf a.tar -C src",
        "env -u FOO TAR_OPTIONS=-P tar -xf a.tar -C src",
        "env TAR_OPTIONS=-P TAR_OPTIONS=--verbose tar -xf a.tar -C src",
        "env TAR_OPTIONS='-P --absolute-names' tar -xf a.tar -C src",
        "sudo env TAR_OPTIONS=-P tar -xf a.tar -C src",
        "busybox env TAR_OPTIONS=-P tar -xf a.tar -C src",
        "env -S 'TAR_OPTIONS=-P tar -xf a.tar -C src'",
    ],
)
def test_env_wrapped_tar_options_spellings_are_denied(repo: Path, cmd: str) -> None:
    assert _run(repo, cmd, SCOPE) is not None, cmd


def test_repeated_tar_options_words_in_one_export_are_denied(repo: Path) -> None:
    reason = _run(repo, "export TAR_OPTIONS=--verbose TAR_OPTIONS=-P; tar -xf a.tar -C src", SCOPE)
    assert reason is not None and "Next:" in reason, reason


def test_repeated_tar_options_exports_are_denied(repo: Path) -> None:
    reason = _run(
        repo, "export TAR_OPTIONS=--verbose; export TAR_OPTIONS=--absolute-names; tar -xf a.tar -C src", SCOPE
    )
    assert reason is not None and "Next:" in reason, reason


@pytest.mark.parametrize(
    "cmd",
    [
        "export TAR_OPTIONS=-P TAR_OPTIONS=--verbose; tar -xf a.tar -C src",
        "export TAR_OPTIONS=--verbose; TAR_OPTIONS=-P tar -xf a.tar -C src",
        "TAR_OPTIONS=--verbose TAR_OPTIONS=-P tar -xf a.tar -C src",
        "export TAR_OPTIONS=--verbose; export TAR_OPTIONS=--verbose; export TAR_OPTIONS=-P; tar -xf a.tar -C src",
        "export TAR_OPTIONS=--verbose && export TAR_OPTIONS=-s /x/y && tar -xf a.tar -C src",
    ],
)
def test_a_harmless_earlier_value_does_not_hide_a_later_unsafe_one(repo: Path, cmd: str) -> None:
    assert _run(repo, cmd, SCOPE) is not None, cmd


# --- GREEN: the follow-up's named controls ------------------------------------------------------------


def test_normal_extraction_stays_allowed(repo: Path) -> None:
    assert _run(repo, "tar -xf a.tar -C src", SCOPE) is None


def test_echoed_tar_options_word_stays_allowed(repo: Path) -> None:
    # `echo TAR_OPTIONS=-P` passes the word as an argument; it never reaches tar's environment.
    assert _run(repo, "export TAR_OPTIONS=--verbose; echo TAR_OPTIONS=-P; tar -xf a.tar -C src", SCOPE) is None


def test_simple_normal_env_invocations_stay_allowed(repo: Path) -> None:
    assert _run(repo, "env tar -xf a.tar -C src", SCOPE) is None
    assert _run(repo, "env -u FOO tar -xf a.tar -C src", SCOPE) is None
    assert _run(repo, "env TAR_OPTIONS=--verbose tar -xf a.tar -C src", SCOPE) is None
    assert _run(repo, "env TAR_OPTIONS=-P echo tar", SCOPE) is None
    assert _run(repo, "env echo TAR_OPTIONS=-P", SCOPE) is None
    assert _run(repo, "env TAR_OPTIONS=-P tar -tf a.tar", SCOPE) is None
    assert _run(repo, "env -a TAR_OPTIONS=-P tar -xf a.tar -C src", SCOPE) is None
    assert _run(repo, "env TAR_OPTIONS=--verbose tar -xf a.tar -C src", {**SCOPE, "allowed_paths": ["**"]}) is None


def test_pure_safe_exports_stay_allowed(repo: Path) -> None:
    assert _run(repo, "export TAR_OPTIONS=--verbose; tar -xf a.tar -C src", SCOPE) is None
    assert _run(repo, "export TAR_OPTIONS=--verbose; tar -xf a.tar -C src", None, POLICY) is None
    assert _run(repo, "export TAR_OPTIONS=--verbose TAR_OPTIONS=--verbose; tar -xf a.tar -C src", SCOPE) is None
    assert _run(repo, "export TAR_OPTIONS; tar -xf a.tar -C src", SCOPE) is None


def test_quoted_text_and_unrelated_commands_stay_allowed(repo: Path) -> None:
    assert _run(repo, "echo \"tar -xPf a.tar\"; tar -xf a.tar -C src", SCOPE) is None
    assert _run(repo, "grep -n TAR_OPTIONS README.md; tar -xf a.tar -C src", SCOPE) is None
    assert _run(repo, "ls src; cp src/app.py src/app2.py", SCOPE) is None


def test_export_after_extraction_does_not_retroactively_change_it(repo: Path) -> None:
    line = "export TAR_OPTIONS=--verbose; tar -xf a.tar -C src; export TAR_OPTIONS=-P"
    assert _run(repo, line, SCOPE) is None
    assert _run(repo, line + "; tar -xf b.tar -C src", SCOPE) is not None


def test_legacy_policy_only_contract_stays_allowed(repo: Path) -> None:
    # The archive state lane is scope-only, exactly as pinned in test_debt_w1ba.py.
    assert _run(repo, "tar -xPf a.tar -C /tmp", None, POLICY) is None
    assert _run(repo, "env TAR_OPTIONS=-P tar -xf a.tar -C src", None, POLICY) is None
    assert _run(repo, "export TAR_OPTIONS=-P; tar -xf a.tar -C src", None, POLICY) is None


def test_main_denials_stay_denied(repo: Path) -> None:
    # Preserve the historical first match even where it is conservative.
    assert _run(repo, "echo 'TAR_OPTIONS=-P'; tar -xf a.tar -C src", SCOPE) is not None
    assert _run(repo, "sudo TAR_OPTIONS=-P tar -xf a.tar -C src", SCOPE) is not None
    assert _run(repo, "export TAR_OPT'IONS'=-P; tar -xf a.tar -C src", SCOPE) is not None
    assert _run(repo, "tar -xPf a.tar -C /tmp", SCOPE) is not None
    assert _run(repo, "TAR_OPTIONS=-P tar -xf a.tar -C /tmp", SCOPE) is not None
    assert _run(repo, "export TAR_OPTIONS=--absolute-names && tar -xf a.tar -C /tmp", SCOPE) is not None
    assert _run(repo, "tar -xf a.tar -C .", SCOPE) is not None

"""Unit tests for the F4 bounded read-only decision path in `shell_guard` and `release`.

Only normal maintenance input, over-limit benign lists, and synthetic data/AST fixtures: no
command is executed by these tests; every input is a string analyzed in isolation.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import init_git_repo
from lib import shell_guard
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
}


def _allow(*_args: Any, **_kw: Any) -> None:
    # The write-target decision belongs to guard.py's _check_proposed_write; these tests exercise
    # shell_guard's own segment/token decisions only.
    return None


def _run(root: Path, cmd: str, scope: dict[str, Any] | None, policy: dict[str, Any] | None = None) -> str | None:
    return _check_run_command(root, root, scope, cmd, set(), policy, check_write=_allow)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return init_git_repo(
        tmp_path / "repo",
        files={"README.md": "# r\n", "src/app.py": "x = 1\n", "tests/test_a.py": "def test_a():\n    pass\n"},
    )


# --- R1: bounded segment / glob analysis ---------------------------------------------------------------


def test_segment_bound_refuses_instead_of_truncating(repo: Path) -> None:
    line = " && ".join(["ls"] * (shell_guard._MAX_SEGMENTS + 1))
    reason = _run(repo, line, SCOPE)
    assert reason is not None and "oversized command" in reason and "Next:" in reason


def test_maintenance_sized_segment_lists_stay_allowed(repo: Path) -> None:
    line = " && ".join(["cat src/app.py"] * 200)  # below _MAX_SEGMENTS
    assert _run(repo, line, SCOPE) is None
    assert _run(repo, line, None, POLICY) is None


def test_maintenance_command_set_stays_allowed(repo: Path) -> None:
    for line in (
        "git status && git log --oneline -3 && git diff HEAD~1",
        "git add . && git commit -m 'x'",
        f"{sys.executable} -m pytest -q tests",
        "cat src/app.py | grep x",
        "find tests -name '*.py'",
        "mkdir -p build && touch build/x",
    ):
        assert _run(repo, line, SCOPE) is None, line
        assert _run(repo, line, None, POLICY) is None, line


def test_harmless_reads_of_lcb_state_stay_allowed(repo: Path) -> None:
    for line in ("cat .lcb/scope.json", "ls .lcb", "git log --oneline -3 -- .lcb"):
        assert _run(repo, line, SCOPE) is None, line


def test_glob_expansion_bound_refuses_partial_view(repo: Path) -> None:
    (repo / "d").mkdir()
    for i in range(shell_guard._MAX_GLOB_EXPANSION + 10):
        (repo / "d" / f"f{i}.txt").write_text("x\n", encoding="utf-8")
    reason = _run(repo, "rm -rf d/*.txt", SCOPE)
    assert reason is not None and "cannot see all its targets" in reason


def test_small_glob_removals_keep_exact_behavior(repo: Path) -> None:
    (repo / "d").mkdir()
    (repo / "d" / "a.txt").write_text("x\n", encoding="utf-8")
    assert _run(repo, "rm d/*.txt", SCOPE) is None


# --- R2: unsupported structured syntax is uniformly not read-only --------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "cat .lcb/scope.json $(ls)",
        "cat .lcb/scope.json `ls`",
        "cat .lcb/scope.json <(echo x)",
        "tee .lcb/scope.json <<< x",
    ],
)
def test_unsupported_constructs_are_not_read_only(repo: Path, line: str) -> None:
    assert shell_guard._command_is_read_only(line) is False
    reason = _run(repo, line, SCOPE)
    assert reason is not None, line


def test_supported_reader_with_heredoc_to_dev_null_stays_read_only() -> None:
    # A heredoc on a segment with no file redirect remains a recognized harmless read.
    assert shell_guard._has_unsupported_constructs("cat <<EOF") is False
    assert shell_guard._has_unsupported_constructs("cat x >out.txt <<EOF") is True
    assert shell_guard._has_unsupported_constructs("cat $(x)") is True


# --- R3: ambiguous tokenization never allows on the guarded path ---------------------------------------


def test_ambiguous_quoting_mentioning_state_is_refused(repo: Path) -> None:
    # Unbalanced quote -> shlex ValueError; seg.split() loses the quoting. Refuse under scope/policy.
    # Refused under the existing "names LCB state ... and does more than read it" reason (the
    # read-only classifier fails closed on ambiguous tokenization before the segment loop).
    reason = _run(repo, 'cat ".lcb/scope.json', SCOPE)
    assert reason is not None and "names LCB state" in reason


def test_ambiguous_quoting_without_state_mentions_is_unchanged(repo: Path) -> None:
    assert _run(repo, 'echo "unbalanced', SCOPE) is None


# --- R4: cross-root write targets ----------------------------------------------------------------------


def test_git_c_outside_root_with_write_target_refused(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    reason = _run(repo, f"git -C {outside} status > out.txt", SCOPE)
    assert reason is not None and "escaping repository root" in reason


def test_git_c_inside_root_with_write_target_allowed(repo: Path) -> None:
    (repo / "sub").mkdir()
    assert _run(repo, "git -C sub status > sub/out.txt", SCOPE) is None


def test_git_c_readers_outside_root_unchanged(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    assert _run(repo, f"git -C {outside} status", SCOPE) is None


def test_recursive_copy_destination_above_root_refused(repo: Path, tmp_path: Path) -> None:
    reason = _run(repo, f"cp -r src {tmp_path}/above", SCOPE)
    assert reason is not None and "escaping repository root" in reason


def test_recursive_copy_inside_root_allowed(repo: Path) -> None:
    assert _run(repo, "cp -r src src_copy", SCOPE) is None


# --- F4: release skips seed enumeration on a non-root base --------------------------------------------


def test_valid_project_base_root_vs_non_root(repo: Path, tmp_path: Path) -> None:
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "a"], check=True, capture_output=True)
    root = subprocess.run(
        ["git", "-C", str(repo), "rev-list", "--max-parents=0", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.split()[0]
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    from lib.release import _valid_project_base

    assert _valid_project_base(repo, root, head) is True
    assert _valid_project_base(repo, head, head) is False  # non-root commit as base
    assert _valid_project_base(repo, "", head) is False

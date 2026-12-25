"""Shared pytest fixtures for isolated git repos, worktrees, and clean-HOME CLI execution."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
LCB_ENTRYPOINT = SCRIPTS_DIR / "lcb.py"
SCHEMAS_DIR = REPO_ROOT / "schemas"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


@pytest.fixture(autouse=True)
def _no_ambient_claude_project(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """`hook-claude-*` modes take their repository from `$CLAUDE_PROJECT_DIR` (P1.U3), which a Claude Code session
    exports to everything it runs; tests pass their own when they need one. Acceptance tests get the same from
    `p0_helpers.clean_env`."""
    if "acceptance" not in Path(str(request.node.path)).parts:
        monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)


def ci_step_env(*excluded_prefixes: str) -> dict[str, str]:
    """Bash imports functions and sources BASH_ENV even with --noprofile --norc."""
    return {
        key: value for key, value in os.environ.items()
        if key != "BASH_ENV" and not key.startswith(("BASH_FUNC_", *excluded_prefixes))
    }


def git_run(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run git in an isolated repo directory without ambient GIT_DIR interference."""
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def init_git_repo(
    path: Path,
    *,
    initial_commit: bool = True,
    files: dict[str, str] | None = None,
) -> Path:
    """Create an isolated git repository at ``path`` with optional initial commit."""
    path.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    subprocess.run(
        ["git", "init", "-b", "main", str(path)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    git_run(path, "config", "user.name", "LCB Test")
    git_run(path, "config", "user.email", "lcb-test@example.com")
    git_run(path, "config", "commit.gpgsign", "false")

    if initial_commit:
        seed_files = files if files is not None else {"README.md": "# test repo\n"}
        for rel, content in seed_files.items():
            file_path = path / rel
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")
        git_run(path, "add", "-A")
        git_run(path, "commit", "-m", "chore: initial commit")

    return path.resolve()


@pytest.fixture
def unborn_repo(tmp_path: Path) -> Path:
    """An initialized git repository on unborn `main` with 0 commits."""
    return init_git_repo(tmp_path / "unborn-repo", initial_commit=False)


@pytest.fixture
def temp_repo(tmp_path: Path) -> Path:
    """An isolated git repository on `main` with an initial commit."""
    return init_git_repo(
        tmp_path / "repo",
        initial_commit=True,
        files={"README.md": "# temp repo\n", "src/app.py": "def run():\n    return 1\n"},
    )


@pytest.fixture
def temp_worktree(temp_repo: Path, tmp_path: Path) -> Path:
    """A linked git worktree (`.git` file) branched from ``temp_repo``."""
    wt_path = tmp_path / "wt-feature"
    git_run(temp_repo, "worktree", "add", "-b", "lcb/feature", str(wt_path), "HEAD")
    return wt_path.resolve()


@pytest.fixture
def clean_home(tmp_path: Path) -> Path:
    """An empty temporary HOME directory for clean-room subprocess runs."""
    home = tmp_path / "clean-home"
    home.mkdir(parents=True, exist_ok=True)
    return home


@pytest.fixture
def run_lcb(clean_home: Path) -> Callable[..., subprocess.CompletedProcess[str]]:
    """Run ``scripts/lcb.py`` in a subprocess with an isolated empty HOME."""

    def _runner(
        *args: str,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        stdin: str | None = None,
        clean_env: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        proc_env = os.environ.copy()
        if clean_env:
            for key in list(proc_env.keys()):
                if key.startswith("ANTIGRAVITY_"):
                    proc_env.pop(key, None)
            for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
                proc_env.pop(key, None)
            proc_env["HOME"] = str(clean_home)
            proc_env["XDG_CONFIG_HOME"] = str(clean_home / ".config")
            proc_env["XDG_CACHE_HOME"] = str(clean_home / ".cache")
            proc_env["XDG_DATA_HOME"] = str(clean_home / ".local" / "share")
            proc_env["XDG_STATE_HOME"] = str(clean_home / ".local" / "state")
        if env:
            proc_env.update(env)

        return subprocess.run(
            [sys.executable, str(LCB_ENTRYPOINT), *args],
            cwd=str(cwd) if cwd is not None else None,
            env=proc_env,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    return _runner

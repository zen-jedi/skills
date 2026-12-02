"""Helpers for phase-0 acceptance tests. Frozen: do not edit (see docs/specs/phase-0.md)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

LCB_ROOT = Path(__file__).resolve().parents[3]
LCB = LCB_ROOT / "scripts" / "lcb.py"
PY = sys.executable
PYTEST = [PY, "-m", "pytest"]
PYTEST_CMD = f"{PY} -m pytest -q -p no:cacheprovider tests"

APP = "def f():\n    return 1\n"
APP_TEST = "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n"
BASE_FILES = {
    "README.md": "# fixture\n",
    ".gitignore": "__pycache__/\n.pytest_cache/\n",
    "src/__init__.py": "",
    "src/app.py": APP,
    "tests/test_app.py": APP_TEST,
    "migrations/001.sql": "create table t (id int);\n",
}


def clean_env(home: Path, *, bytecode: bool = False) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_POLICY_REF", "LCB_REQUIRE_SCOPE"):
        env.pop(key, None)
    for key in [k for k in env if k.startswith("CLAUDE_")]:
        env.pop(key, None)
    env["HOME"] = str(home)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    if not bytecode:
        env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        env=clean_env(repo.parent / "home"),
        capture_output=True,
        text=True,
        check=check,
    )


def write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def policy(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": "1.0",
        "verify_commands": [PYTEST],
        "ci_commands": [[*PYTEST, "-q", "-p", "no:cacheprovider", "tests"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": ["tests/test_app.py"],
        "approvers": [],
    }
    data.update(overrides)
    return data


def make_repo(
    tmp_path: Path,
    *,
    with_policy: dict[str, Any] | None = None,
    extra_files: dict[str, str] | None = None,
) -> Path:
    """Create a committed fixture repo; optionally commit `.lcb-policy.json`."""
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.com")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "config", "tag.gpgsign", "false")
    for rel, text in {**BASE_FILES, **(extra_files or {})}.items():
        write(repo, rel, text)
    if with_policy is not None:
        write(repo, ".lcb-policy.json", json.dumps(with_policy, indent=2) + "\n")
    commit_all(repo, "fixture")
    return repo.resolve()


def lcb(repo: Path, *args: str, stdin: str | None = None, bytecode: bool = False) -> tuple[int, dict[str, Any]]:
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), *args],
        check=False,
        cwd=repo,
        env=clean_env(repo.parent / "home", bytecode=bytecode),
        input=stdin,
        capture_output=True,
        text=True,
    )
    try:
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        data = {"_raw_stdout": proc.stdout}
    data.setdefault("_stderr", proc.stderr[-2000:])
    return proc.returncode, data


def hook(repo: Path, tool_name: str, tool_input: dict[str, Any]) -> tuple[str, str]:
    """Run the Claude Code compatible PreToolUse hook. Returns (decision, reason)."""
    payload = json.dumps({"cwd": str(repo), "tool_name": tool_name, "tool_input": tool_input})
    _rc, out = lcb(repo, "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    spec = out.get("hookSpecificOutput", {})
    return spec.get("permissionDecision", "missing"), str(spec.get("permissionDecisionReason", ""))


def write_hook(repo: Path, rel: str) -> tuple[str, str]:
    return hook(repo, "Write", {"file_path": rel, "content": "x\n"})


def bash_hook(repo: Path, command: str) -> tuple[str, str]:
    return hook(repo, "Bash", {"command": command})


def read_scope(repo: Path) -> dict[str, Any]:
    return json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))


def violation_codes(out: dict[str, Any]) -> set[str]:
    return {str(v.get("code")) for v in out.get("violations", [])}

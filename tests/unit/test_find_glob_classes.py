"""Destructive find start points under scope, exercised through the pretool hook."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib.git_ops import head_sha

BRACKET_DIR = "app/users/[id]"
BRACKET_PAGE = f"{BRACKET_DIR}/page.tsx"


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(
        tmp_path / "repo",
        files={
            "README.md": "# r\n",
            "src/app.py": "x = 1\n",
            "app/users/page.tsx": "export default function Page() {\n  return null;\n}\n",
            BRACKET_PAGE: "export default function Page() {\n  return null;\n}\n",
        },
    )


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
        "created_at": "2026-12-17T00:00:00Z",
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
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    spec = out.get("hookSpecificOutput", {})
    return str(spec.get("permissionDecision", "missing")), str(spec.get("permissionDecisionReason", ""))


@pytest.mark.parametrize("point", [
    "app/[^s]*", "app/[^s][^z]*", "app/[^a]ser[^x]", "app/users/[^d]*",
    "app/[^u]*",  # Python already matches users and must not lose this refusal.
    "app/[!s]*", "app/[us]*", "'app/users/[id]'",
])
def test_scoped_find_checks_both_class_readings(tmp_path: Path, point: str) -> None:
    decision, reason = _bash(_repo(tmp_path), f"find {point} -delete")
    assert decision == "deny" and "outside allowed_paths" in reason, reason


@pytest.mark.parametrize("point", ["app/[[:alpha:]]*", "app/[x[:lower:]]*", "app/[![:digit:]]*"])
def test_unsupported_posix_classes_are_explicit(tmp_path: Path, point: str) -> None:
    decision, reason = _bash(_repo(tmp_path), f"find {point} -delete")
    assert decision == "deny" and "POSIX" in reason, reason


@pytest.mark.parametrize("command", [
    "find src/[^s]* -delete",
    "find src/[^s][^x]* -delete",
    "find app/[[]users* -delete",
    "find app/[^s]* -name '*.tsx'",
    "find app/[[:alpha:]]* -print",
    "find app/[xyz]* -delete",
    "find app/[xy:]* -delete",
    "find app/[xy][:a:]* -delete",
])
def test_ordinary_and_read_only_operations_stay_allowed(tmp_path: Path, command: str) -> None:
    decision, reason = _bash(_repo(tmp_path), command)
    assert decision == "allow", reason


def test_without_scope_is_unchanged(tmp_path: Path) -> None:
    decision, reason = _bash(_repo(tmp_path), "find app/[^s]* -delete", scoped=False)
    assert decision == "allow", reason

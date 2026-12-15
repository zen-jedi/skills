"""debt-w12: a bracketed `find` start point is checked as the literal path it names (FOLLOWUPS ~336),
and `_run_rechecked`'s crash path releases a repeated stop (FOLLOWUPS ~333/~337; those tests live in
`tests/unit/test_debt_w11.py`, which debt-w12 updates).

When a glob matches nothing, bash passes the word literally and `find` treats it as a literal path,
so `find 'app/users/[id]' -delete` deletes a literal Next.js bracket directory. Under a scope such a
start point is now checked exactly as a start point without metacharacters; a start point naming no
existing path keeps today's answer (nothing to delete), and policy-only and no-scope modes are
unchanged. The denials run through the pretool hook modes the existing shell-guard tests use, so the
scope lock, the write check and the start-point check all run as on a real harness.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib.git_ops import head_sha

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-m", "pytest"]],
    "ci_commands": [[sys.executable, "-m", "pytest"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}

BRACKET_DIR = "app/users/[id]"
BRACKET_PAGE = f"{BRACKET_DIR}/page.tsx"


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(
        tmp_path / "repo",
        files={
            "README.md": "# r\n",
            "src/app.py": "x = 1\n",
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


def test_bracketed_find_start_point_outside_scope_is_denied(tmp_path: Path) -> None:
    """(a) The quoted form: bash hands `find` the word verbatim, so the literal bracket directory
    (tracked, out of scope) is deleted by the traversal with no scope check on origin/main."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, f"find '{BRACKET_DIR}' -delete")
    assert decision == "deny", reason
    assert "outside allowed_paths" in reason, reason


def test_unquoted_bracketed_find_start_point_outside_scope_is_denied(tmp_path: Path) -> None:
    """(a) The unquoted form: the class `[id]` matches nothing (no `app/users/i` or `app/users/d`
    exists), so bash passes the word literally and `find` walks the literal bracket directory."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, f"find {BRACKET_DIR} -delete")
    assert decision == "deny", reason
    assert "outside allowed_paths" in reason, reason


def test_bracketed_find_start_point_under_scope_is_allowed(tmp_path: Path) -> None:
    """(b) Control: the same bracket directory under `src/` (in scope) is allowed."""
    repo = _repo(tmp_path)
    bracket = repo / "src" / "users" / "[id]"
    bracket.mkdir(parents=True)
    (bracket / "page.tsx").write_text("export default function Page() {\n  return null;\n}\n", encoding="utf-8")
    decision, reason = _bash(repo, "find 'src/users/[id]' -delete")
    assert decision == "allow", reason


def test_matching_glob_start_point_keeps_todays_answer(tmp_path: Path) -> None:
    """(c) Control: a start point whose glob does match keeps today's answer — `src/*` expands to the
    in-scope files, so the traversal over them stays allowed exactly as before."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "find 'src/*' -delete")
    assert decision == "allow", reason


def test_metacharacter_start_point_naming_nothing_keeps_todays_answer(tmp_path: Path) -> None:
    """(c) Control: a metacharacter start point naming no existing path keeps today's answer: there
    is nothing to delete, so no new false block appears (the glob matches nothing and the word names
    no literal path either)."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, "find 'app/users/[missing]' -delete")
    assert decision == "allow", reason


def test_bracketed_find_start_point_without_scope_is_unchanged(tmp_path: Path) -> None:
    """(d) Control: without a scope, the answer is unchanged (the start-point write check is
    scope-only, so the command is allowed with no scope and no policy)."""
    repo = _repo(tmp_path)
    decision, reason = _bash(repo, f"find '{BRACKET_DIR}' -delete", scoped=False)
    assert decision == "allow", reason

"""F7: non-Claude hook modes can receive a trusted absolute project root via `--project-root`.

The root comes only from the host invocation's CLI argument (never the tool payload or the install path);
it flows through `_resolve_hook_repo_and_scope`'s `project_dir` path in every non-Claude handler, exactly as
`$CLAUDE_PROJECT_DIR` does for `hook-claude-*`. Without it the default (payload `cwd`) is unchanged.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from conftest import LCB_ENTRYPOINT, init_git_repo

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-m", "pytest"]],
    "ci_commands": [[sys.executable, "-m", "pytest"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}
FILES = {
    "src/app.py": "x = 1\n",
    "migrations/001.sql": "create table t (id int);\n",
    "tests/test_app.py": "def test_x():\n    assert True\n",
    ".lcb-policy.json": json.dumps(POLICY) + "\n",
}


def _repo(path: Path) -> Path:
    return init_git_repo(path, files=FILES)


def _scope(repo: Path) -> None:
    """An active scope, so the stop modes have a lock to judge the working tree against."""
    from lib.git_ops import head_sha

    data = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**", "tests/**"],
        "locked_test_paths": ["tests/test_app.py"],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": head_sha(repo),
        "verification_cmd": f"{sys.executable} -m pytest -q -p no:cacheprovider tests",
        "created_at": "2026-12-01T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
        "targets": ["src/app.py"],
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


def _lcb(*args: str, stdin: str | None = None, repo: str = ".") -> dict[str, Any]:
    import os
    import subprocess

    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "CLAUDE_PROJECT_DIR"):
        env.pop(key, None)
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", repo, *args],
        cwd=repo,
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=60,
    )
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _decision(out: dict[str, Any]) -> tuple[str, str]:
    spec = out.get("hookSpecificOutput")
    if isinstance(spec, dict):
        return str(spec.get("permissionDecision")), str(spec.get("permissionDecisionReason", ""))
    return str(out.get("decision")), str(out.get("reason", ""))


def test_pretool_uses_the_bound_root_wherever_cwd_sits(tmp_path: Path) -> None:
    """A normal read of a protected file is denied from the bound root, with cwd outside the repo."""
    repo = _repo(tmp_path / "repo")
    outside = tmp_path / "outside"
    outside.mkdir()
    for mode, payload in (
        ("hook-pretool", {"toolCall": {"name": "write_to_file", "args": {"TargetFile": str(repo / "migrations/001.sql")}}}),
        ("hook-zcode-pretool", {"tool_name": "Write", "tool_input": {"file_path": str(repo / "migrations/001.sql")}}),
        ("hook-opencode-pretool", {"tool": "write", "args": {"filePath": str(repo / "migrations/001.sql")}}),
    ):
        out = _lcb(
            "guard", "--mode", mode, "--project-root", str(repo),
            repo=str(repo), stdin=json.dumps({**payload, "cwd": str(outside)}),
        )
        decision, reason = _decision(out)
        assert decision == "deny" and "protected path" in reason, (mode, out)


def test_stop_blocks_on_violations_seen_through_the_bound_root(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    _scope(repo)
    (repo / "migrations" / "001.sql").write_text("drop table t;\n", encoding="utf-8")  # a protected edit
    outside = tmp_path / "outside"
    outside.mkdir()
    for mode, blocked in (("hook-stop", "continue"), ("hook-zcode-stop", "block"), ("hook-opencode-stop", "block")):
        out = _lcb(
            "guard", "--mode", mode, "--project-root", str(repo), "--no-require-verify",
            repo=str(repo), stdin=json.dumps({"cwd": str(outside)}),
        )
        assert out.get("decision") == blocked and "out_of_scope" in out.get("reason", ""), (mode, out)


def test_missing_configured_root_is_a_typed_refusal_without_fallback(tmp_path: Path) -> None:
    """A configured root that does not exist denies in the host's own format; never falls back to cwd/--repo."""
    cwd_repo = _repo(tmp_path / "cwd-repo")  # what a silent fallback would wrongly guard
    gone = tmp_path / "no-such-root"
    for mode in ("hook-pretool", "hook-zcode-pretool", "hook-opencode-pretool"):
        out = _lcb(
            "guard", "--mode", mode, "--project-root", str(gone),
            repo=str(cwd_repo),
            stdin=json.dumps({"cwd": str(cwd_repo), "tool_name": "Write",
                              "tool_input": {"file_path": "migrations/001.sql"}}),
        )
        decision, reason = _decision(out)
        assert decision == "deny", (mode, out)
        # the host-named refusal, in the mode's own output format, with exactly one Next: hint
        assert "--project-root" in reason and "no-such-root" in reason, (mode, reason)
        assert "is not a directory that can hold a repository" in reason, (mode, reason)
        assert reason.count("Next:") == 1, (mode, reason)
    for mode, blocked in (("hook-stop", "continue"), ("hook-zcode-stop", "block"), ("hook-opencode-stop", "block")):
        out = _lcb(
            "guard", "--mode", mode, "--project-root", str(gone), "--no-require-verify",
            repo=str(cwd_repo), stdin=json.dumps({"cwd": str(cwd_repo)}),
        )
        assert out.get("decision") == blocked and "--project-root" in out.get("reason", ""), (mode, out)


def test_a_root_below_an_lcb_root_fails_closed_like_claude(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    sub = repo / "src" / "nested"
    sub.mkdir(parents=True)
    for mode in ("hook-pretool", "hook-zcode-pretool", "hook-opencode-pretool"):
        out = _lcb(
            "guard", "--mode", mode, "--project-root", str(sub),
            repo=str(repo),
            stdin=json.dumps({"cwd": str(sub), "tool_name": "Write",
                              "tool_input": {"file_path": str(repo / "src/app.py")}}),
        )
        decision, reason = _decision(out)
        assert decision == "deny" and str(repo.resolve()) in reason, (mode, out)


def test_without_project_root_the_default_cwd_behavior_is_unchanged(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    outside = tmp_path / "outside"
    outside.mkdir()
    # outside every repository and no binding: the hook stays out of the way (frozen default).
    out = _lcb(
        "guard", "--mode", "hook-opencode-pretool",
        repo=str(repo),
        stdin=json.dumps({"cwd": str(outside), "tool": "write", "args": {"filePath": str(repo / "migrations/001.sql")}}),
    )
    assert out.get("decision") == "allow", out
    # and inside the repo the payload cwd still works, with no argument at all.
    out = _lcb(
        "guard", "--mode", "hook-opencode-pretool",
        repo=str(repo),
        stdin=json.dumps({"cwd": str(repo), "tool": "write", "args": {"filePath": "migrations/001.sql"}}),
    )
    decision, reason = _decision(out)
    assert decision == "deny" and "protected path" in reason, out


def test_claude_modes_ignore_project_root_and_keep_env_var(tmp_path: Path) -> None:
    import os
    import subprocess

    repo = _repo(tmp_path / "repo")
    other = _repo(tmp_path / "other")
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(repo)
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(other), "guard", "--mode", "hook-claude-pretool",
         "--project-root", str(other)],
        cwd=repo, input=json.dumps({"cwd": str(other), "tool_name": "Write",
                                    "tool_input": {"file_path": str(repo / "migrations/001.sql")}}),
        capture_output=True, text=True, env=env, check=False, timeout=60,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    assert spec.get("permissionDecision") == "deny" and "protected path" in spec["permissionDecisionReason"], out

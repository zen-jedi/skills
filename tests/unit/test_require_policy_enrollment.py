"""F8: trusted operators can enroll their bound project-root hook invocation in mandatory committed policy.

`guard --require-policy` (with `--project-root`, or the payload `cwd` default) comes only from the trusted
host invocation's CLI: a subject hook payload or an environment variable under its control cannot select or
cancel it. Without the flag the policy-optional default is unchanged (frozen behavior).
"""

from __future__ import annotations

import json
import os
import subprocess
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
}


def _repo(path: Path, *, files: dict[str, str]) -> Path:
    return init_git_repo(path, files=files)


def _lcb(*args: str, stdin: str | None = None, repo: str = ".") -> dict[str, Any]:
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


PRETOOL_MODES = (
    ("hook-pretool", {"toolCall": {"name": "read_file", "args": {"path": "src/app.py"}}}),
    ("hook-zcode-pretool", {"tool_name": "Read", "tool_input": {"file_path": "src/app.py"}}),
    ("hook-opencode-pretool", {"tool": "read", "args": {"path": "src/app.py"}}),
)
STOP_MODES = (("hook-stop", "continue"), ("hook-zcode-stop", "block"), ("hook-opencode-stop", "block"))


def test_no_policy_default_is_unchanged_without_the_flag(tmp_path: Path) -> None:
    """Frozen default: no scope, no committed policy, no flag — a benign read passes through."""
    repo = _repo(tmp_path / "repo", files=FILES)
    for mode, payload in PRETOOL_MODES:
        out = _lcb("guard", "--mode", mode, "--project-root", str(repo), repo=str(repo),
                   stdin=json.dumps({**payload, "cwd": str(repo)}))
        decision, reason = _decision(out)
        assert decision == "allow", (mode, out)
    for mode, _blocked in STOP_MODES:
        out = _lcb("guard", "--mode", mode, "--project-root", str(repo), "--no-require-verify",
                   repo=str(repo), stdin=json.dumps({"cwd": str(repo)}))
        assert out.get("decision") in ("allow", None) and not out.get("reason"), (mode, out)  # {} is zcode's allow


def test_enrolled_no_committed_policy_denies_every_pretool_and_blocks_stop(tmp_path: Path) -> None:
    """Enrollment with no committed policy: typed `missing_policy` refusal in each host's native ABI."""
    repo = _repo(tmp_path / "repo", files=FILES)  # no .lcb-policy.json anywhere
    outside = tmp_path / "outside"
    outside.mkdir()
    for mode, payload in PRETOOL_MODES:
        out = _lcb("guard", "--mode", mode, "--require-policy", "--project-root", str(repo),
                   repo=str(repo), stdin=json.dumps({**payload, "cwd": str(outside)}))
        decision, reason = _decision(out)
        assert decision == "deny", (mode, out)
        assert "require-policy" in reason and "no `.lcb-policy.json` is committed" in reason, (mode, reason)
        assert reason.count("Next:") == 1, (mode, reason)
    for mode, blocked in STOP_MODES:
        out = _lcb("guard", "--mode", mode, "--require-policy", "--project-root", str(repo),
                   "--no-require-verify", repo=str(repo), stdin=json.dumps({"cwd": str(outside)}))
        assert out.get("decision") == blocked, (mode, out)
        assert "require-policy" in out.get("reason", ""), (mode, out)


def test_enrolled_valid_committed_policy_passes_benign_read(tmp_path: Path) -> None:
    """Enrollment with a valid committed policy: a benign read of an unprotected file is allowed."""
    repo = _repo(tmp_path / "repo", files={**FILES, ".lcb-policy.json": json.dumps(POLICY) + "\n"})
    for mode, payload in PRETOOL_MODES:
        out = _lcb("guard", "--mode", mode, "--require-policy", "--project-root", str(repo),
                   repo=str(repo), stdin=json.dumps({**payload, "cwd": str(repo)}))
        decision, _ = _decision(out)
        assert decision == "allow", (mode, out)


def test_enrolled_malformed_committed_policy_is_a_typed_refusal(tmp_path: Path) -> None:
    """A malformed committed policy under enrollment: typed `invalid_policy` refusal, not pass-through."""
    repo = _repo(tmp_path / "repo", files={**FILES, ".lcb-policy.json": "{not json\n"})
    for mode, payload in PRETOOL_MODES:
        out = _lcb("guard", "--mode", mode, "--require-policy", "--project-root", str(repo),
                   repo=str(repo), stdin=json.dumps({**payload, "cwd": str(repo)}))
        decision, reason = _decision(out)
        assert decision == "deny", (mode, out)
        assert "Invalid .lcb-policy.json" in reason, (mode, reason)
    for mode, blocked in STOP_MODES:
        out = _lcb("guard", "--mode", mode, "--require-policy", "--project-root", str(repo),
                   "--no-require-verify", repo=str(repo), stdin=json.dumps({"cwd": str(repo)}))
        assert out.get("decision") == blocked, (mode, out)
        assert "Invalid .lcb-policy.json" in out.get("reason", ""), (mode, out)


def test_enrolled_uncommitted_policy_only_is_refused(tmp_path: Path) -> None:
    """An uncommitted working-tree policy does not satisfy enrollment (no fallback off `HEAD`)."""
    repo = _repo(tmp_path / "repo", files=FILES)  # policy committed nowhere
    (repo / ".lcb-policy.json").write_text(json.dumps(POLICY) + "\n", encoding="utf-8")  # untracked only
    for mode, payload in PRETOOL_MODES:
        out = _lcb("guard", "--mode", mode, "--require-policy", "--project-root", str(repo),
                   repo=str(repo), stdin=json.dumps({**payload, "cwd": str(repo)}))
        decision, reason = _decision(out)
        assert decision == "deny" and "no `.lcb-policy.json` is committed" in reason, (mode, reason)
    for mode, blocked in STOP_MODES:
        out = _lcb("guard", "--mode", mode, "--require-policy", "--project-root", str(repo),
                   "--no-require-verify", repo=str(repo), stdin=json.dumps({"cwd": str(repo)}))
        assert out.get("decision") == blocked, (mode, out)


def test_payload_and_environment_cannot_cancel_enrollment(tmp_path: Path) -> None:
    """Payload fields and env vars the subject controls cannot turn the enrollment off; a benign read still denies."""
    repo = _repo(tmp_path / "repo", files=FILES)
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "CLAUDE_PROJECT_DIR"):
        env.pop(key, None)
    env["LCB_REQUIRE_POLICY"] = "0"  # an environment the subject controls: must not cancel the CLI flag
    payload = {"cwd": str(repo), "tool_name": "Read", "tool_input": {"file_path": "src/app.py"},
               "require_policy": False, "requirePolicy": False}  # payload fields cannot cancel it either
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool",
         "--require-policy", "--project-root", str(repo)],
        cwd=repo, input=json.dumps(payload), capture_output=True, text=True, env=env, check=False, timeout=60,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    assert spec.get("permissionDecision") == "deny", out
    assert "no `.lcb-policy.json` is committed" in spec.get("permissionDecisionReason", ""), out


def test_claude_modes_share_the_enrollment(tmp_path: Path) -> None:
    """`hook-claude-*` take the repository from `$CLAUDE_PROJECT_DIR` and honor `--require-policy` there."""
    repo = _repo(tmp_path / "repo", files=FILES)
    other = _repo(tmp_path / "other", files=FILES)
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    env["CLAUDE_PROJECT_DIR"] = str(repo)
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(other), "guard", "--mode", "hook-claude-pretool",
         "--require-policy"],
        cwd=repo, input=json.dumps({"cwd": str(repo), "tool_name": "Read",
                                    "tool_input": {"file_path": "src/app.py"}}),
        capture_output=True, text=True, env=env, check=False, timeout=60,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    spec = out.get("hookSpecificOutput", {})
    assert spec.get("permissionDecision") == "deny", out
    assert "no `.lcb-policy.json` is committed" in spec.get("permissionDecisionReason", ""), out


def test_this_file_collects_expected_count() -> None:
    """Pins this file's own collected total (repo convention)."""
    import subprocess

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "tests/unit/" + Path(__file__).name],
        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=120, check=False,
    )
    assert "8 tests collected" in proc.stdout or "8 tests selected" in proc.stdout, proc.stdout

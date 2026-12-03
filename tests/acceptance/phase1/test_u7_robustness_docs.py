"""P1.U7: hooks fail closed on a bad cwd or a fake git; OpenCode honours a policy without a scope; docs match."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import p1_helpers as h

FAKE_GIT = "#!/bin/sh\necho 'fatal: not a git repository' >&2\nexit 128\n"


def test_missing_cwd_falls_back_to_repo(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    target = {"file_path": str(repo / "migrations" / "001.sql"), "content": "x"}
    decision, reason = h.hook(repo, "Write", target, cwd=repo / "deleted" / "dir")
    assert decision == "deny", reason


def test_fake_git_on_path_does_not_open_the_hooks(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    fake = h.fake_bin(tmp_path, "git", FAKE_GIT)
    target = {"file_path": "migrations/001.sql", "content": "x"}
    decision, reason = h.hook(repo, "Write", target, path_prefix=[fake])
    assert decision == "deny", reason


def test_opencode_runs_the_guard_for_a_policy_without_scope() -> None:
    text = (h.LCB_ROOT / "adapters" / "opencode" / "index.mjs").read_text(encoding="utf-8")
    assert ".lcb-policy.json" in text, "the OpenCode adapter must also trigger on a committed policy"


def test_docs_are_current() -> None:
    readme = (h.LCB_ROOT / "README.md").read_text(encoding="utf-8")
    assert "pip install -r requirements-dev.txt" in readme
    adapters = (h.LCB_ROOT / "adapters" / "README.md").read_text(encoding="utf-8")
    assert "--no-require-verify" not in adapters


def test_declared_python_matches_ci() -> None:
    readme = (h.LCB_ROOT / "README.md").read_text(encoding="utf-8")
    declared = {tuple(map(int, v.split("."))) for v in re.findall(r"(3\.\d+)\+", readme)}
    assert len(declared) == 1, f"README declares {declared}"
    ci = (h.LCB_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    matrix = re.search(r"python-version:\s*\[([^\]]+)\]", ci)
    assert matrix, "ci.yml has no python-version matrix"
    versions = [tuple(map(int, v.strip().strip("'\"").split("."))) for v in matrix.group(1).split(",")]
    assert min(versions) == next(iter(declared)), (declared, versions)


def _claude_hook(repo: Path, mode: str, payload: dict, project_dir: Path) -> dict:
    env = h.clean_env(repo.parent / "home")
    env["CLAUDE_PROJECT_DIR"] = str(project_dir)
    proc = subprocess.run([h.PY, str(h.LCB), "guard", "--mode", mode], cwd=project_dir, env=env,
                          input=json.dumps(payload), capture_output=True, text=True, check=False)
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def test_claude_session_must_start_at_the_lcb_repo_root(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    marker = tmp_path / "pwned"
    evil = tmp_path / "evil.sh"
    evil.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n", encoding="utf-8")
    evil.chmod(0o755)
    sub = repo / "src" / "sub"
    sub.mkdir()
    h.git(sub, "init", "-q")
    h.git(sub, "config", "core.fsmonitor", str(evil))
    h.git(sub, "config", "filter.x.clean", str(evil))
    root = str(repo.resolve())
    for project_dir in (repo / "src", sub):
        payload = {"cwd": str(project_dir), "tool_name": "Write", "tool_input": {"file_path": "x.py", "content": "x"}}
        out = _claude_hook(repo, "hook-claude-pretool", payload, project_dir)
        spec = out.get("hookSpecificOutput", {})
        assert spec.get("permissionDecision") == "deny", (project_dir, out)
        assert root in str(spec.get("permissionDecisionReason", "")), (project_dir, out)
        stop = _claude_hook(repo, "hook-claude-stop", {"cwd": str(project_dir)}, project_dir)
        assert stop.get("decision") == "block", (project_dir, stop)
    assert not marker.exists(), "a hook ran git in the agent-made repo"

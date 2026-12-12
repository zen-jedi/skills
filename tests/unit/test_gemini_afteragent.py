"""Unit tests for the Gemini CLI AfterAgent stop ABI (`guard --mode hook-gemini-stop`).

Gemini CLI 0.47.0 `AfterAgent` contract (bundle `docs/hooks/reference.md`): exit 0 + JSON stdout
accepts the response (no objection is `{}`); `decision: "deny"` + `reason` (or exit 2 with the
reason on stderr) rejects the response and forces a retry. The tests drive the real entrypoint
`scripts/lcb.py` with realistic harmless payloads: a clean tree under an active scope (accept),
an out-of-scope edit (retry with a `Next:` hint), and `stop_hook_active` (still a deny, no loop).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from conftest import LCB_ENTRYPOINT, git_run, init_git_repo
from lib.git_ops import head_sha

FILES = {
    "README.md": "# r\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    ".gitignore": "__pycache__/\n.pytest_cache/\n",
}

STOP_PAYLOAD = {
    "session_id": "gemini-session-1",
    "transcript_path": "/tmp/nonexistent-transcript.json",
    "hook_event_name": "AfterAgent",
    "timestamp": "2026-12-12T00:00:00Z",
    "cwd": None,  # set per repo
    "prompt": "Please fix the bug in src/app.py.",
    "prompt_response": "I fixed the bug by editing src/app.py.",
    "stop_hook_active": False,
}


def _repo(tmp_path: Path) -> Path:
    return init_git_repo(tmp_path / "repo", files=FILES)


def _scope(repo: Path) -> None:
    base = head_sha(repo)
    data = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**", "tests/**"],
        "locked_test_paths": ["tests/test_app.py"],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": base,
        "verification_cmd": f"{sys.executable} -m pytest -q -p no:cacheprovider tests",
        "created_at": "2026-12-01T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
        "targets": ["src/app.py"],
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(data) + "\n", encoding="utf-8")


def _env() -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE"):
        env.pop(key, None)
    return env


def _stop(repo: Path, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    body = {**STOP_PAYLOAD, "cwd": str(repo), **(payload or {})}
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "guard",
         "--mode", "hook-gemini-stop", "--no-require-verify"],
        cwd=repo, input=json.dumps(body), capture_output=True, text=True, env=_env(), check=False,
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)  # hook modes never fail the harness
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return {"decision": out.get("decision"), "reason": out.get("reason", "")}


def test_clean_tree_accepts_the_response(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    assert _stop(repo) == {"decision": None, "reason": ""}  # `{}`: no objection


def test_out_of_scope_edit_forces_a_retry(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / "README.md").write_text("# changed out of scope\n", encoding="utf-8")
    answer = _stop(repo)
    assert answer["decision"] == "deny", answer
    assert "out_of_scope" in answer["reason"] or "out of scope" in answer["reason"], answer
    assert "Next:" in answer["reason"], answer


def test_repeated_stop_still_denies(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    (repo / "README.md").write_text("# changed out of scope\n", encoding="utf-8")
    answer = _stop(repo, {"stop_hook_active": True})
    assert answer["decision"] == "deny" and "Next:" in answer["reason"], answer


def test_no_scope_is_no_objection(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    assert _stop(repo) == {"decision": None, "reason": ""}


def test_malformed_payload_denies_with_next_hint(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _scope(repo)
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "guard",
         "--mode", "hook-gemini-stop", "--no-require-verify"],
        cwd=repo, input="{not json", capture_output=True, text=True, env=_env(), check=False,
    )
    assert proc.returncode == 0
    out = json.loads(proc.stdout)
    assert out["decision"] == "deny" and "Next:" in out["reason"], out

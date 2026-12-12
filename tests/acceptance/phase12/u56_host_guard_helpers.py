"""Shared fixture helpers for the split Phase 12 host-guard acceptance files.

Moved verbatim from the former combined U5/U6 file when it was split into the per-unit
files the CI `Test` step and the Stop hook resolve (both glob `test_u<unit>_*.py` per
ticked unit, so a combined `test_u5_u6_...` file cannot match the ticked P12.U5/P12.U6).
These are the real fixtures only (synthetic repo, scope, hook payload, subprocess runner
of the public `guard` CLI under a disposable HOME); no assertion was added, removed or
weakened, and no behavior moved into them.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from p12_helpers import LCB, PY, clean_env

FILES = {
    "README.md": "# r\n",
    "src/app.py": "x = 1\n",
    "migrations/001.sql": "create table t (id int);\n",
    "tests/test_app.py": "def test_x():\n    assert True\n",
}
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [],
    "ci_commands": [],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}


def _hook_payload(repo: Path, tool: str, args: dict) -> str:
    return json.dumps({"cwd": str(repo), "toolCall": {"name": tool, "args": args}})


def _write_scope(repo: Path, allowed: list[str], locked: list[str], cap: int = 10) -> None:
    import sys as _sys

    scope = {
        "schema_version": "1.0",
        "base_ref": "HEAD",
        "lane": "wave",
        "allowed_paths": allowed,
        "locked_test_paths": locked,
        "max_nontest_files": cap,
        "verification_cmd": _sys.executable + " -c pass",
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope), encoding="utf-8")


def _guard_hook(repo: Path, *args: object, payload: str | None = None, rc: int | None = None,
                home: Path | None = None):
    """Run the guard hook mode with a payload on stdin (the real hook contract)."""
    proc_payload = payload if payload is not None else _hook_payload(
        repo, "write_file", {"Path": "src/app.py"})
    home = home or repo.parent / ".p12-hook-home"
    env = clean_env(home)
    env.pop("CLAUDE_PROJECT_DIR", None)
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-pretool", *map(str, args)],
        input=proc_payload, env=env, cwd=str(repo), capture_output=True, text=True, timeout=240,
        check=False,
    )
    payload_json = {}
    for line in reversed(proc.stdout.strip().splitlines()):
        try:
            payload_json = json.loads(line)
            break
        except ValueError:
            continue
    if rc is not None and proc.returncode != rc:
        raise AssertionError(
            f"guard hook exited {proc.returncode}, expected {rc}: {payload_json} {proc.stderr!r}"
        )
    return proc.returncode, payload_json



"""P2.U3: only the sandbox's /dev/null placeholders leave the tree hash; any other special file fails closed."""

from __future__ import annotations

import json
import os
from pathlib import Path

import p2_helpers as h
import pytest


def _scoped(tmp_path: Path) -> Path:
    if not h.namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces to imitate the sandbox")
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    return repo


@pytest.mark.parametrize("source", ["null", "zero", "fifo"])
def test_only_dev_null_binds_are_left_out(tmp_path: Path, source: str) -> None:
    repo = _scoped(tmp_path)
    target = repo / "data.txt"
    target.touch()
    if source == "fifo":
        src = tmp_path / "fifo"
        os.mkfifo(src)
    else:
        src = Path(f"/dev/{source}")
    proc = h.in_namespace({target: str(src)}, h.PY, str(h.LCB), "--repo", str(repo), "guard", "--mode", "cli",
                          cwd=repo, env=h.clean_env(tmp_path / "home"))
    out = json.loads(proc.stdout) if proc.stdout.strip() else {"_stderr": proc.stderr}
    if source == "null":
        assert proc.returncode == 0, out
        return
    assert proc.returncode == 3, out
    assert out.get("code") == "unstorable_path", out
    assert "data.txt" in out.get("details", {}).get("paths", []), out


def test_guard_and_stop_refuse_a_bound_special_file(tmp_path: Path) -> None:
    repo = _scoped(tmp_path)
    target = repo / "data.txt"
    target.touch()
    env = h.clean_env(tmp_path / "home")
    proc = h.in_namespace({target: "/dev/zero"}, h.PY, str(h.LCB), "--repo", str(repo), "guard", "--mode", "cli",
                          cwd=repo, env=env)
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "unstorable_path" in proc.stdout, proc.stdout

    payload = json.dumps({"cwd": str(repo)})
    proc = h.in_namespace({target: "/dev/zero"}, h.PY, str(h.LCB), "--repo", str(repo), "guard", "--mode",
                          "hook-claude-stop", cwd=repo, env=env, stdin=payload)
    stopped = json.loads(proc.stdout) if proc.stdout.strip() else {"_stderr": proc.stderr}
    assert stopped.get("decision") == "block" and "unstorable_path" in str(stopped.get("reason", "")), stopped

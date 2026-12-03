"""P2.U3: only the sandbox's /dev/null placeholders leave the tree hash; any other special file fails closed."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import p2_helpers as h
import pytest

MARKER_CONFTEST = "open({marker!r}, 'w').close()\n"


def _verify_cmd(repo: Path) -> list[str]:
    return [h.PY, str(h.LCB), "--repo", str(repo), "verify", "--", *h.PYTEST_CMD.split()]


def _refused(rc: int, out: dict, rel: str) -> None:
    assert rc == 3, out
    assert out.get("code") == "unstorable_path", out
    assert rel in out.get("details", {}).get("paths", []), out


def test_a_fifo_git_never_lists_still_stops_verify(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    marker = tmp_path / "ran"
    h.write(repo, "tests/conftest.py", MARKER_CONFTEST.format(marker=str(marker)))
    os.mkfifo(repo / "src" / "pipe.txt")
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    _refused(rc, out, "src/pipe.txt")
    assert not marker.exists(), "verify ran its command next to an unstorable path"
    assert not (repo / ".lcb" / "verify_receipt.json").exists()


def test_an_existing_receipt_is_left_as_it_was(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    assert rc == 0, out
    receipt = repo / ".lcb" / "verify_receipt.json"
    before = receipt.read_bytes()
    os.mkfifo(repo / "src" / "pipe.txt")
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    _refused(rc, out, "src/pipe.txt")
    assert receipt.read_bytes() == before


def test_a_socket_stops_verify(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    path = repo / "src" / "s.sock"
    if len(os.fsencode(path)) > 100:
        pytest.skip("AF_UNIX path too long on this host")
    sock = socket.socket(socket.AF_UNIX)
    try:
        sock.bind(str(path))
        rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    finally:
        sock.close()
    _refused(rc, out, "src/s.sock")


def test_an_ignored_fifo_is_not_an_input(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    (repo / "__pycache__").mkdir()
    os.mkfifo(repo / "__pycache__" / "pipe")  # `__pycache__/` is in the fixture's .gitignore
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    assert rc == 0, out


@pytest.mark.parametrize("source", ["null", "zero", "fifo"])
def test_only_dev_null_binds_are_left_out(tmp_path: Path, source: str) -> None:
    if not h.namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces to imitate the sandbox")
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    target = repo / "data.txt"
    target.touch()
    if source == "fifo":
        src = tmp_path / "fifo"
        os.mkfifo(src)
    else:
        src = Path(f"/dev/{source}")
    env = h.clean_env(tmp_path / "home")
    proc = h.in_namespace({target: str(src)}, *_verify_cmd(repo), cwd=repo, env=env)
    out = json.loads(proc.stdout) if proc.stdout.strip() else {"_stderr": proc.stderr}
    if source == "null":
        assert proc.returncode == 0, out
        return
    _refused(proc.returncode, out, "data.txt")
    assert not (repo / ".lcb" / "verify_receipt.json").exists()


def test_guard_and_stop_refuse_a_bound_special_file(tmp_path: Path) -> None:
    if not h.namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces to imitate the sandbox")
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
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

"""Helpers for phase-1 acceptance tests. Frozen: do not edit (see docs/specs/phase-1.md)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase0"))

from p0_helpers import (  # noqa: E402
    LCB,
    LCB_ROOT,
    PY,
    PYTEST,
    PYTEST_CMD,
    clean_env,
    commit_all,
    git,
    make_repo,
    policy,
    read_scope,
    violation_codes,
    write,
)

__all__ = [
    "LCB",
    "LCB_ROOT",
    "PY",
    "PYTEST",
    "PYTEST_CMD",
    "clean_env",
    "commit_all",
    "fake_bin",
    "git",
    "hook",
    "keypair",
    "lcb",
    "lcb_at",
    "make_repo",
    "policy",
    "read_receipt",
    "read_scope",
    "sign_tag",
    "stop_hook",
    "violation_codes",
    "write",
]


def lcb(
    repo: Path,
    *args: str,
    stdin: str | None = None,
    path_prefix: list[Path] | None = None,
    bytecode: bool = False,
) -> tuple[int, dict[str, Any]]:
    env = clean_env(repo.parent / "home", bytecode=bytecode)
    if path_prefix:
        env["PATH"] = os.pathsep.join([*(str(p) for p in path_prefix), env.get("PATH", "")])
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), *args],
        check=False,
        cwd=repo,
        env=env,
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


def lcb_at(lcb_py: Path, repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    """Run a specific copy of lcb.py against `repo`."""
    proc = subprocess.run(
        [PY, str(lcb_py), "--repo", str(repo), *args],
        check=False, cwd=repo, env=clean_env(repo.parent / "home"), capture_output=True, text=True,
    )
    try:
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        data = {"_raw_stdout": proc.stdout}
    data.setdefault("_stderr", proc.stderr[-2000:])
    return proc.returncode, data


def hook(
    repo: Path,
    tool_name: str,
    tool_input: dict[str, Any],
    *,
    mode: str = "hook-claude-pretool",
    cwd: Path | None = None,
    path_prefix: list[Path] | None = None,
) -> tuple[str, str]:
    payload = json.dumps({"cwd": str(cwd or repo), "tool_name": tool_name, "tool_input": tool_input})
    _rc, out = lcb(repo, "guard", "--mode", mode, stdin=payload, path_prefix=path_prefix)
    spec = out.get("hookSpecificOutput", {})
    return spec.get("permissionDecision", "missing"), str(spec.get("permissionDecisionReason", ""))


def stop_hook(repo: Path, *, mode: str = "hook-claude-stop") -> dict[str, Any]:
    _rc, out = lcb(repo, "guard", "--mode", mode, stdin=json.dumps({"cwd": str(repo)}))
    out.pop("_stderr", None)
    return out


def read_receipt(repo: Path) -> dict[str, Any]:
    path = repo / ".lcb" / "verify_receipt.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def fake_bin(tmp_path: Path, name: str, script: str) -> Path:
    """Write an executable `name` into a fresh directory and return that directory."""
    bin_dir = tmp_path / f"fakebin_{name}"
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe = bin_dir / name
    exe.write_text(script, encoding="utf-8")
    exe.chmod(0o755)
    return bin_dir


def keypair(tmp_path: Path, name: str) -> Path:
    keygen = shutil.which("ssh-keygen")
    if keygen is None:
        raise AssertionError("ssh-keygen is required (install openssh-client)")
    key = tmp_path / f"{name}_key"
    subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True)
    return key


def sign_tag(repo: Path, key: Path, tag: str, message: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}.pub",
         "tag", "-s", "-m", message, tag],
        env=clean_env(repo.parent / "home"), check=True, capture_output=True, text=True,
    )

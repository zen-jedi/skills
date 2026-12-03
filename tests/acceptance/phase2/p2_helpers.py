"""Helpers for phase-2 acceptance tests. Frozen: do not edit (see docs/specs/phase-2.md)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))

from p1_helpers import (  # noqa: E402
    LCB,
    LCB_ROOT,
    PY,
    PYTEST,
    PYTEST_CMD,
    clean_env,
    commit_all,
    fake_bin,
    git,
    hook,
    lcb,
    make_repo,
    policy,
    read_receipt,
    read_scope,
    stop_hook,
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
    "deny_rules",
    "fake_bin",
    "git",
    "hook",
    "in_namespace",
    "lcb",
    "make_repo",
    "namespaces_work",
    "policy",
    "profile",
    "read_receipt",
    "read_scope",
    "stop_hook",
    "violation_codes",
    "write",
]


def profile(repo: Path) -> tuple[int, dict[str, Any]]:
    return lcb(repo, "sandbox-profile", "--harness", "claude")


def deny_rules(out: dict[str, Any]) -> list[str]:
    return list(out["settings"]["permissions"]["deny"])


def in_namespace(
    binds: dict[Path, str], *cmd: str, cwd: Path, env: dict[str, str], stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run cmd in a private user+mount namespace with each `source` bound over its path (the path must exist),
    as the Linux sandbox binds /dev/null over a denied path that does not exist."""
    mounts = " && ".join(f'mount --bind "{src}" "{dst}"' for dst, src in binds.items())
    script = f"{mounts} && exec \"$@\"" if mounts else 'exec "$@"'
    return subprocess.run(["unshare", "-rm", "sh", "-c", script, "sh", *cmd],
                          cwd=cwd, env=env, input=stdin, capture_output=True, text=True, check=False)


def namespaces_work(tmp_path: Path) -> bool:
    """Whether unprivileged user and mount namespaces are available to imitate the sandbox."""
    if shutil.which("unshare") is None:
        return False
    probe = tmp_path / "ns-probe"
    probe.touch()
    try:
        return in_namespace({probe: os.devnull}, "true", cwd=tmp_path, env=clean_env(tmp_path)).returncode == 0
    finally:
        probe.unlink()

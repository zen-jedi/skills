"""Shared helpers for the Phase 12 acceptance files (`tests/acceptance/phase12/`).

Every subprocess these helpers start gets a disposable ``HOME``,
``GIT_CONFIG_NOSYSTEM=1`` and no ambient ``GIT_*`` / ``CLAUDE_*`` / ``LCB_*``
variables, so a Claude Code session (which exports ``CLAUDE_PROJECT_DIR``)
or a developer's git config cannot change what a test observes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
LCB = ROOT / "scripts" / "lcb.py"
PY = sys.executable

_DROP_PREFIXES = ("GIT_", "BASH_FUNC_", "CLAUDE_", "LCB_", "ANTIGRAVITY_", "OPENCODE_", "PYTEST_")


def clean_env(home: Path, **extra: str) -> dict[str, str]:
    """Return an isolated environment rooted at ``home`` (created if missing)."""
    home.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(_DROP_PREFIXES)}
    env.update(
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_CACHE_HOME=str(home / ".cache"),
        XDG_DATA_HOME=str(home / ".local" / "share"),
        XDG_STATE_HOME=str(home / ".local" / "state"),
        GIT_CONFIG_NOSYSTEM="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.update(extra)
    return env


def git(repo: Path, *args: str, check: bool = True) -> str:
    """Run git in ``repo`` (a fixture identity, never the host's or the ambient config)."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=p12@example.invalid",
         "-c", "user.name=P12 Test", *args],
        env=clean_env(repo.parent / ".p12-home"),
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode:
        raise AssertionError(f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr}")
    return proc.stdout.strip()


def write(repo: Path, rel: str, text: str) -> Path:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def new_repo(path: Path, files: dict[str, str] | None = None) -> Path:
    """A standalone repo on ``main`` with one commit holding ``files``."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "P12 Test")
    git(path, "config", "user.email", "p12@example.invalid")
    git(path, "config", "commit.gpgsign", "false")
    git(path, "config", "tag.gpgsign", "false")
    for rel, text in (files or {"README.md": "# fixture\n"}).items():
        write(path, rel, text)
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "initial")
    return path.resolve()


def lcb(
    repo: Path,
    *args: object,
    rc: int | None = None,
    home: Path | None = None,
    timeout: int = 240,
) -> tuple[int, dict[str, Any]]:
    """Run ``lcb.py --repo <repo> <args>`` and return ``(exit code, parsed JSON stdout)``."""
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), *map(str, args)],
        cwd=repo,
        env=clean_env(home or (repo.parent / ".p12-home")),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    try:
        # one machine-readable JSON result: the CLI's final stdout object (any
        # preceding report line ends with a newline and is not the result)
        payload = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
    except ValueError as exc:
        raise AssertionError(
            f"non-JSON stdout (rc={proc.returncode}): {proc.stdout!r} {proc.stderr!r}"
        ) from exc
    if rc is not None and proc.returncode != rc:
        raise AssertionError(
            f"lcb {' '.join(map(str, args))} exited {proc.returncode}, expected {rc}: {payload}"
        )
    return proc.returncode, payload

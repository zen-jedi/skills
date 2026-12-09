"""Shared helpers for the Phase 11 acceptance files (`tests/acceptance/phase11/` once frozen).

Every subprocess these helpers start gets a disposable `HOME`, `GIT_CONFIG_NOSYSTEM=1`, no ambient `GIT_*`
variables and no `CLAUDE_*` / `LCB_*` variables, so a Claude Code session (which exports
`CLAUDE_PROJECT_DIR`) or a developer's git config cannot change what a test observes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
LCB = ROOT / "scripts" / "lcb.py"
PY = sys.executable

_DROP_PREFIXES = ("GIT_", "BASH_FUNC_", "CLAUDE_", "LCB_", "ANTIGRAVITY_", "OPENCODE_", "PYTEST_")


def clean_env(home: Path, **extra: str) -> dict[str, str]:
    """Return an isolated environment rooted at `home` (created if missing)."""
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


def git(repo: Path, *args: str, check: bool = True, env: dict[str, str] | None = None) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        env=env or clean_env(repo.parent / ".p11-home"),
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


def commit(repo: Path, message: str = "change") -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def new_repo(path: Path, files: dict[str, str] | None = None) -> Path:
    """A standalone repo on `main` with one commit holding `files` (default: a README)."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "P11 Test")
    git(path, "config", "user.email", "p11@example.invalid")
    git(path, "config", "commit.gpgsign", "false")
    git(path, "config", "tag.gpgsign", "false")
    for rel, text in (files or {"README.md": "# fixture\n"}).items():
        write(path, rel, text)
    commit(path, "initial")
    return path.resolve()


def lcb(
    repo: Path,
    *args: object,
    rc: int | None = None,
    home: Path | None = None,
    stdin: str | None = None,
    lcb_path: Path = LCB,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 240,
) -> tuple[int, dict[str, Any]]:
    """Run `lcb.py --repo <repo> <args>` and return `(exit code, parsed JSON stdout)`."""
    run_env = env or clean_env(home or (repo.parent / ".p11-home"))
    proc = subprocess.run(
        [PY, str(lcb_path), "--repo", str(repo), *map(str, args)],
        cwd=cwd or repo,
        env=run_env,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    try:
        out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except ValueError as exc:
        raise AssertionError(f"non-JSON stdout (rc={proc.returncode}): {proc.stdout!r} {proc.stderr!r}") from exc
    if rc is not None:
        assert proc.returncode == rc, f"expected exit {rc}, got {proc.returncode}: {out or proc.stderr}"
    return proc.returncode, out


def copy_lcb_tree(dest: Path) -> Path:
    """Copy the shippable lcb tree (scripts, schemas, skills, adapters, profiles, top-level docs) to `dest`."""
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("plugin.json", "README.md", "SUPPORT.md", "LICENSE"):
        if (ROOT / name).is_file():
            shutil.copy2(ROOT / name, dest / name)
    for name in ("scripts", "schemas", "skills", "adapters", "profiles"):
        if (ROOT / name).is_dir():
            shutil.copytree(ROOT / name, dest / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return dest


_COLLECTED_RE = re.compile(r"(\d+) tests? collected")


def collected(test_file: Path, home: Path, *selectors: str) -> int:
    """Count the items pytest collects from `test_file` (optionally `-k` selected) without running them."""
    cmd = [PY, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", str(test_file)]
    if selectors:
        cmd += ["-k", " or ".join(selectors)]
    proc = subprocess.run(
        cmd, cwd=test_file.parent, env=clean_env(home), capture_output=True, text=True, timeout=120, check=False
    )
    lines = [ln for ln in proc.stdout.splitlines() if "::" in ln]
    match = _COLLECTED_RE.search(proc.stdout)
    count = len(lines)
    if match:
        assert int(match.group(1)) >= count, proc.stdout
    assert proc.returncode in (0, 5), proc.stdout + proc.stderr
    return count

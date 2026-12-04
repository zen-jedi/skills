"""Helpers for P5.U6's acceptance tests. Frozen: do not edit (see docs/specs/phase-5.md)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase2"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase3"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase4"))

from p2_helpers import deny_rules, namespaces_work, profile  # noqa: E402
from p3_helpers import LCB, LCB_ROOT, PY, clean_env, commit_all, git, lcb, make_repo, policy, write  # noqa: E402
from p4_helpers import PLAN, git_dir, lcb_timeout, start_run  # noqa: E402

__all__ = [
    "BRIEF",
    "LCB",
    "LCB_ROOT",
    "PLAN",
    "PY",
    "clean_env",
    "commit_all",
    "denied_paths",
    "deny_rules",
    "git",
    "git_dir",
    "in_sandbox",
    "lcb",
    "lcb_timeout",
    "loose_ref",
    "make_repo",
    "namespaces_work",
    "policy",
    "profile",
    "reftable_supported",
    "run_plan_file",
    "start_run",
    "write",
]

# The records CLI brief `pack` ships; `project init` reads it as its default brief.
BRIEF = LCB_ROOT / "profiles" / "records-cli-v1" / "brief.md"


def denied_paths(repo: Path, out: dict[str, Any]) -> list[Path]:
    """The existing paths the profile's `Edit` deny rules name (`./rel`, `./rel/**`, `//abs`, `//abs/**`): what
    the Linux sandbox binds read-only. A rule for a missing path is left out (the sandbox would plant a
    placeholder there, which these tests do not need)."""
    paths = []
    for rule in deny_rules(out):
        if not (rule.startswith("Edit(") and rule.endswith(")")):
            continue
        spec = rule[len("Edit("):-1].removesuffix("/**")
        if any(ch in spec for ch in "*?["):
            continue
        if spec.startswith("//"):
            path = Path(spec[1:])
        elif spec.startswith("./"):
            path = repo / spec[2:]
        else:
            continue
        if os.path.lexists(path):
            paths.append(path)
    return list(dict.fromkeys(paths))


def in_sandbox(read_only: list[Path], *cmd: str, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run cmd in a private user+mount namespace with each path bound read-only over itself, as the Linux sandbox
    denies an `Edit` path: everything else (the rest of the git dir included) stays writable."""
    mounts = " && ".join(f'mount --bind "{p}" "{p}" && mount -o remount,bind,ro "{p}"' for p in read_only)
    script = f"{mounts} && exec \"$@\"" if mounts else 'exec "$@"'
    return subprocess.run(["unshare", "-rm", "sh", "-c", script, "sh", *cmd],
                          cwd=cwd, env=env, capture_output=True, text=True, check=False)


def loose_ref(directory: Path, ref: str) -> Path:
    """Where the files backend keeps `ref` as a loose file under `directory` (a git dir or the common dir)."""
    return directory.joinpath(*ref.split("/"))


def reftable_supported(tmp_path: Path) -> bool:
    """Whether this git can create a reftable repository (`git init --ref-format=reftable`, git >= 2.45)."""
    if shutil.which("git") is None:
        return False
    probe = tmp_path / "reftable-probe"
    proc = subprocess.run(["git", "init", "-q", "--ref-format=reftable", str(probe)], capture_output=True,
                          text=True, check=False, env=clean_env(tmp_path))
    return proc.returncode == 0


def run_plan_file(path: Path, **overrides: Any) -> Path:
    path.write_text(json.dumps({**PLAN, **overrides}), encoding="utf-8")
    return path

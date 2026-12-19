"""The `sandbox-profile` interpreter check: the excluded commands must not load repo code the agent can edit.

`excludedCommands` starts `python3` from `PATH` outside the sandbox, so everything that interpreter loads at
start-up before lcb's own code is unsandboxed code the agent may be able to edit: the interpreter itself, the
standard library and site-packages under `sys.prefix`/`sys.exec_prefix` (`PYTHONHOME`), `PYTHONPATH` entries,
the user site (`PYTHONUSERBASE`) and `.pth` path lines in any site dir. `check` returns the first such
finding, in that order; `None` when nothing it loads is inside the repository.
"""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .git_ops import without_crash_hook

# `-S` loads no site-packages, `.pth` or `sitecustomize`; `sys.path[0]` names no repository directory, and
# nothing is created (a temporary directory would be unusable under a `0777` umask). `site.venv(None)` applies
# the found interpreter's `pyvenv.cfg` (Python 3.11's `-S` skips that, leaving the base prefix); `site` then
# reports the paths a start with site processing would add.
_PROBE_CODE = ("import sys, site; site.venv(None); print(repr([sys.prefix, sys.exec_prefix,"
               " site.getsitepackages(), site.getusersitepackages()]))")
_PROBE_TIMEOUT = 10.0


class InterpreterInsideRepo(Exception):
    """The interpreter the excluded commands would start can load code from inside the repository."""

    def __init__(self, source: str, path: str, python3: str | None, repo_root: str) -> None:
        self.source, self.path, self.python3, self.repo_root = source, path, python3, repo_root
        super().__init__(f"{source}: {path} (python3={python3}, repo_root={repo_root})")


def _inside(repo_root: Path, path: str | Path) -> bool:
    """`path` is the repository root or below it, compared after `realpath` on both sides."""
    try:
        resolved = Path(os.path.realpath(path))
    except OSError:  # pragma: no cover - realpath resolves unreadable parents on Linux anyway
        return False
    return resolved == repo_root or repo_root in resolved.parents


def _inside_unresolved(repo_root: Path, path: str | Path) -> bool:
    """`path` is the root or below it, unresolved (the `realpath` check follows symlinks)."""
    resolved = Path(os.path.abspath(path))
    return resolved == repo_root or repo_root in resolved.parents


def _pth_targets(site_dir: Path) -> list[Path]:
    """Each path a `.pth` file in `site_dir` adds, read as `site.addpackage` reads it."""
    try:
        if not site_dir.is_dir():
            return []
    except PermissionError:  # Before Python 3.14, is_dir() raises on an inaccessible parent.
        return []
    targets: list[Path] = []
    for pth in sorted(site_dir.glob("*.pth")):
        try:
            content = pth.read_bytes().decode("utf-8-sig", errors="replace")  # a BOM is dropped, as site does
        except OSError:  # pragma: no cover - an unreadable .pth is skipped by site as well
            continue
        for line in content.splitlines():
            if line.startswith(("#", "import ", "import\t")) or line.strip() == "":
                continue
            targets.append(Path(os.path.join(site_dir, line.rstrip())))
    return targets


def _check_probe(root: Path, python3: str) -> InterpreterInsideRepo | None:
    """Probe the interpreter once and check its prefixes, site dirs and `.pth` lines."""
    try:
        proc = subprocess.run([python3, "-S", "-c", _PROBE_CODE], capture_output=True, text=True,
                              timeout=_PROBE_TIMEOUT, cwd="/",
                              env=without_crash_hook(dict(os.environ)))
    except (OSError, subprocess.SubprocessError):
        proc = None  # unreadable output fails closed below, like a non-zero exit
    if proc is None or proc.returncode != 0:
        return InterpreterInsideRepo("probe_failed", python3, python3, str(root))
    try:
        prefix, exec_prefix, site_dirs, user_site = ast.literal_eval(proc.stdout.strip())
        if not isinstance(site_dirs, list) or not all(isinstance(v, str) for v in
                                                      (prefix, exec_prefix, user_site, *site_dirs)):
            raise ValueError("unexpected probe literal")
    except (ValueError, SyntaxError, TypeError):
        return InterpreterInsideRepo("probe_failed", python3, python3, str(root))
    for value in (prefix, exec_prefix):
        if _inside(root, value):
            return InterpreterInsideRepo("prefix", value, python3, str(root))
    for value in site_dirs:
        if _inside(root, value):
            return InterpreterInsideRepo("site_packages", value, python3, str(root))
    if _inside(root, user_site):
        return InterpreterInsideRepo("user_site", user_site, python3, str(root))
    for site_dir in [*site_dirs, user_site]:
        for target in _pth_targets(Path(site_dir)):
            if _inside(root, target):
                return InterpreterInsideRepo("pth", str(target), python3, str(root))
    return None


def check(root: Path) -> InterpreterInsideRepo | None:
    """The first way the `python3` the excluded commands would start can load code from inside `root`."""
    repo_root = Path(os.path.realpath(root))
    home = os.environ.get("PYTHONHOME", "")
    if home and _inside(repo_root, home):
        return InterpreterInsideRepo("pythonhome", home, None, str(root))
    python_path = os.environ.get("PYTHONPATH", "")
    if python_path:
        for entry in python_path.split(os.pathsep):
            if not entry or not os.path.isabs(entry) or _inside(repo_root, entry):
                return InterpreterInsideRepo("pythonpath", entry, None, str(root))
    path = os.environ.get("PATH")
    if path:
        for entry in path.split(os.pathsep):
            if not os.path.isabs(entry):
                return InterpreterInsideRepo("path_relative", entry, None, str(root))
    found = shutil.which("python3")
    if found is None:
        return None
    python3 = os.path.abspath(found)  # resolved against lcb's cwd, so the probe cannot pick another binary
    if _inside_unresolved(repo_root, python3):
        return InterpreterInsideRepo("path", python3, python3, str(root))
    if _inside(repo_root, os.path.realpath(python3)):
        return InterpreterInsideRepo("realpath", os.path.realpath(python3), python3, str(root))
    return _check_probe(repo_root, python3)


def refusal(finding: InterpreterInsideRepo) -> dict[str, Any]:
    """The refusal message and `details` for a finding, as `sandbox-profile` emits them."""
    message = (
        f"The interpreter the excluded commands would start can load code from inside the repository "
        f"{finding.repo_root} ({finding.source}: {finding.path}). Commands excluded from the sandbox would "
        "run with code the agent can edit. Next: start Claude Code (and run `sandbox-profile`) with a PATH "
        "whose python3 is outside the repository (for example /usr/bin first, or deactivate the in-repo "
        "virtualenv), and with no PYTHONPATH, PYTHONHOME, PYTHONUSERBASE or .pth entry inside it; then run "
        "`sandbox-profile --harness claude` again."
    )
    return {
        "message": message,
        "details": {
            "source": finding.source,
            "path": finding.path,
            "python3": finding.python3,
            "repo_root": finding.repo_root,
        },
    }

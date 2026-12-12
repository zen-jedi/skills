#!/usr/bin/env python3
"""Claude Code Stop hook for this repo. Exit 2 sends Claude back to work with stderr as the reason.

Gates, in order:
1. Frozen files (tests/acceptance, docs/specs, .claude, CLAUDE.md) match the `spec-frozen` tag.
2. ruff check scripts tests
3. lcb.py validate --strict
4. pytest: everything except tests/acceptance, plus the acceptance file of every unit that was ever
   ticked in docs/PROGRESS.md since the tag (unticking a unit does not drop its tests).

Repeat guard: when Claude Code re-runs this hook with `stop_hook_active` (it was just blocked) and
the working tree is byte-identical to the one that was blocked, the turn is allowed to end with a
note, instead of re-running everything and blocking again. Nothing changed, so another block cannot
lead anywhere; a human has to look. The block state lives in the git dir, outside the working tree.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Claude Code starts this hook with whatever `python3` is on PATH; an externally managed system Python
# (PEP 668) lacks the dev deps, so the repo's own venv runs lcb.py, the xdist probe and pytest when present.
_VENV_PY = ROOT / ".venv" / "bin" / "python"
PY = str(_VENV_PY) if _VENV_PY.is_file() else sys.executable
TAG = "spec-frozen"
FROZEN = ["tests/acceptance", "docs/specs", ".claude", "CLAUDE.md"]
UNIT_RE = re.compile(r"^- \[[xX]\] P(\d+)\.U(\d+)\b", re.MULTILINE)


def run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False, **kw)  # type: ignore[arg-type]


def _state_file() -> Path:
    git_dir = run(["git", "rev-parse", "--absolute-git-dir"]).stdout.strip()
    return Path(git_dir) / "claude-stop-block.json"


def tree_signature() -> str:
    """Hash of HEAD, the tracked diff and every untracked, non-ignored file's content."""
    digest = hashlib.sha256()
    digest.update(run(["git", "rev-parse", "HEAD"]).stdout.encode())
    diff = subprocess.run(["git", "diff", "HEAD", "--binary"], cwd=ROOT, capture_output=True, check=False)
    digest.update(diff.stdout)
    untracked = run(["git", "ls-files", "-o", "--exclude-standard", "-z"]).stdout.split("\0")
    for rel in sorted(filter(None, untracked)):
        digest.update(rel.encode())
        try:
            digest.update((ROOT / rel).read_bytes())
        except OSError:
            digest.update(b"<unreadable>")
    return digest.hexdigest()


SIGNATURE = ""

_RUFF_PIN = re.compile(r"ruff\s*==\s*(\S+)")
_PIN_MSG = "requirements-dev.txt must pin exactly one exact ruff version (ruff==X.Y.Z)."


def _ruff_pin() -> str | None:
    """The exact `ruff==` pin from requirements-dev.txt; None only when the file is absent."""
    try:
        text = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None  # pre-P0.U1 tree: no requirements-dev.txt, any PATH ruff was accepted
    except (OSError, UnicodeError) as exc:
        # The file exists (an unreadable permissions problem, a directory in its place, invalid UTF-8), so
        # this is not the historical tree: fail closed instead of silently linting with an unknown tool.
        block("requirements-dev.txt exists but cannot be read as UTF-8 text.",
              f"{exc}. Fix its permissions or restore it with `git checkout HEAD -- requirements-dev.txt`.")
    pins: list[str] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line.startswith("ruff"):
            continue
        m = _RUFF_PIN.fullmatch(line)
        if m is None:
            block(_PIN_MSG, f"Offending line: {line}")
        pins.append(m.group(1))
    if len(pins) != 1:
        block(_PIN_MSG, f"Found {len(pins)} ruff pins.")
    return pins[0]


def _resolve_ruff() -> str:
    """One ruff path: the repo venv's own when present, else PATH; verified against the pin."""
    venv = ROOT / ".venv" / "bin" / "ruff"
    ruff = str(venv) if venv.is_file() else shutil.which("ruff")
    if ruff is None:
        block("ruff not found. Install dev deps (requirements-dev.txt, or pytest jsonschema pyyaml ruff before P0.U1).")
    pin = _ruff_pin()
    if pin is None:
        return ruff
    try:
        res = run([ruff, "--version"])
    except OSError as exc:  # non-executable or otherwise unusable
        block(f"ruff at {ruff} cannot be executed.", str(exc))
    if res.returncode != 0 or res.stdout.split()[:2] != ["ruff", pin]:
        block(f"ruff at {ruff} is not the ruff=={pin} pinned in requirements-dev.txt.",
              (res.stdout + res.stderr).strip() + f"\nExpected `ruff {pin}`; install dev deps from requirements-dev.txt")
    return ruff


def block(title: str, detail: str = "") -> None:
    print(f"STOP HOOK: {title}", file=sys.stderr)
    if detail:
        print(detail[-4000:], file=sys.stderr)
    try:
        _state_file().write_text(json.dumps({"signature": SIGNATURE, "title": title}), encoding="utf-8")
    except OSError:
        pass
    sys.exit(2)


def release_if_unchanged(payload: dict) -> None:
    if not payload.get("stop_hook_active"):
        return
    try:
        last = json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if last.get("signature") == SIGNATURE:
        print(
            "STOP HOOK: nothing changed since the last block, so blocking again cannot help. "
            f"Ending the turn for a human to look. Last block: {last.get('title', '?')}",
            file=sys.stderr,
        )
        sys.exit(0)


def ticked_units() -> set[tuple[int, int]]:
    texts = []
    progress = ROOT / "docs" / "PROGRESS.md"
    if progress.is_file():
        texts.append(progress.read_text(encoding="utf-8"))
    log = run(["git", "log", "--format=%H", f"{TAG}..HEAD", "--", "docs/PROGRESS.md"])
    for sha in log.stdout.split():
        shown = run(["git", "show", f"{sha}:docs/PROGRESS.md"])
        if shown.returncode == 0:
            texts.append(shown.stdout)
    return {(int(p), int(u)) for text in texts for p, u in UNIT_RE.findall(text)}


def main() -> None:
    global SIGNATURE
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    SIGNATURE = tree_signature()
    release_if_unchanged(payload)

    if run(["git", "rev-parse", "-q", "--verify", f"refs/tags/{TAG}"]).returncode != 0:
        block(f"tag {TAG} is missing.", "A human reviews docs/specs and tests/acceptance, commits, and runs: git tag spec-frozen")

    changed = run(["git", "diff", "--name-only", TAG, "--", *FROZEN]).stdout.split()
    untracked = run(["git", "ls-files", "--others", "--exclude-standard", "--", *FROZEN]).stdout.split()
    if changed or untracked:
        block(
            "frozen files differ from the spec-frozen tag. Restore them with `git checkout spec-frozen -- <path>`; "
            "if a frozen test is wrong, describe it in docs/FOLLOWUPS.md and stop.",
            "\n".join(changed + untracked),
        )

    ruff = _resolve_ruff()
    res = run([ruff, "check", "scripts", "tests"])
    if res.returncode != 0:
        block("ruff check scripts tests failed.", res.stdout + res.stderr)

    res = run([PY, "scripts/lcb.py", "--repo", ".", "validate", "--strict", "--require-skills",
               "--builtin-collisions"])
    if res.returncode != 0:
        block("lcb validate --strict failed.", res.stdout + res.stderr)

    acceptance: list[str] = []
    for phase, unit in sorted(ticked_units()):
        files = sorted((ROOT / "tests" / "acceptance" / f"phase{phase}").glob(f"test_u{unit}_*.py"))
        if not files:
            block(f"P{phase}.U{unit} is ticked in docs/PROGRESS.md but has no acceptance file.")
        acceptance += [str(f.relative_to(ROOT)) for f in files]

    with tempfile.TemporaryDirectory() as home:
        env = {**os.environ, "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"}
        base = sorted(
            str(p.relative_to(ROOT))
            for p in (ROOT / "tests").iterdir()
            if (p.is_dir() and p.name not in {"acceptance", "__pycache__"}) or p.name.startswith("test_")
        )
        probe = run([PY, "-c", "import xdist"], env=env)
        xdist: list[str] = []
        if probe.returncode == 0:
            raw = os.environ.get("LCB_STOP_PYTEST_WORKERS", "").strip()
            if raw == "":
                xdist = ["-n", str(min(os.cpu_count() or 1, 8))]
            elif raw.isascii() and raw.isdigit() and int(raw) >= 1:
                xdist = ["-n", str(int(raw))]
            else:
                block("invalid LCB_STOP_PYTEST_WORKERS.",
                      "Set LCB_STOP_PYTEST_WORKERS to a positive integer (>= 1), or unset it to use "
                      "min(os.cpu_count() or 1, 8).")
        cmd = [PY, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *xdist, *base, *acceptance]
        res = run(cmd, env=env)
    if res.returncode != 0:
        block("pytest failed (" + " ".join(cmd[3:]) + ").", res.stdout + res.stderr)
    try:
        _state_file().unlink()
    except OSError:
        pass


if __name__ == "__main__":
    main()

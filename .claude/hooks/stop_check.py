#!/usr/bin/env python3
"""Claude Code Stop hook for this repo. Exit 2 sends Claude back to work with stderr as the reason.

Gates, in order:
1. Frozen files (tests/acceptance, docs/specs, .claude, CLAUDE.md) match the `spec-frozen` tag.
2. ruff check scripts tests
3. lcb.py validate --strict
4. pytest: everything except tests/acceptance, plus the acceptance file of every unit that was ever
   ticked in docs/PROGRESS.md since the tag (unticking a unit does not drop its tests).
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TAG = "spec-frozen"
FROZEN = ["tests/acceptance", "docs/specs", ".claude", "CLAUDE.md"]
UNIT_RE = re.compile(r"^- \[[xX]\] P(\d+)\.U(\d+)\b", re.MULTILINE)


def run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False, **kw)  # type: ignore[arg-type]


def block(title: str, detail: str = "") -> None:
    print(f"STOP HOOK: {title}", file=sys.stderr)
    if detail:
        print(detail[-4000:], file=sys.stderr)
    sys.exit(2)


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
    sys.stdin.read()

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

    ruff = shutil.which("ruff")
    if ruff is None:
        block("ruff not found. Install dev deps (requirements-dev.txt, or pytest jsonschema pyyaml ruff before P0.U1).")
    res = run([ruff, "check", "scripts", "tests"])
    if res.returncode != 0:
        block("ruff check scripts tests failed.", res.stdout + res.stderr)

    res = run([sys.executable, "scripts/lcb.py", "--repo", ".", "validate", "--strict", "--require-skills",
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
        xdist = ["-n", "auto"] if importlib.util.find_spec("xdist") else []
        cmd = [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *xdist, *base, *acceptance]
        res = run(cmd, env=env)
    if res.returncode != 0:
        block("pytest failed (" + " ".join(cmd[3:]) + ").", res.stdout + res.stderr)


if __name__ == "__main__":
    main()

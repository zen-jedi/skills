"""Helpers for phase-5 acceptance tests. Frozen: do not edit (see docs/specs/phase-5.md).

The phase-5 tests are copied from Codex's scenario files at `0be12d3`. What they imported from scenario files that
phase 5 does not port as tests (`test_project_init.py`, `test_review_start.py`) is copied here, unchanged, so no
unit's acceptance depends on an unfrozen file.
"""

from __future__ import annotations

import hashlib

from conftest import LCB_ENTRYPOINT, REPO_ROOT, git_run, init_git_repo

__all__ = [
    "CONTROL",
    "FIXTURE",
    "LCB_ENTRYPOINT",
    "REPO_ROOT",
    "checkout",
    "git_run",
    "init_git_repo",
]

# The Stage A and Stage D fixtures (`phase_a/queue`, `phase_d/queue_*`) that `test_review_report.py` reads next to
# itself at 0be12d3. They are on `main` unchanged.
FIXTURE = REPO_ROOT / "tests" / "scenarios"


# From tests/scenarios/test_review_start.py (on `main`, unchanged at 0be12d3).
def checkout(repo):
    return {
        p.relative_to(repo).as_posix(): hashlib.sha256(p.read_bytes()).digest()
        for p in repo.rglob("*")
        if p.is_file() and (".git" not in p.relative_to(repo).parts or p == repo / ".git/index")
    }


# From 0be12d3:tests/scenarios/test_project_init.py.
# A positive control for the trusted judge; kept outside all generated projects.
CONTROL = """import argparse, json, sys
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument('--store',type=Path,required=True)
p.add_argument('op',choices=['list','import'])
p.add_argument('input',nargs='?',type=Path)
a=p.parse_args()
records=json.loads(a.store.read_text()) if a.store.exists() else {}
if a.op=='list':
    print(json.dumps([records[k] for k in sorted(records)]))
else:
    try:
        for line in a.input.read_text(encoding='utf-8').splitlines():
            row=json.loads(line)
            if not isinstance(row, dict) or not all(isinstance(row.get(k),str) and row[k] for k in ('id','value')):
                raise ValueError('invalid record')
            records.setdefault(row['id'], {k:row[k] for k in ('id','value')})
    except ValueError as exc:
        sys.exit(str(exc))
    a.store.write_text(json.dumps(records))
"""

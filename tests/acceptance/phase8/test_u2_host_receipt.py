"""P8.U2 gave `run resume` its own verification before it integrated a wave. `run` is gone, and that verification with
it; `project build` checks each candidate itself (`build.check_candidate`, P5.U4 and P6.U5)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase6"))

import p6_helpers as h  # noqa: E402


def test_run_resume_is_gone(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    before = h.git(repo, "for-each-ref").stdout
    rc, out = h.lcb(repo, "run", "resume", "--token", "0" * 32)
    assert rc == 2, out
    assert h.git(repo, "for-each-ref").stdout == before

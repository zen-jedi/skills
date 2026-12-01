"""P0.U2: verify/guard work when .lcb/ is ignored by .gitignore or .git/info/exclude."""

from __future__ import annotations

from pathlib import Path

import pytest
from p0_helpers import PYTEST_CMD, commit_all, lcb, make_repo, write


@pytest.mark.parametrize("where", ["gitignore", "info_exclude"])
def test_verify_and_guard_with_ignored_lcb_dir(tmp_path: Path, where: str) -> None:
    repo = make_repo(tmp_path)
    if where == "gitignore":
        write(repo, ".gitignore", "__pycache__/\n.pytest_cache/\n.lcb/\n")
        commit_all(repo, "ignore lcb state")
    else:
        exclude = repo / ".git" / "info" / "exclude"
        exclude.write_text(exclude.read_text(encoding="utf-8") + "\n.lcb/\n", encoding="utf-8")

    rc, out = lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD)
    assert rc == 0, out

    rc, out = lcb(repo, "verify", "--", *PYTEST_CMD.split())
    assert rc == 0, out
    assert out.get("passed") is True, out

    rc, out = lcb(repo, "guard", "--mode", "cli")
    assert rc == 0, out
    assert out.get("ok") is True, out

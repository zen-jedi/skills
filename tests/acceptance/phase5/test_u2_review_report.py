"""P5.U2 acceptance: `review discover` and `review report` were removed (docs/adr/0004-what-stays.md).

The file stays because CI needs an acceptance file for the ticked P5.U2.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from p5_helpers import LCB_ENTRYPOINT, init_git_repo


@pytest.mark.parametrize("operation", ["discover", "report"])
def test_review_discover_and_report_are_gone(tmp_path: Path, operation: str) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"app.py": "print(1)\n"})
    argv = [sys.executable, "-B", str(LCB_ENTRYPOINT), "--repo", str(repo), "review", operation]
    proc = subprocess.run(argv, capture_output=True, timeout=60)
    out = json.loads(proc.stdout)
    assert proc.returncode == 2 and out["code"] == "cli_error"
    assert "invalid choice: 'review'" in out["error"]

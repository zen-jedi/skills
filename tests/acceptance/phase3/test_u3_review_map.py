"""P3.U3 acceptance: `review` was removed (docs/adr/0004-what-stays.md).

The file stays because CI needs an acceptance file for the ticked P3.U3.
"""

from __future__ import annotations

from pathlib import Path

import p3_helpers as h
import pytest


@pytest.mark.parametrize("operation", ["start", "check", "replay"])
def test_review_is_gone(tmp_path: Path, operation: str) -> None:
    repo, _ = h.queue_repo(tmp_path)
    rc, out = h.lcb(repo, "review", operation)
    assert rc == 2 and out["code"] == "cli_error"
    assert "invalid choice: 'review'" in out["error"]

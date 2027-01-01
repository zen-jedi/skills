"""P12.U3 acceptance: the shards of `review start` were removed (docs/adr/0004-what-stays.md).

The file stays because CI needs an acceptance file for the ticked P12.U3.
"""

from __future__ import annotations

from pathlib import Path

from p12_helpers import lcb, new_repo


def test_review_shards_are_gone(tmp_path: Path) -> None:
    _, payload = lcb(new_repo(tmp_path / "repo"), "review", "start", "--shard-size", "2", rc=2)
    assert payload["code"] == "cli_error"
    assert "invalid choice: 'review'" in payload["error"]

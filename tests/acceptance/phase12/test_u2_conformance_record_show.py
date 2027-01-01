"""P12.U2 acceptance: `conformance` was removed (docs/adr/0004-what-stays.md).

The file stays because CI needs an acceptance file for the ticked P12.U2.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from p12_helpers import lcb, new_repo


@pytest.mark.parametrize("operation", ["record", "show"])
def test_conformance_record_and_show_are_gone(tmp_path: Path, operation: str) -> None:
    _, payload = lcb(new_repo(tmp_path / "repo"), "conformance", operation, rc=2)
    assert payload["code"] == "cli_error"
    assert "invalid choice: 'conformance'" in payload["error"]

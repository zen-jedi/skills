"""P12.U8 acceptance: `deploy-qualify` was removed (docs/adr/0004-what-stays.md).

The file stays because both gates glob `tests/acceptance/phase12/test_u8_*.py` for the
ticked P12.U8.
"""

from __future__ import annotations

from pathlib import Path

from p12_helpers import lcb, new_repo  # noqa: E402


def test_deploy_qualify_is_gone(tmp_path: Path) -> None:
    _, payload = lcb(new_repo(tmp_path / "ws"), "deploy-qualify", rc=2)
    assert payload["code"] == "cli_error"
    assert "invalid choice: 'deploy-qualify'" in payload["error"]

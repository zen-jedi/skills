"""P11.U6 let `run drive` work with several worker programs. `run` is gone, and every driver with it but the OpenCode
server of `project build`."""

from __future__ import annotations

from pathlib import Path

from p11_helpers import clean_env, lcb, new_repo


def test_run_drive_is_gone(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "ws", {"README.md": "# ws\n"})
    rc, out = lcb(repo, "run", "drive", env=clean_env(tmp_path / "home"))
    assert rc == 2, out

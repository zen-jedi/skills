"""P10.U6: the import rule of `findings.py`. The host replay and the publication of `review check` are removed."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase6"))

import p6_helpers as h  # noqa: E402


def test_importing_findings_does_not_load_ctypes() -> None:
    """`findings.py` must never import `ctypes` at module import time."""
    probe = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import lib.findings, lib.project; "
        "assert 'ctypes' not in sys.modules, 'ctypes was imported eagerly'"
    )
    proc = subprocess.run(
        [h.PY, "-B", "-c", probe, str(h.LCB.parent)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)

"""P13.U3 acceptance: the conformance gates were removed (docs/adr/0004-what-stays.md).

The file stays because CI needs an acceptance file for the ticked P13.U3.
"""

from __future__ import annotations

from p13_helpers import ROOT


def test_scoped_gates_are_gone() -> None:
    assert not (ROOT / "scripts/lib/conformance.py").exists()
    assert not (ROOT / "schemas/adjudication.schema.json").exists()

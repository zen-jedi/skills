"""P13.U20 acceptance: conformance records were removed (docs/adr/0004-what-stays.md).

The file stays because CI needs an acceptance file for the ticked P13.U20.
"""

from __future__ import annotations

from p13_helpers import ROOT


def test_attempt_record_schema_is_gone() -> None:
    assert not (ROOT / "schemas/conformance_record.schema.json").exists()

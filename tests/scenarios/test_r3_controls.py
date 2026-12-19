"""Negative controls for the journal reader, independent of the slow recovery fixtures."""

import pytest
import r3_controls as r3


@pytest.fixture
def journal():
    return {
        "exitstatus": 0, "collected": len(r3.NODES),
        "reports": [
            {"phase": phase, "nodeid": node, "outcome": "passed"}
            for node in r3.NODES for phase in ("setup", "call", "teardown")
        ],
    }


@pytest.mark.parametrize("change", [
    {"outcome": "skipped"}, {"outcome": "failed"}, {"wasxfail": "unexpected pass"},
    {"nodeid": "unrelated"}, {"phase": "teardown"},
])
def test_changed_call_cannot_certify_recovery(journal, change):
    assert len(r3.verified_rows(journal)) == 14
    journal["reports"][1].update(change)
    with pytest.raises(ValueError):
        r3.verified_rows(journal)


@pytest.mark.parametrize("defect", ["empty", "missing", "duplicate", "collection", "exitstatus"])
def test_incomplete_journal_is_never_scored(journal, defect):
    reports = journal["reports"]
    if defect == "empty":
        reports.clear()
    elif defect == "missing":
        reports.pop()
    elif defect == "duplicate":
        reports.append(reports[0])
    elif defect == "collection":
        journal["collected"] -= 1
    else:
        journal["exitstatus"] = 1
    with pytest.raises(ValueError):
        r3.verified_rows(journal)


def test_preserve_previous_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(r3.shutil, "which", lambda name: "/usr/bin/bwrap")
    output = tmp_path / "observation.json"
    output.write_bytes(b"previous")
    work = tmp_path / "work"
    with pytest.raises(FileExistsError):
        r3.measure(work, output)
    assert output.read_bytes() == b"previous" and not work.exists()

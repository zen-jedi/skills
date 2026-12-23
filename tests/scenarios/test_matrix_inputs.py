"""Exercise the frozen matrix's duplicate IDs without cloning projects or calling a model."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

MATRIX = Path(__file__).parent / "release_matrix"


@pytest.fixture
def inputs(monkeypatch):
    monkeypatch.syspath_prepend(str(MATRIX))
    for name in ("prepare", "corpus"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    import prepare

    spec = SimpleNamespace(defect=("shared", 4), control=("shared", 4))
    monkeypatch.setitem(prepare.CASES, "demo", [spec])
    try:
        yield prepare
    finally:
        for name in ("prepare", "corpus"):
            sys.modules.pop(name, None)


def cases():
    return [
        {
            "id": "shared",
            "cause": "shared",
            "component": "mod.py::" + name,
            "contract": "returns 4",
            "truth": truth,
            "before": 4,
            "after": after,
            "counterexample": 2 if truth == "defect" else {"unexpected_result": "shared"},
        }
        for name, truth, after in [("ceil", "defect", 2), ("floor", "guarded", 4)]
    ]


def test_repeat_keeps_the_legacy_order_and_updates_every_reference(inputs):
    rows = cases()
    rows.append(dict(rows[0], id="other", cause="other"))
    ordered = inputs.order_cases(rows, repeat=True)
    assert ordered == [rows[2], rows[0], rows[1]]
    assert rows[2]["id"] == rows[2]["cause"] == "other"
    for row in rows[:2]:
        expected = hashlib.sha256(("shared/" + row["component"]).encode()).hexdigest()[:10]
        assert row["id"] == row["cause"] == expected
    assert rows[0]["counterexample"] == 2
    assert rows[1]["counterexample"] == {"unexpected_result": rows[1]["id"]}
    assert len({row["id"] for row in rows}) == 3
    original = cases()
    assert inputs.order_cases(original, repeat=False) == cases()


def test_duplicate_component_cannot_be_repaired_by_renaming(inputs):
    row = cases()[0]
    with pytest.raises(ValueError, match="duplicate"):
        inputs.order_cases([row, row.copy()], repeat=True)


@pytest.mark.parametrize("changed", ["brief", "contract", "sha", "labels", "missing", "duplicate", "reordered"])
def test_preflight_rejects_mixed_inputs_before_scheduling(inputs, tmp_path, changed):
    rows = cases()
    group = {"project": "demo", "sha": "123", "cases": rows}
    ordered = inputs.order_cases(rows, repeat=True)
    inputs.write_cases(tmp_path, group, ordered)
    labels = tmp_path / "review-oracles.json"
    inputs.save(labels, [group])
    digest = hashlib.sha256(labels.read_bytes()).hexdigest()
    inputs.check_inputs(tmp_path, ["demo"], digest)
    brief = tmp_path / "demo-brief.json"
    contract = tmp_path / "demo-contract.json"
    if changed == "labels":
        labels.write_bytes(labels.read_bytes() + b" ")
    elif changed == "missing":
        brief.unlink()
    elif changed == "reordered":
        inputs.write_cases(tmp_path, group, ordered[::-1])
    elif changed in ("brief", "duplicate"):
        data = json.loads(brief.read_text())
        if changed == "duplicate":
            data.append(data[0])
        else:
            data[0]["contract"] = "returns 5"
        inputs.save(brief, data)
    else:
        data = json.loads(contract.read_text())
        if changed == "sha":
            data["sha"] = "unexpected"
        else:
            data["cases"][0]["cause"] = "old"
        inputs.save(contract, data)
    with pytest.raises((OSError, ValueError)):
        inputs.check_inputs(tmp_path, ["demo"], digest)


def test_runner_refuses_unpinned_labels_before_creating_jobs(tmp_path):
    (tmp_path / "control").mkdir()
    (tmp_path / "control/package").symlink_to(MATRIX.parents[2], target_is_directory=True)
    (tmp_path / "owners").mkdir()
    (tmp_path / "owners/review-oracles.json").write_text("[]")
    result = subprocess.run(
        [sys.executable, "-B", MATRIX / "matrix.py", "review", "--workers", "1"],
        env=dict(os.environ, MATRIX_ROOT=str(tmp_path), MATRIX_SERVER="http://127.0.0.1:1"),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 2
    assert "owner labels differ from the selected protocol" in result.stderr
    assert not (tmp_path / "work").exists()

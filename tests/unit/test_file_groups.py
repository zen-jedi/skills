"""The split pilot must reject partial success even when each job passes."""

import json

import pytest

from scripts.ci.file_groups import plan, verify

HISTORY = {"a.py": 10, "b.py": 2}


def _write(path, *names):
    reports = []
    for name in names:
        for phase in ("setup", "call", "teardown"):
            row = dict(nodeid=name, phase=phase, worker="gw0", duration=0.1, outcome="passed")
            if phase == "call" and name.endswith("skip"):
                row.update(outcome="skipped", reason="explicit")
            reports.append(row)
    path.write_text(json.dumps(dict(collected=len(names), exitstatus=0, reports=reports)), encoding="utf-8")


def test_whole_files_even_with_new_tests():
    nodes = ["b.py::a", "z.py::new", "a.py::p[1]", "a.py::p[2]"]
    assert plan(nodes, HISTORY) == plan(reversed(nodes), HISTORY) == {"a.py": 1, "b.py": 2, "z.py": 2}
    with pytest.raises(ValueError):
        plan(["a.py::single"], HISTORY)


@pytest.mark.parametrize("defect", ["absent", "silent_loss", "duplicate", "swap", "reason", "phase", "failed"])
def test_reject_partial_success(tmp_path, defect):
    full, left, right = (tmp_path / name for name in ("full", "left", "right"))
    names = ("a.py::ok", "b.py::normal", "b.py::skip")
    _write(full, *names)
    _write(left, names[0])
    _write(right, *names[1:])
    assert verify(full, left, right, HISTORY) == {"tests": 3, "files": 2, "phases": 9}
    if defect == "absent":
        right.unlink()
    elif defect == "silent_loss":
        _write(right, names[1])
    elif defect == "duplicate":
        _write(right, *names)
    elif defect == "swap":
        left, right = right, left
    else:
        data = json.loads(right.read_text())
        if defect == "phase":
            data["reports"].pop()
        elif defect == "reason":
            data["reports"][-2]["reason"] = "other"
        else:
            data["exitstatus"] = 1
        right.write_text(json.dumps(data))
    with pytest.raises((OSError, ValueError)):
        verify(full, left, right, HISTORY)

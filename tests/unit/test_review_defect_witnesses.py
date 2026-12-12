"""Focused regression: genuinely independently replayed distinct failing inputs on one
component are preserved in the blind packet up to the existing 16-defect budget.

Wave H, 2026-12-12. Invariants covered here:
- distinct failing inputs on a defect component reach the packet (none are hidden);
- the first distinct components keep their current order before spare capacity fills;
- the 16-defect cap still holds; identical replays of one input stay deduplicated;
- projected (synthetic) controls never count as failing evidence;
- an expanded legacy packet with fewer rows keeps its packet id and findings.
"""

from __future__ import annotations

import json
import subprocess

from conftest import init_git_repo
from lib import review_packet

DOCQUOTES = '"""'


def _repo(tmp_path, rows):
    files = {}
    for r in rows:
        path, name = r["path"], r["name"].rsplit(".", 1)[-1]
        doc = [
            f"def {name}(x):",
            "    " + DOCQUOTES + name + ".",
            "",
            f"    >>> {name}(2)",
            "    4",
            "    " + DOCQUOTES,
            "    return x * 2",
        ]
        files.setdefault(path, chr(10).join(doc) + chr(10))
    repo = init_git_repo(tmp_path / "repo", files=files)
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    return repo, sha


def _row(path, name, line, status, expression="f(2)", expected="4", observed="4", **extra):
    return {
        "path": path,
        "name": f"{path[:-3]}.{name}",
        "line": line,
        "status": status,
        "expression": expression,
        "expected": expected,
        "observed": observed,
        **extra,
    }


def _report(rows, sha, selected=None):
    return {
        "sha": sha,
        "findings": rows,
        "selected": selected or sorted({r["path"] for r in rows}),
        "review_input": {"examples": [], "static_leads_to_verify": [], "omitted_examples": 0, "gap_counts": {}},
    }


def _defects(packet):
    return [o for o in packet["options"] if o["status"] == "defect"]


def test_distinct_failing_inputs_on_one_component_are_all_kept(tmp_path):
    rows = [
        _row("bad.py", "scale", 3, "defect", "scale(10)", "20", "15"),
        _row("bad.py", "scale", 5, "defect", "scale(11)", "22", "16"),
        _row("bad.py", "scale", 7, "defect", "scale(12)", "24", "17"),
    ]
    repo, sha = _repo(tmp_path, rows)
    packet = review_packet.blind(str(repo), _report(rows, sha), 6)
    behaviors = [o["behavior"] for o in _defects(packet)]
    assert len(behaviors) == 3
    assert all(f"scale({n})" in b for n, b in zip((10, 11, 12), behaviors, strict=True))


def test_identical_replay_of_one_failing_input_stays_deduplicated(tmp_path):
    row = _row("bad.py", "scale", 3, "defect", "scale(10)", "20", "15")
    repo, sha = _repo(tmp_path, [row])
    packet = review_packet.blind(str(repo), _report([row, dict(row)], sha), 6)
    assert len(_defects(packet)) == 1


def test_first_distinct_components_keep_order_before_spare_capacity(tmp_path):
    rows = [
        _row("a.py", "fa", 3, "defect", "fa(1)", "2", "9"),
        _row("a.py", "fa", 5, "defect", "fa(2)", "4", "9"),
        _row("b.py", "fb", 3, "defect", "fb(1)", "2", "9"),
        _row("a.py", "fa", 7, "defect", "fa(3)", "6", "9"),
    ]
    repo, sha = _repo(tmp_path, rows)
    packet = review_packet.blind(str(repo), _report(rows, sha), 6)
    assert [o["component"] for o in _defects(packet)] == ["a.py::fa", "b.py::fb", "a.py::fa", "a.py::fa"]


def test_defect_cap_of_16_still_holds(tmp_path):
    rows = [_row("a.py", "fa", 3, "defect", f"fa({i})", str(2 * i), "9") for i in range(1, 30)]
    repo, sha = _repo(tmp_path, rows)
    packet = review_packet.blind(str(repo), _report(rows, sha), 6)
    defects = _defects(packet)
    assert len(defects) == 16
    # First row of the only component first, then fair spare capacity for distinct inputs.
    assert defects[0]["behavior"].startswith("fa(1)")
    assert len({o["behavior"] for o in defects}) == 16


def test_projected_controls_are_not_counted_as_failing_evidence(tmp_path):
    # A defect row whose expected/observed are lists of collections: projected_controls
    # synthesizes guarded subcollection rows, which must never become defect evidence.
    row = _row(
        "bad.py",
        "scale",
        3,
        "defect",
        "scale(3)",
        "[[1], [1, 2]]",
        "[[1, 2], [1]]",
    )
    repo, sha = _repo(tmp_path, [row])
    packet = review_packet.blind(str(repo), _report([row], sha))
    assert [(o["status"], o["behavior"].split(" | ")[0]) for o in packet["options"]] == [
        ("defect", "scale(3)"),
        ("guarded", "scale(3) restricted to entries of length 1: expected and observed [[1]]"),
        ("guarded", "scale(3) restricted to entries of length 2: expected and observed [[1, 2]]"),
    ]


def test_single_defect_component_packet_unchanged_from_baseline(tmp_path):
    """One component, one failing input: the packet rows match the pre-change selection."""
    rows = [
        _row("bad.py", "scale", 3, "defect", "scale(10)", "20", "15"),
        _row("bad.py", "scale", 5, "guarded", "scale(2)", "4", "4"),
    ]
    repo, sha = _repo(tmp_path, rows)
    packet = review_packet.blind(str(repo), _report(rows, sha), 6)
    assert [(o["status"], o["behavior"]) for o in packet["options"]] == [
        ("defect", "scale(10) | expected '20' | observed '15'"),
        ("guarded", "scale(2) | expected '4' | observed '4'"),
    ]


def test_legacy_persisted_packet_still_expands_with_same_id_and_findings(tmp_path):
    rows = [
        _row("bad.py", "scale", 3, "defect", "scale(10)", "20", "15"),
        _row("bad.py", "scale", 5, "defect", "scale(11)", "22", "16"),
    ]
    repo, sha = _repo(tmp_path, rows)
    packet = review_packet.blind(str(repo), _report(rows, sha), 6)
    # A baseline-era envelope carried only the first defect row per component.
    legacy = dict(packet, options=packet["options"][:1])
    legacy_id = review_packet.packet_id(legacy)
    reply = {"packet": legacy_id, "accept": ["PUBLIC"], "gaps": []}
    result = review_packet.expand(legacy, json.dumps(reply))
    assert len(result["findings"]) == 1
    assert result["findings"][0]["provenance"] == "replayed"
    assert review_packet.packet_id(legacy) == legacy_id

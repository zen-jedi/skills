"""Which guarded controls a blind packet shows beside its defects.

- at most 16 defects and 28 controls;
- without a related control, the first two guarded rows are used;
- saved packets still expand.
"""

from __future__ import annotations

import subprocess

from conftest import init_git_repo
from lib import review_packet

DOCQUOTES = '"""'


def _repo(tmp_path, rows):
    """A real git repo whose committed files match the report rows (blind() reads source)."""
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


def _components(packet, status="guarded"):
    return [o["component"] for o in packet["options"] if o["status"] == status]


def test_no_remaining_candidates_leaves_packet_unchanged(tmp_path):
    rows = [_row("only.py", "f", 3, "defect", "f(2)", "4", "3")]
    repo, sha = _repo(tmp_path, rows)
    packet = review_packet.blind(str(repo), _report(rows, sha))
    assert [(o["status"], o["component"]) for o in packet["options"]] == [("defect", "only.py::f")]


def test_full_capacity_packet_matches_historical_selection(tmp_path):
    """When the related-component selection already reaches 28 guarded controls, the
    fill does not run: the packet must match the historical selection exactly."""
    rows = []
    for i in range(1, 11):
        rows.append(_row(f"c{i:02d}.py", f"f_c{i:02d}", 3, "defect", "f(99)", "198", "999"))
        for k, line in enumerate((7, 11, 15), start=1):
            rows.append(_row(f"c{i:02d}.py", f"f_c{i:02d}", line, "guarded", f"f({k})", str(2 * k), str(2 * k)))
    repo, sha = _repo(tmp_path, rows)
    packet = review_packet.blind(str(repo), _report(rows, sha))
    guarded = _components(packet)
    assert len(guarded) == 28
    # Round-robin over ten affected components, three rows each, truncated at 28:
    # two full rounds (20 rows) plus the first eight components of the third round.
    expected = [f"c{i:02d}.py::f_c{i:02d}" for _ in range(2) for i in range(1, 11)]
    expected += [f"c{i:02d}.py::f_c{i:02d}" for i in range(1, 9)]
    assert guarded == expected


def test_fully_healthy_snapshot_keeps_existing_selection(tmp_path):
    """No defects: the historical [:2] fallback rows stay first; the fill then appends
    the remaining confirmed guarded observations breadth-first."""
    rows = [_row(f"h{i:02d}.py", f"f_h{i:02d}", 3, "guarded") for i in range(1, 7)]
    repo, sha = _repo(tmp_path, rows)
    packet = review_packet.blind(str(repo), _report(rows, sha))
    assert _components(packet) == [f"h{i:02d}.py::f_h{i:02d}" for i in range(1, 7)]


def test_prior_saved_packet_bytes_still_expand(tmp_path):
    """Parser/expand compatibility: an envelope produced by the baseline selection logic
    still expands under the new code with the same packet identity and findings."""
    rows = [_row("bad.py", "gamma", 3, "defect", "gamma(5)", "10", "6")]
    rows += [_row(f"h{i:02d}.py", f"f_h{i:02d}", 3, "guarded") for i in range(1, 4)]
    repo, sha = _repo(tmp_path, rows)
    packet = review_packet.blind(str(repo), _report(rows, sha))
    # Simulate a baseline-era envelope: only the first two guarded rows were selected.
    legacy = dict(packet, options=packet["options"][:3])
    legacy_id = review_packet.packet_id(legacy)
    reply = {"packet": legacy_id, "accept": ["PUBLIC"], "gaps": []}
    import json

    result = review_packet.expand(legacy, json.dumps(reply))
    assert len(result["findings"]) == 3
    assert all(f["provenance"] == "replayed" for f in result["findings"])
    assert review_packet.packet_id(legacy) == legacy_id

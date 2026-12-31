"""File-level CI pilot. Partition the actual collection, then verify against an unsplit run."""

from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

from scripts.ci.compare_pytest_results import index


def weights(version: str) -> dict[str, float]:
    data = json.loads(Path(__file__).with_name("pilot_weights.json").read_bytes())[version]
    if not data or not all(type(t) in (float, int) and math.isfinite(t) and t >= 0 for t in data.values()):
        raise ValueError("Invalid timing history")
    return data


def plan(nodes, history: dict[str, float]) -> dict[str, int]:
    files = {node.partition("::")[0] for node in nodes}
    if len(files) < 2:
        raise ValueError("Need at least two files")
    missing = statistics.median(history.values())
    loads = {1: 0.0, 2: 0.0}
    assigned = {}
    for name in sorted(files, key=lambda f: (-history.get(f, missing), f)):
        group = min(loads, key=loads.get)
        assigned[name] = group
        loads[group] += history.get(name, missing)
    if set(assigned.values()) != {1, 2}:
        raise ValueError("Empty group")
    return assigned


def pytest_addoption(parser):
    parser.addoption("--ci-file-group", type=int, choices=(1, 2), required=True)


def pytest_collection_modifyitems(config, items):
    group = config.getoption("--ci-file-group")
    history = weights(f"{sys.version_info.major}.{sys.version_info.minor}")
    assigned = plan((item.nodeid for item in items), history)
    keep, drop = [], []
    for item in items:
        (keep if assigned[item.nodeid.partition("::")[0]] == group else drop).append(item)
    config.hook.pytest_deselected(items=drop)
    items[:] = keep


def verify(full: Path, first: Path, second: Path, history: dict[str, float]) -> dict:
    expected = index(full, parallel=True)
    assigned = plan(expected, history)
    combined = {}
    for group, path in enumerate((first, second), 1):
        rows = index(path, parallel=True)
        for node, phases in rows.items():
            if node in combined or assigned.get(node.partition("::")[0]) != group:
                raise ValueError(f"Duplicate, unexpected or misplaced test {node!r}")
            if phases != expected.get(node):
                raise ValueError(f"Changed test or outcome {node!r}")
            combined[node] = phases
    if combined != expected:
        raise ValueError(f"Missing {len(expected.keys() - combined.keys())} tests")
    return {"files": len(assigned), "tests": len(expected), "phases": sum(map(len, expected.values()))}


if __name__ == "__main__":
    root = Path(sys.argv[1])
    for version in ("3.11", "3.14"):
        files = [root / f"pytest-results-{version}{suffix}" / "pytest-results.json" for suffix in ("", "-1", "-2")]
        print(version, verify(*files, weights(version)))

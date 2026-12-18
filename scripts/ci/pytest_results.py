"""Opt-in CI journal. Only the controller writes, including under pytest-xdist."""

from __future__ import annotations

import json
from pathlib import Path


def pytest_addoption(parser):
    parser.addoption("--lcb-results", metavar="PATH", help="Write pytest phase results to PATH")


def pytest_configure(config):
    path = config.getoption("--lcb-results")
    if path and not hasattr(config, "workerinput"):
        config.pluginmanager.register(_Results(Path(path)))


class _Results:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.reports: list[dict] = []

    def pytest_runtest_logreport(self, report):
        # Keep exact node IDs and skip reasons, never captured streams or tracebacks.
        row = {
            "nodeid": report.nodeid,
            "phase": report.when,
            "outcome": report.outcome,
            "duration": report.duration,
            "worker": getattr(report, "worker_id", "controller"),
        }
        if hasattr(report, "wasxfail"):
            row["wasxfail"] = report.wasxfail
        elif report.skipped and isinstance(report.longrepr, (list, tuple)):
            row["reason"] = report.longrepr[-1]
        self.reports.append(row)

    def pytest_sessionfinish(self, session, exitstatus):
        result = {"collected": session.testscollected, "exitstatus": int(exitstatus), "reports": self.reports}
        with self.path.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, separators=(",", ":"))

"""Distinguish a fresh zero from missing, stale, timed-out or failing evidence."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from python_call_coverage import inventory, measurement

from conftest import git_run, init_git_repo

SCRIPT = Path(__file__).with_name("python_call_coverage.py")
SOURCE = "def add(a, b): return a + b\ndef unused(): return 1\n"
TEST = """import unittest
from calc import add
class Cases(unittest.TestCase):
    def test_sum(self):
        self.assertEqual(add(-2, 3), 1)
"""


def run(repo, *extra, status=0):
    result = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--repo", str(repo), "--targets", "calc.py", *extra],
        timeout=30,
        capture_output=True,
        text=True,
    )
    assert result.returncode == status, (result.stdout, result.stderr)
    data = json.loads(result.stdout)
    assert data["informational_only"] is True
    assert data["commit"] == git_run(repo, "rev-parse", "HEAD").stdout.strip()
    assert data["status"] == ("measured" if status == 0 else "no_data")
    if status:
        assert {"objects", "called", "total"}.isdisjoint(data)
    return data


def test_measures_committed_functions_only_and_retains_equivalent_change(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={"calc.py": SOURCE, "tests/test_sample.py": TEST})
    target = repo / "calc.py"
    target.write_text("raise RuntimeError('dirty')\n")
    first = run(repo)
    assert first["total"] == 2 and first["called"] == 1
    assert [(x["name"], x["called"]) for x in first["objects"]] == [("add", True), ("unused", False)]
    assert first["objects"][0]["sha256"] == hashlib.sha256(SOURCE.encode()).hexdigest()
    assert first["passing_tests"] == ["test_sample.Cases.test_sum"]
    assert first["python"] and first["unit"] and first["adapter"] and first["origin"]
    target.write_text(SOURCE.replace("a + b", "b + a"))
    git_run(repo, "commit", "-qam", "equivalent")
    second = run(repo)
    assert (second["called"], second["total"]) == (1, 2)
    assert first["commit"] != second["commit"] and first["objects"][0]["sha256"] != second["objects"][0]["sha256"]
    (repo / "tests/test_sample.py").write_text(TEST.replace("add(-2, 3)", "1"))
    git_run(repo, "commit", "-qam", "no calls")
    zero = run(repo)
    assert zero["called"] == 0 and zero["total"] == 2


@pytest.mark.parametrize(
    "source, test, reason",
    [
        ("# nothing", TEST, "empty_target"),
        (SOURCE, "", "no_passing_tests"),
        (
            SOURCE,
            TEST.replace("self.assert", "import sys; sys.setprofile(None)\n        self.assert"),
            "profiler_interrupted",
        ),
        (SOURCE, TEST.replace("def test_sum", "@unittest.skip('skip')\n    def test_sum"), "no_passing_tests"),
        (SOURCE.replace("+", "-"), TEST, "baseline_failed"),
        (SOURCE, "import time\ntime.sleep(10)", "timeout"),
    ],
)
def test_no_grade_on_incomplete_measurement(tmp_path, source, test, reason):
    repo = init_git_repo(tmp_path / "subject", files={"calc.py": source, "tests/test_sample.py": test})
    extra = ["--timeout", "0.5"] if reason == "timeout" else []
    assert run(repo, *extra, status=5)["reason"] == reason


def test_no_stale_coverage_by_path_and_no_empty_or_malformed_counts(tmp_path):
    path = tmp_path / "calc.py"
    path.write_text(SOURCE)
    old = inventory(tmp_path.resolve(), ["calc.py"])
    path.write_text(SOURCE.replace("+", "-"))
    objects = inventory(tmp_path.resolve(), ["calc.py"])
    data = dict(
        commit="tip", objects=objects, success=True, complete=True, python="3.11.0", tests=["test_add"], called=[0]
    )
    assert measurement(data, "tip", objects)["called"] == 1
    for wrong in (
        None,
        {},
        dict(data, commit="old"),
        dict(data, objects=old),
        dict(data, objects=[]),
        dict(data, objects=[{**objects[0], "path": "other.py"}, objects[1]]),
        dict(data, objects=[{**objects[0], "line": True}, objects[1]]),
        dict(data, called=[True]),
        dict(data, called=[0, 0]),
        dict(data, called=[2]),
        dict(data, called=None),
        dict(data, tests=[]),
        dict(data, python=""),
    ):
        with pytest.raises(ValueError):
            measurement(wrong, "tip", objects)
    with pytest.raises(ValueError):
        inventory(tmp_path.resolve(), ["absent.py"])

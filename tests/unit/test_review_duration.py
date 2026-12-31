"""A projected comparison in one executed table row can support a blind v6 ballot."""

import ast
import json
import subprocess
import sys

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, discovery, findings, review_map

SOURCE = """from datetime import timedelta

def offset(value):
    return timedelta(seconds=abs(int(value)))
"""
CHECK = """import unittest
import clocklib

unit = 100
samples = [("0", True, 0), ("1", True, unit), ("-2", True, -2 * unit)]

class TimeTest(unittest.TestCase):
    def test_examples(self):
        for [arg, valid, want] in samples:
            if valid:
                got = clocklib.offset(arg).total_seconds() * 100
                self.assertEqual(
                    want, got,
                    "{} expected {}, got {}".format(arg, want, got))
"""


def subject(tmp_path, check=CHECK, source=SOURCE, path="test.py"):
    return init_git_repo(tmp_path / "repo", files={
        "clocklib/__init__.py": "from .measure import offset\n", "clocklib/measure.py": source, path: check,
    })


def packet(repo, version=6):
    return json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "2", "--timeout", "16", "--ballot-version", str(version),
    ]))["packet"]


@pytest.mark.parametrize("path", ["test.py", "tests/test_times.py"])
def test_duration_owner_uses_explicit_package_export_only_in_v6(tmp_path, path):
    repo = subject(tmp_path, path=path)
    for extended in (False, True, True):
        inventory = discovery.Inventory(tmp_path, contracts=extended)
        mapped = review_map.snapshot_map(repo, "HEAD", analyse=inventory.analyse)
        linked = discovery._linked_tests(mapped["areas"], mapped["edges"])
        assert linked == ({"clocklib/measure.py": {path: (1, 1)}} if extended else {})


def test_duration_failure_uses_the_executed_iteration(tmp_path):
    repo = subject(tmp_path)
    assert not packet(repo, 5)["selected"]
    p = packet(repo)
    assert p["selected"] == ["clocklib/measure.py"] and not p.get("preserve_behavior_from")
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    row, = p["options"]
    assert (row["component"], row["status"], row["test_line"]) == ("clocklib/measure.py::offset", "defect", 12)
    assert "offset('-2').total_seconds() * 100" in row["behavior"]
    assert "want = -200" in row["behavior"] and "got = 200.0" in row["behavior"]
    assert not p["relations"]


def test_duration_control_with_reversed_arguments_and_no_scaling(tmp_path):
    check = CHECK.replace("100", "1").replace(" * 1\n", "\n").replace("want, got,", "got, want,")
    repo = subject(tmp_path, check, SOURCE.replace("abs(int(value))", "int(value)"))
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    row, = packet(repo)["options"]
    assert row["status"] == "guarded" and "got = -2.0" in row["behavior"]


@pytest.mark.parametrize(("old", "new"), [
    ("if valid:", "if arg:"),
    ("if valid:", "if valid and arg:"),
    ("if valid:", "if valid:\n                arg = '0'"),
    ("got = clocklib.offset(arg)", "got = clocklib.offset(str(arg))"),
    ("clocklib.offset(arg)", "clocklib.offset(clocklib.echo(arg))"),
    ("clocklib.offset(arg)", "clocklib.offset(want)"),
    ("total_seconds()", "other()"),
    ("* 100", "* unit"),
    ("* 100", "* True"),
    ("* 100", "* 0"),
    ("self.assertEqual(", "got = 0\n                self.assertEqual("),
    ("want, got,", "want, want,"),
    ('"{} expected {}, got {}".format(arg, want, got)', "helper()"),
    ("def test_examples", "@unittest.skip('inactive')\n    def test_examples"),
    ("in samples:", "in reversed(samples):"),
    ("unittest.TestCase", "object"),
])
def test_duration_disallows_ambiguous_projections(old, new):
    assert not list(contract_probe.duration_checks(ast.parse(CHECK.replace(old, new))))


@pytest.mark.parametrize(("old", "new"), [
    ('("0", True, 0)', '("-2", True, -200)'),
    ('("-2", True,', '("-2", 1,'),
    ("-2 * unit", "False"),
    ("def test_examples", "def setUp(self): self.skipTest('skip')\n    def test_examples"),
    ("def test_examples", "def assertEqual(self, a, b, msg): raise AssertionError\n    def test_examples"),
    ("def test_examples", "def setUp(self): clocklib.offset = lambda s: None\n    def test_examples"),
])
def test_duration_unverified_call_does_not_borrow_the_previous_row(tmp_path, old, new):
    repo = subject(tmp_path, CHECK.replace(old, new))
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    p = packet(repo)
    assert not p["options"] and not p["relations"]


def test_duration_rejects_a_custom_projection_on_the_failing_row(tmp_path):
    source = SOURCE.replace("    return", """    class Alternate:
        def total_seconds(self):
            return 77.0
    if int(value) < 0:
        return Alternate()
    return""")
    repo = subject(tmp_path, source=source)
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    p = packet(repo)
    assert not p["options"] and not p["relations"]


def test_round_trip_through_a_second_function_cannot_identify_the_cause():
    nested = CHECK.replace("got = clocklib.offset(arg)", """first = clocklib.offset(arg)
                for short in (True, False):
                    text = clocklib.format_time(first, short)
                    got = clocklib.offset(text)""")
    assert not list(contract_probe.duration_checks(ast.parse(nested)))


def test_duration_limit_applies_before_replay():
    huge = CHECK.replace('[("0", True, 0), ("1", True, unit), ("-2", True, -2 * unit)]',
                         "[" + ", ".join(f"('{i}', True, {i})" for i in range(129)) + "]")
    assert not list(contract_probe.duration_checks(ast.parse(huge)))

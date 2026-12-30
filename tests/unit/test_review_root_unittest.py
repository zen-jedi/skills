"""Root unittest hints are local to blind v6 and require isolated confirmation."""

import json
import subprocess
import sys

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, findings, git_ops, review_map

SOURCE = """def paint(raw):
    return raw
"""
CHECK = """import unittest
from colors import paint

class Palette(unittest.TestCase):
    def test_examples(self):
        self.assertEqual(paint("blue"), "BLUE")
        self.assertEqual(paint("RED"), "RED")
"""


def subject(tmp_path, check=CHECK, name="test.py"):
    return init_git_repo(tmp_path / "repo", files={
        "colors.py": SOURCE,
        "other.py": SOURCE,
        name: check,
    })


def links(repo, directory, extended):
    inventory = discovery.Inventory(directory, contracts=extended)
    mapped = review_map.snapshot_map(repo, "HEAD", analyse=inventory.analyse)
    areas = mapped["areas"]
    assert not any("test" in area["roles"] for area in areas)
    return discovery._linked_tests(areas, mapped["edges"])


@pytest.mark.parametrize(("statement", "base"), [
    ("import unittest", "unittest.TestCase"),
    ("import unittest as ut", "ut.TestCase"),
    ("from unittest import TestCase", "TestCase"),
    ("from unittest import TestCase as Base", "Base"),
])
def test_only_extended_discovery_pairs_the_imported_owner(tmp_path, statement, base):
    check = CHECK.replace("import unittest", statement).replace("unittest.TestCase", base)
    repo = subject(tmp_path, check)
    assert not git_ops.is_test_path("test.py")
    assert not links(repo, tmp_path, False)
    for _ in range(2):
        assert links(repo, tmp_path, True) == {"colors.py": {"test.py": (1, 1)}}
    assert not links(repo, tmp_path, False)


@pytest.mark.parametrize(("name", "old", "new"), [
    ("src/test.py", "Palette", "Palette"),
    ("demo.py", "Palette", "Palette"),
    ("test.py", "import unittest", "import custom as unittest"),
    ("test.py", "import unittest", "from . import unittest"),
    ("test.py", "unittest.TestCase", "object"),
    ("test.py", "test_examples", "examples"),
    ("test.py", "def test_examples", "@unittest.skip('inactive')\n    def test_examples"),
    ("test.py", "class Palette", "@unittest.skip('inactive')\nclass Palette"),
    ("test.py", "self.assertEqual", "self.compare"),
    ("test.py", "paint(", "str("),
])
def test_name_without_a_linked_unittest_check_is_insufficient(tmp_path, name, old, new):
    assert old in CHECK
    assert not links(subject(tmp_path, CHECK.replace(old, new), name), tmp_path, True)


def packet(repo, version):
    return json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "1", "--timeout", "12", "--ballot-version", str(version),
    ]))["packet"]


def test_only_root_file_replays_a_real_assertion_without_reference(tmp_path):
    repo = subject(tmp_path)
    assert not packet(repo, 5)["selected"]
    result = packet(repo, 6)
    assert result["selected"] == ["colors.py"]
    assert result["mode"] == "blind" and not result.get("preserve_behavior_from")
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    defects = [v for v in result["options"] if v["status"] == "defect"]
    assert [v["component"] for v in defects] == ["colors.py::paint"]
    assert "test.py" in str(defects[0])
    assert not result["relations"]


@pytest.mark.parametrize("change", [
    '        self.skipTest("inactive")',
    '        return',
    '        paint = lambda raw: "wrong"',
    '        raise AssertionError("earlier failure")',
])
def test_a_link_cannot_credit_an_unreached_or_replaced_call(tmp_path, change):
    repo = subject(tmp_path, CHECK.replace("    def test_examples(self):", "    def test_examples(self):\n" + change))
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    result = packet(repo, 6)
    assert not [r for r in result["options"] + result["relations"] if r["status"] == "defect"]

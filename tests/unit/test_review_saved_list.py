"""Single-snapshot list evidence needs an unmodified return and an executed comparison."""

import json
import subprocess
import sys

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, findings, review_map

SOURCE = """def steps(count):
    return list(range(1, count))
"""
CHECK = """import unittest
import ladder

class Example(unittest.TestCase):
    def test_first(self):
        values = ladder.steps(3)
        self.assertEqual(values, [0, 1, 2])
"""


def subject(tmp_path, check=CHECK, source=SOURCE, path="test.py"):
    return init_git_repo(tmp_path / "repo", files={"ladder.py": source, path: check})


def links(repo, cache, extended=True):
    inventory = discovery.Inventory(cache, contracts=extended)
    mapped = review_map.snapshot_map(repo, "HEAD", analyse=inventory.analyse)
    return discovery._linked_tests(mapped["areas"], mapped["edges"])


@pytest.mark.parametrize("path", ["test.py", "tests/test_walk.py"])
def test_link_requires_extended_pairing_and_survives_cache(tmp_path, path):
    repo = subject(tmp_path, path=path)
    assert not links(repo, tmp_path, False)
    for _ in range(2):
        assert links(repo, tmp_path) == {"ladder.py": {path: (1, 1)}}
    assert not links(repo, tmp_path, False)


@pytest.mark.parametrize(("old", "new"), [
    ("self.assertEqual", "values = [1, 2]\n        self.assertEqual"),
    ("self.assertEqual", "values.append(4)\n        self.assertEqual"),
    ("self.assertEqual", "values[:] = [1]\n        self.assertEqual"),
    ("self.assertEqual", "if values:\n            self.assertEqual"),
    ("values = ladder", "if self.flag:\n            values = ladder"),
    ("values = ladder", "values = other = ladder"),
    ("steps(3)", "steps(3)[:]"),
    ("steps(3)", "steps(True)"),
    ("steps(3)", "steps(size())"),
    ("[0, 1, 2]", "[False, 1, 2]"),
    ("[0, 1, 2]", "[0, 1, variable]"),
    ("[0, 1, 2]", "[[0, 1], 2]"),
    ("[0, 1, 2]", "[" + "1," * 65 + "]"),
    ("(values,", "(other,"),
    ("def test_first", "@unittest.skip('unused')\n    def test_first"),
    ("unittest.TestCase", "object"),
])
def test_ambiguous_or_mutated_result_is_not_a_lead(tmp_path, old, new):
    assert not links(subject(tmp_path, CHECK.replace(old, new)), tmp_path)


def packet(repo, version=6):
    return json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "1", "--timeout", "16", "--ballot-version", str(version),
    ]))["packet"]


def test_only_replayed_list_mismatch_is_a_defect(tmp_path):
    repo = subject(tmp_path)
    assert packet(repo, 5)["selected"] == []
    data = packet(repo)
    assert data["selected"] == ["ladder.py"] and not data.get("preserve_behavior_from")
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    row, = data["options"]
    assert row["unittest_failure"] and row["status"] == "defect"
    assert (row["component"], row["line"], row["test_line"]) == ("ladder.py::steps", 1, 7)
    assert "Required [0, 1, 2], returned [1, 2]" in row["comparison"]


def test_matching_saved_list_is_a_verified_control(tmp_path):
    repo = subject(tmp_path, source=SOURCE.replace("range(1, count)", "range(count)"))
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    row, = packet(repo)["options"]
    assert (row["component"], row["status"]) == ("ladder.py::steps", "guarded")


@pytest.mark.parametrize("override", [
    "def setUp(self): self.skipTest('unavailable')",
    "def setUp(self): ladder.steps = lambda n: []",
    "def assertEqual(self, a, b): raise AssertionError",
    "def assertEqual(self, a, b): pass",
    "def assertEqual(self, a, b): super().assertEqual(list(a), b)",
    "def assertEqual(self, a, b): a.append(6); super().assertEqual(a, b)",
])
def test_unverified_comparisons_get_neither_pass_nor_failure(tmp_path, override):
    repo = subject(tmp_path, CHECK.replace("def test_first", override + "\n    def test_first"))
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    data = packet(repo)
    assert not data["options"] and not data["relations"]


def test_mutation_through_an_alias_before_the_real_comparison_is_inconclusive(tmp_path):
    check = CHECK.replace("    def test_first", """    @property
    def assertEqual(self):
        ladder.last.append(9)
        return super().assertEqual

    def test_first""")
    source = """def steps(count):
    global last
    last = list(range(count))
    return last
"""
    repo = subject(tmp_path, check, source)
    if not findings._namespace_works(repo, 8):
        pytest.skip("needs isolated replay")
    p = packet(repo)
    assert p["selected"] == ["ladder.py"]
    assert not p["options"] and not p["relations"]


def test_list_snapshot_uses_only_bounded_builtin_values():
    from lib.contract_probe import _integer_list

    class Opaque(list):
        def __iter__(self):
            raise AssertionError("must not inspect custom containers")

    values = [1, 2, 3]
    frozen = _integer_list(values)
    values.append(4)
    assert frozen == (1, 2, 3)
    assert _integer_list([]) == ()
    for unsupported in (Opaque([1]), (1,), [True], [1.0], [1 << 64], [[1]], [0] * 33, [10**17] * 9):
        assert _integer_list(unsupported) is None

"""Blind v6 needs a failed public comparison or a corroborated path contract."""

import ast
import json
import subprocess
import sys
from types import ModuleType

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, findings

TABLE = '''import unittest
from flags import flag

class TestColors(unittest.TestCase):
    def test_shades(self):
        cases = [(-1, ""), (2, "sky"), (5, "sea")]
        for index, wanted in cases:
            match = wanted
            actual = flag(index)
            self.assertEqual(match, actual)
'''
FLAGS = '''def flag(index):
    return {-1: "", 2: "sky", 5: "sand"}[index]
'''
PATH = '''from pathlib import Path

def locate(root, requested):
    """Resolve a relative path under the root.
    Return an absolute version of the requested path."""
    return str(Path(root) / Path(requested).name)
'''


def measure(tmp_path, source):
    path = tmp_path / "locations.py"
    path.write_text(source)
    module = ModuleType("locations")
    exec(compile(source, str(path), "exec"), vars(module))
    gaps = []
    return list(contract_probe.probe(module, path, tmp_path, None, gaps)), gaps


def test_absolute_path_needs_two_collisions_and_a_real_control(tmp_path):
    rows, gaps = measure(tmp_path, PATH)
    row, = rows
    assert not gaps and row["status"] == "defect" and row["measurement"] == "absolute_path"
    assert "left/leaf" in row["expression"] and "right/leaf" in row["expression"]
    assert row["expected"] == "root/left/leaf" and row["observed"] == "root/leaf"
    assert measure(tmp_path, PATH) == (rows, gaps)
    assert measure(tmp_path, PATH.replace(".name", "")) == ([], [])


@pytest.mark.parametrize("body", [
    "return str(Path(root) / ('leaf' if requested.startswith('left/') else requested))",
    "return str(Path(root) / 'left')", "return requested", "return Path(root) / 'leaf'",
    "return str(Path(root) / 'absent')", "raise RuntimeError",
])
def test_uncorroborated_paths_leave_a_gap(tmp_path, body):
    rows, gaps = measure(tmp_path, PATH.replace("return str(Path(root) / Path(requested).name)", body))
    assert not rows and len(gaps) == 1 and gaps[0]["name"] == "locate"


@pytest.mark.parametrize(("old", "new"), [
    ("Resolve", "Sometimes resolve"), ("Resolve", "Keep only the basename of"),
    ("a relative path", "a file"), ("under the root", "under another tree"),
    ("an absolute version", "a short version"), ("root, requested", "requested, root"),
    ("root, requested", "root, requested=None"), ("root, requested", "root, requested, **kw"),
    ("def locate", "@staticmethod\ndef locate"),
])
def test_ambiguous_contract_is_not_selected(old, new):
    source = PATH.replace(old, new)
    assert contract_probe.surface(ast.parse(source).body[-1], source) is None


@pytest.mark.parametrize(("old", "new"), [
    ("(2, \"sky\")", "(5, 'sky')"), ("(2, \"sky\")", "(True, 'sky')"),
    ("(5, \"sea\")", "(5, str('sea'))"), ("(5, \"sea\")", "(5, 's', 'x')"),
    ("(5, \"sea\")", "(5, '" + "a" * 129 + "')"), ("(-1, \"\")", "(2**9, '')"),
    ("match = wanted", "match = wanted.strip()"), ("index, wanted", "index, wanted, other"),
    ("flag(index)", "flag(index + 1)"), ("flag(index)", "flag(index, mode=True)"),
    ("assertEqual", "assertNotEqual"), ("match, actual", "match, actual.upper()"),
    ("flag(index)", "flag(index)\n            actual = 'sand'"),
    ("in cases:", "in reversed(cases):"), ("def test_shades", "@unittest.skip('later')\n    def test_shades"),
])
def test_reject_ambiguous_or_computed_tables(old, new):
    assert old in TABLE
    assert not list(contract_probe.unittest_tables(ast.parse(TABLE.replace(old, new))))


def test_table_size_is_bounded():
    tree = ast.parse(TABLE)
    call, var, line, reverse, values = next(contract_probe.unittest_tables(tree))
    assert (call.func.id, var, line, reverse, values) == ("flag", "actual", 10, True, {-1: "", 2: "sky", 5: "sea"})
    for n in (1, 33):
        tree.body[-1].body[0].body[0].value = ast.parse(repr([(i, "a") for i in range(n)]), mode="eval").body
        assert not list(contract_probe.unittest_tables(tree))


def packet(repo, version):
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    result = json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "2", "--timeout", "15", "--ballot-version", str(version),
    ]))["packet"]
    assert result["mode"] == "blind" and not result.get("preserve_behavior_from")
    return result


@pytest.mark.parametrize("table", [
    TABLE, TABLE.replace("match, actual", "actual, match").replace("match = wanted\n            ", "")
    .replace("actual, match", "actual, wanted"),
    TABLE.replace("import unittest", "import unittest\nimport warnings").replace(
        "self.assertEqual", 'warnings.filterwarnings("ignore")\n            self.assertEqual'),
])
def test_only_v6_follows_real_failed_loop_iteration_and_path(tmp_path, table):
    repo = init_git_repo(tmp_path / "subject", files={
        "flags.py": FLAGS, "tests/test_palette.py": table, "src/location/_core.py": PATH,
        "src/location/__init__.py": "",
    })
    assert not packet(repo, 5)["options"]
    result = packet(repo, 6)
    options = {o["component"]: o for o in result["options"] if o["status"] == "defect"}
    assert set(options) == {"flags.py::flag", "src/location/_core.py::locate"}
    flag = options["flags.py::flag"]
    assert flag["unittest_failure"] and "flag(5)" in flag["behavior"]
    assert "Required 'sea', returned 'sand'" in flag["comparison"]


@pytest.mark.parametrize("change", [
    "pass", "self.fail('unrelated')", "self.assertEqual = lambda *args: self.fail('different helper')",
    "self.skipTest('no evidence')",
])
def test_success_and_unrelated_failures_give_no_table_defect(tmp_path, change):
    tests = TABLE.replace("self.assertEqual(match", change + "\n            self.assertEqual(match")
    repo = init_git_repo(tmp_path / "subject", files={
        "flags.py": FLAGS.replace("sand", "sea"), "tests/test_palette.py": tests,
    })
    assert not any(o["status"] == "defect" for o in packet(repo, 6)["options"])


@pytest.mark.parametrize("override", [
    "raise AssertionError('unrelated')",
    "super().assertEqual('sky', 'red')",
])
def test_wrong_return_cannot_borrow_another_assertion(tmp_path, override):
    tests = TABLE.replace("    def test_", f"    def assertEqual(self, first, second):\n        {override}\n\n    def test_")
    tests = tests.replace('(-1, ""), (2, "sky"), (5, "sea")', '(5, "sea"), (2, "sky")')
    repo = init_git_repo(tmp_path / "subject", files={"flags.py": FLAGS, "tests/test_palette.py": tests})
    result = packet(repo, 6)
    assert "flags.py" in result["selected"]
    assert not any(o["status"] == "defect" for o in result["options"])

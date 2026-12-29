"""Recover only self-contained evidence when the blind snapshot is incomplete."""

import json
import subprocess
import sys
from types import ModuleType

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, discovery, findings

PARAMS = """import pytest
import missing
import missing.extra
from . import meter

@pytest.mark.parametrize("text, extra", [("yes", expensive()), ("ok", expensive())])
def test_rows(text, extra):
    assert meter.ready(text) is True
    assert extra.finished()
"""


def rows(tmp_path, monkeypatch, source=PARAMS, value='text == "yes"'):
    package = ModuleType("desk")
    module = ModuleType("desk.meter")
    path = tmp_path / "meter.py"
    module.__file__ = str(path)
    path.write_text(f"def ready(text): return {value}\n")
    exec(compile(path.read_text(), str(path), "exec"), vars(module))
    package.meter = module
    monkeypatch.setitem(sys.modules, "desk", package)
    (tmp_path / "test_meter.py").write_text(source)
    gaps = []
    return list(contract_probe.probe(module, path, tmp_path, "test_meter.py", gaps)), gaps


def test_literal_column_replays_without_evaluating_any_other_column(tmp_path, monkeypatch):
    result, gaps = rows(tmp_path, monkeypatch)
    item, = result
    assert item["name"] == "meter.ready" and item["test_line"] == 8
    assert item["expression"] == "meter.ready('ok')" and item["assertion_replay"]
    assert item["expected"] == "True" and item["observed"] == "False" and not gaps
    assert rows(tmp_path, monkeypatch, value="True") == ([], [])
    assert rows(tmp_path, monkeypatch, value="0") == ([], [])


@pytest.mark.parametrize(("old", "new"), [
    ("from . import meter", "from .. import meter"),
    ("from . import meter", "from . import another as meter"),
    ("import pytest", "import another as pytest"),
    ("import pytest", "import pytest\npytestmark = 'skipped'"),
    ("@pytest.mark", "@pytest.mark.xfail\n@pytest.mark"),
    ("text, extra", "extra, text"),
    ('])\ndef', '], indirect=True)\ndef'),
    ('("ok", expensive())', 'pytest.param("ok", expensive(), marks=pytest.mark.skip)'),
    ('("ok", expensive())', '(compute(), expensive())'),
    ('("ok", expensive())', '("ok", *rest)'),
    ("assert meter", "setup()\n    assert meter"),
    ("assert meter", "if extra: assert meter"),
    ("assert extra.finished()", "meter = extra"),
    ("ready(text)", "ready(text.strip())"),
    ("is True", "== True"),
])
def test_uncertain_parameterization_stays_unresolved(tmp_path, monkeypatch, old, new):
    assert old in PARAMS
    assert not rows(tmp_path, monkeypatch, PARAMS.replace(old, new, 1))[0]


def test_parameter_budget_counts_the_calls_that_passed(tmp_path, monkeypatch):
    source = PARAMS.replace('("yes", expensive())', ', '.join(['("yes", 0)'] * 32))
    assert rows(tmp_path, monkeypatch, source) == ([], [{"reason": "literal_assertion_budget"}])


def packet(repo, version=6):
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    return json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "2", "--timeout", "12", "--ballot-version", str(version),
    ]))


def test_assigned_result_has_to_reach_the_builtin_assertion_unchanged(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={
        "render.py": 'def paint(text, *, flag=True): return text.upper()\n',
        "tests/test_render.py": '''import unittest
from render import paint

class TestLabels(unittest.TestCase):
    def test_good_witness(self):
        word = "Mist"
        answer = paint(word, flag=False)
        self.assertEqual(answer, "mist")

    def test_reassigned(self):
        answer = paint("rain")
        answer = "wrong"
        self.assertEqual(answer, "RAIN")

    def test_unrelated(self):
        answer = paint("rain")
        self.assertEqual("a", "b")

    @unittest.expectedFailure
    def test_expected(self):
        answer = paint("snow")
        self.assertEqual(answer, "snow")

class TestOther(unittest.TestCase):
    def assertEqual(self, actual, expected):
        raise AssertionError

    def test_custom(self):
        answer = paint("ice")
        self.assertEqual(answer, "ice")
''',
    })
    assert not packet(repo, 5)["packet"]["options"]
    row, = packet(repo)["packet"]["options"]
    assert row["component"] == "render.py::paint" and row["test_line"] == 8
    assert row["unittest_failure"] and row["test"].endswith("::test_good_witness")
    assert "Required 'mist', returned 'MIST'" in row["comparison"]


def add_gitlink(repo, path):
    subprocess.run(["git", "update-index", "--add", "--cacheinfo", "160000", "1" * 40, path],
                   cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "gitlink"], cwd=repo, check=True)


def test_missing_test_gitlink_only_allows_independent_literal_examples(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={
        "slices.py": '''def cut(value):
    """
    >>> cut("ab")
    ['a', 'b']
    """
    return []

def display(value):
    """
    >>> display("ab")
    Letter(ab)
    """
    return {"letter": value}
''',
        "tests/test_slices.py": 'from slices import display\ndef test_display(): assert display("a") == {}\n',
    })
    add_gitlink(repo, "tests/vendor")
    (repo / "tests/vendor").mkdir()
    (repo / "tests/vendor/ignored.py").write_text("raise AssertionError")
    dest = tmp_path / "copy"
    dest.mkdir()
    assert findings._copy_snapshot(repo, "HEAD", dest) == "unsupported_snapshot_entry"
    assert not findings._copy_snapshot(repo, "HEAD", dest, omit_test_gitlinks=True)
    assert not (dest / "tests/vendor").exists()
    assert packet(repo, 5)["probe_diagnostics"]["unsupported_snapshot_entry"]
    out = packet(repo)
    row, = out["packet"]["options"]
    assert row["component"] == "slices.py::cut"
    assert out["probe_diagnostics"]["submodule"] and out["probe_diagnostics"]["partial_snapshot_unverified"]
    add_gitlink(repo, "src/vendor")
    assert packet(repo)["probe_diagnostics"]["unsupported_snapshot_entry"]


@pytest.mark.parametrize(("expr", "want", "got"), [
    ("list(cut('hi'))", "[]", "[1]"),
    ("cut(arg)", "True", "False"),
    ("cut('hi')", "abc", "'abc'"),
    ("cut('hi')", "True", "1"),
    ("cut('hi')", "{}", "dict()"),
    ("cut('hi')", "'a'", '"a"'),
])
def test_partial_snapshot_cannot_turn_presentation_into_a_defect(expr, want, got):
    row = dict(status="defect", name="slices.cut", expression=expr, expected=want, observed=got)
    assert not discovery._literal_doc_mismatch(row)

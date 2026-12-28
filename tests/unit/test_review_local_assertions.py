"""Blind v6 can recover independent equalities, never a pass for a missing suite."""

import doctest
import json
import subprocess
import sys
from types import ModuleType

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, example_probe, findings

CHECK = """import missing_test_dependency
import depot as shelf

def test_board():
    assert shelf.size("") == 0
    assert shelf.size("é") == 1
    assert shelf.size("East") == 4
"""
SOURCE = "def size(text): return int(bool(text))\n"


def replay(tmp_path, check=CHECK, code=SOURCE):
    path = tmp_path / "depot.py"
    path.write_text(code)
    (tmp_path / "test_board.py").write_text(check)
    module = ModuleType("depot")
    exec(compile(code, str(path), "exec"), vars(module))
    gaps = []
    rows = list(contract_probe.probe(module, path, tmp_path, "test_board.py", gaps))
    return rows, gaps


def test_replay_follows_the_assertions_in_order_and_stops_at_the_first_failure(tmp_path):
    rows, gaps = replay(tmp_path, CHECK + '    assert shelf.size("west") == 4\n')
    assert not gaps
    row, = rows
    assert row["name"] == "depot.size" and row["test_line"] == 7 and row["assertion_replay"]
    assert row["expression"] == "shelf.size('East')" and row["observed"] == "1" and row["expected"] == "4"
    assert replay(tmp_path, code="def size(text): return len(text)") == ([], [])


def test_direct_alias_and_failed_case_do_not_poison_independent_evidence(tmp_path):
    check = '''from depot import size as width

def test_bad():
    assert width(None) == 0

def test_width():
    assert width("sky") == 3
'''
    rows, gaps = replay(tmp_path, check, "def size(text): return min(1, len(text))")
    row, = rows
    assert row["expression"] == "width('sky')" and row["observed"] == "1"
    assert gaps == [{"reason": "literal_assertion_unavailable"}]


@pytest.mark.parametrize(("before", "after"), [
    ("import depot as shelf", "import other as shelf"),
    ("import depot as shelf", "from another import *\nimport depot as shelf"),
    ("import depot as shelf", "if enabled:\n    import depot as shelf"),
    ("import depot as shelf", "if enabled:\n    import another as shelf\nimport depot as shelf"),
    ("def test_board", "shelf = None\ndef test_board"),
    ("def test_board", "shelf.size = other\ndef test_board"),
    ("def test_board", "pytestmark = []\ndef test_board"),
    ("def test_board", "def setup_module(): pass\ndef test_board"),
    ("def test_board", "@pytest.mark.skip\ndef test_board"),
    ("def test_board", "@pytest.fixture(autouse=True)\ndef substitute(): pass\ndef test_board"),
    ("test_board()", "test_board(fixture)"),
    ("test_board()", "test_board(*, fixture=True)"),
    ("test_board()", "helper()"),
    ('shelf.size("")', 'shelf.size(make())'),
    ('shelf.size("")', 'shelf.size(**options)'),
    ('shelf.size("")', 'shelf.size("x", "y")'),
    ('assert shelf.size("")', 'assert ok or shelf.size("")'),
    ('== 0', '== False'),
    ('== 0', '== 0, "message"'),
    ('== 0', '== 0\n    return'),
    ('== 0', '== other'),
    ('== 0', 'is None'),
])
def test_no_guesses_about_collection_or_test_setup(tmp_path, before, after):
    assert before in CHECK
    assert replay(tmp_path, CHECK.replace(before, after)) == ([], [])


def test_bounded_calls_and_no_custom_comparison_or_display(tmp_path):
    check = "import depot\n" + "".join(
        f'def test_{i}(): assert depot.size("abc") == 3\n' for i in range(34)
    )
    rows, gaps = replay(tmp_path, check)
    assert len(rows) == 32 and gaps == [{"reason": "literal_assertion_budget"}]
    assert replay(tmp_path, code="""class Proxy:
    def __eq__(self, other): raise AssertionError
    def __repr__(self): raise AssertionError

def size(text): return Proxy()
""") == ([], [])


def test_rebinding_in_a_previous_call_stops_later_assertions(tmp_path):
    assert replay(tmp_path, code="""def size(text):
    global size
    size = lambda x: -1
    return 0
""") == ([], [])


def test_failed_collection_keeps_gap_and_binds_actual_export(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={
        "src/plaza/__init__.py": "from .engine import render\n",
        "src/plaza/engine.py": 'def render(data): return "x"\n',
        "src/plaza/decoy.py": 'def render(data): return ""\n',
        "tests/test_sign.py": '''import no_such_suite_dependency
import plaza

def test_blank():
    assert plaza.render({}) == ""
''',
    })
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")

    def packet(version):
        return json.loads(subprocess.check_output([
            sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
            "--budget", "1", "--timeout", "12", "--ballot-version", str(version),
        ]))

    assert not packet(5)["packet"]["options"]
    data = packet(6)
    assert data["probe_diagnostics"]["paired_tests_unavailable"] == 1
    row, = [r for r in data["packet"]["options"] if r["status"] == "defect"]
    assert row["component"] == "src/plaza/engine.py::render"
    assert row["test"] == "tests/test_sign.py" and row["test_line"] == 5
    assert "Suite collection failed" in row["comparison"] and "expected ''" in row["comparison"]
    assert not data["packet"].get("preserve_behavior_from")


def observed(call, want, value, *, witness=True):
    module = ModuleType("labels")
    module.__file__ = "/snapshot/labels.py"
    source = f'def tag(text):\n    """\n    >>> {call}\n    {want}\n    """\n    return {value!r}\n'
    exec(compile(source, module.__file__, "exec"), vars(module))
    test, = [t for t in doctest.DocTestFinder().find(module) if t.examples]
    runner = example_probe.Observer(True, witness=witness)
    runner.run(test, out=lambda _: None)
    return runner.rows[0]["status"]


@pytest.mark.parametrize(("call", "want", "value", "reason"), [
    ("print(tag('star'))", "★ # output", "★", "possible_output_annotation"),
    ("print(tag('star'))", "★", "★️", "ambiguous_presentation_selector"),
    ("print(tag('ity hall one'))", "City hall 1", "ity hall 1", "inconsistent_example_prefix"),
])
def test_uncertain_display_is_a_gap_not_a_guard(call, want, value, reason):
    assert observed(call, want, value) == reason
    assert observed(call, want, value, witness=False) == "defect"


@pytest.mark.parametrize(("call", "want", "value"), [
    ("tag('star')", "'★'", "★️"),
    ("print(tag('star'))", "★️", "★"),
    ("print(tag('star'))", "★", "☀️"),
    ("print(tag('star'))", "★ # note", "☀"),
    ("print(tag('star'))", "★ # 123", "★"),
    ("print(tag('star'))", "superstar", "star"),
    ("print(tag('city hall one'))", "City hall 1", "city hall 2"),
    ("print(tag('city hall one'))", "City hall 1", "ity hall 1"),
    ("print(tag('a'))", "a", "a️"),
])
def test_exact_literals_and_changed_content_keep_their_failure(call, want, value):
    assert observed(call, want, value) == "defect"

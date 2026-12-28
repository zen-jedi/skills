"""V6 evidence stays local, independently replayable and limited to the supported contract."""

import ast
import textwrap
from collections import OrderedDict
from types import ModuleType

import pytest

from lib import contract_probe, example_probe, review_packet


def run(tmp_path, source, test=None):
    path = tmp_path / "unit.py"
    path.write_text(textwrap.dedent(source))
    module = ModuleType("unit")
    exec(compile(path.read_bytes(), str(path), "exec"), vars(module))
    if test:
        (tmp_path / "test_unit.py").write_text(textwrap.dedent(test))
    gaps = []
    rows = list(contract_probe.probe(module, path, tmp_path, "test_unit.py" if test else None, gaps))
    return rows, gaps


def test_ordered_display_requires_actual_typed_pairs_in_order():
    mapping = OrderedDict([("a", 1), ("b", False)])
    got = repr(mapping) + "\n"

    def match(want, expr="pairs()", actual=got):
        return example_probe._ordered_display(expr, want, actual, ("pairs", mapping))

    for want in ("OrderedDict([('a', 1), ('b', False)])", "OrderedDict({'a': 1, 'b': False})"):
        assert match(want)
        assert not match(want, "print(pairs())")
        assert not match(want, "repr(pairs())")
        assert not match(want, actual="extra\n" + got)
        assert not example_probe._ordered_display("pairs()", want, got, ("pairs", dict(mapping)))
    for want in (
        "OrderedDict({'b': False, 'a': 1})",
        "OrderedDict({'a': True, 'b': False})",
        "OrderedDict({'a': 1, 'b': 0})",
        "OrderedDict({'a': 2, 'b': False})",
        "OrderedDict([('a', 1), ('a', 1), ('b', False)])",
        "OrderedDict({'a': 1, 'b': False, 'b': False})",
        "OrderedDict({'a': 1, 'b': f()})",
        "OrderedDict({**pairs})",
        "dict(a=1, b=False)",
    ):
        assert not match(want)


def test_plain_direct_result_only_and_v5_preserved():
    # A representation change is a coverage note, never an endorsed guarantee.
    import doctest

    module = ModuleType("record")
    path = "/snapshot/record.py"
    module.__file__ = path
    exec(
        compile("from collections import OrderedDict\ndef pairs(): return OrderedDict(a=1)", path, "exec"), vars(module)
    )
    for witness in (False, True):
        case = doctest.DocTestParser().get_doctest(
            ">>> pairs()\nOrderedDict([('a', 1)])\n", vars(module), "record.pairs", path, 0
        )
        runner = example_probe.Observer(True, witness=witness)
        try:
            runner.run(case, out=lambda _: None)
        finally:
            import sys

            sys.setprofile(None)
        equivalent = witness and repr(module.pairs()) != "OrderedDict([('a', 1)])"
        assert runner.rows[0]["status"] == (
            "representation_only"
            if equivalent
            else "guarded"
            if repr(module.pairs()) == "OrderedDict([('a', 1)])"
            else "defect"
        )


TABLE = """\
import pytest
from unavailable import other
from unit import fold

@pytest.mark.parametrize("input_, want", [("A", "a"), ("ab", "ab")])
def test_fold(input_, want):
    out, raw = fold(input_)
    assert out == want
    assert raw == input_
"""


def test_literal_table_is_an_assertion_not_a_passed_suite(tmp_path):
    rows, gaps = run(tmp_path, "def fold(x): return x, x", TABLE)
    assert not gaps
    (row,) = rows
    assert row["name"] == "unit.fold" and row["line"] == 1 and row["test_line"] == 5
    assert row["table_replay"] and row["status"] == "defect"
    assert row["observed"] == "'A'" and row["expected"] == "'a'"
    assert run(tmp_path, "def fold(x): return x.lower(), x", TABLE) == ([], [])


@pytest.mark.parametrize(
    "before,after",
    [
        ("from unit", "from elsewhere"),
        ("@pytest", "@pytest.mark.skip\n@pytest"),
        ("@pytest", "pytestmark = pytest.mark.skip\n@pytest"),
        ("@pytest", "fold = other\n@pytest"),
        ("@pytest", "def setup_function(): pass\n@pytest"),
        ("want):", "want, fixture):"),
        ("out == want", "out.lower() == want"),
        ('"a"', 'other("a")'),
        ("fold(input_)", "fold(input_.lower())"),
        ("want\n    assert", "want or other\n    assert"),
    ],
)
def test_no_table_with_ambiguous_binding_setup_or_dynamic_rows(tmp_path, before, after):
    assert before in TABLE
    assert run(tmp_path, "def fold(x): return x, x", TABLE.replace(before, after)) == ([], [])


def test_declarations_and_relations_are_distinct(tmp_path):
    rows, gaps = run(
        tmp_path,
        '''
        import datetime
        def label(value):
            """Clean a string. The output is always lowercase."""
            return value
        def when(year, week, day):
            """ISO week date. Some years have 53 weeks."""
            return datetime.date.fromisocalendar(year, min(52, week), day)
        def display(s):
            """Visible width of a string with ANSI codes."""
            return len(s)
        def crop(s, width):
            """Truncate a string with ANSI codes."""
            return s[:width + 1]
        def dump(value, encoding=None, errors=None) -> bytes:
            return value.encode()
        def load(value, encoding=None, errors=None) -> str:
            return value.decode()
        def internal(value, encoding=None, errors=None) -> str:
            """Only UTF-8 is supported."""
            return value.decode()
        def conventional(x):
            """Normalize an arbitrary string."""
            return x
    ''',
    )
    assert not gaps
    assert {r["name"] for r in rows if r["status"] == "defect"} == {"unit.label", "unit.when", "unit.display"}
    assert {r["name"] for r in rows if r["status"] == "relation"} == {"dump", "load", "crop"}
    assert all(r["contract_probe"] for r in rows)
    assert not list(contract_probe._contracts(ast.parse("def plain(a, b, c): pass").body[0]))


def test_control_required(tmp_path):
    rows, gaps = run(
        tmp_path,
        '''
        def count(x):
            """Visible length of a string with ANSI codes."""
            return -1
    ''',
    )
    assert rows == [] and gaps == [{"reason": "contract_control_failed", "name": "count"}]


def test_delimited_field_requires_runtime_failure_and_exact_origin(tmp_path):
    import sys

    source = """
def render(x):
    return x.replace('_', '-')

class Item:
    def __init__(self, text):
        self.code = 'v1'
        self.kind = render(text)
        self.other = self.kind

def parse_key(key):
    group, category = key.split('-')
    return group, category

def consume(text):
    record = Item(text)
    return parse_key(f"{record.code}-{record.kind}")
"""

    def observe(code, value="two_part"):
        path = tmp_path / "subject.py"
        path.write_text(code)
        module = ModuleType("subject")
        exec(compile(code, str(path), "exec"), vars(module))
        trace = contract_probe.FieldTrace(path, ast.parse(code))

        def profile(frame, event, arg):
            trace.capture(frame, event, arg)

        with pytest.raises(ValueError) as error:
            sys.setprofile(profile)
            try:
                module.consume(value)
            finally:
                sys.setprofile(None)
        return trace.failure(error.traceback, "test_subject.py::test_consume", tmp_path)

    row = observe(source)
    assert row["status"] == "relation" and row["name"] == "render"
    assert "render('two_part') -> 'two-part'" in row["expression"]
    assert "'v1-two-part'" in row["observed"] and "'v1-two_part'" in row["observed"]
    assert observe(source, "already-hyphenated") is None
    rebound = source.replace("return x.replace('_', '-')", "x = x.replace('_', '-')\n    return x")
    assert "render('two_part') -> 'two-part'" in observe(rebound)["expression"]
    for variant in (
        source.replace("record.kind}", "record.other}"),
        source.replace("self.code = 'v1'", "self.code = 'v-1'"),
        source.replace("record = Item(text)", "record = Item(text)\n    record.kind = 'new-value'"),
        source.replace("self.kind = render(text)", "self.kind = render(text)\n        self.kind = render(text)"),
        source.replace("record.kind}", "record.kind!s}"),
        source.replace("group, category = key.split('-')", "raise ValueError('oops')"),
    ):
        assert observe(variant) is None
    # A static regex and string template alone provide no execution evidence.
    assert run(tmp_path, source)[0] == []


def test_public_does_not_accept_inferred_relations():
    packet = dict(
        ballot_version=6,
        mode="blind",
        vote_format="independent-v1",
        options=[],
        topics=[],
        clues=[],
        inferred_contracts=True,
        relations=[dict(component="m.py::codec", line=2, status="defect", behavior="codec")],
    )
    prompt = review_packet.prompt(packet)
    assert "PUBLIC never includes R" in prompt
    import json

    result = review_packet.expand(
        packet, json.dumps(dict(packet=review_packet.packet_id(packet), accept=["PUBLIC"], omit=[], gaps=[]))
    )
    assert not result["findings"]


def test_width_limit_cites_only_a_selected_direct_caller(tmp_path, monkeypatch):
    from types import SimpleNamespace

    source = '''
from .views import crop

def format_cell(data, columns):
    """columns : int, optional
    The width of the returned row. The text must stay within this bound.
    """
    return crop(data, columns) if columns else data
'''
    item = dict(path="pkg/views.py", name="crop", measurement="limit")
    report = dict(sha="abc", selected=["pkg/views.py", "pkg/grid.py"])
    monkeypatch.setattr(review_packet, "run_git", lambda *a, **kw: SimpleNamespace(stdout=source))
    assert "format_cell returns crop(data, columns)" in review_packet._caller_bound(tmp_path, report, item)
    for before, after in [(".views", ".unrelated"), ("data, columns) if", "data, 5) if"),
                          ("within this bound", "readable")]:
        body = source.replace(before, after)
        monkeypatch.setattr(review_packet, "run_git", lambda *a, body=body, **kw: SimpleNamespace(stdout=body))
        assert review_packet._caller_bound(tmp_path, report, item) == ""
    report["selected"] = ["pkg/views.py"]
    assert review_packet._caller_bound(tmp_path, report, item) == ""


def test_peer_measurements_require_a_unique_matching_contract(tmp_path):
    source = '''
        def serialize(data: str) -> str:
            """Escape a string. Runs of non-alphanumeric/. characters are replaced."""
            return data.replace(".", "-")
    '''
    (bad,), _ = run(tmp_path, source)
    (good,), _ = run(tmp_path, source.replace('data.replace(".", "-")', 'data'))
    bad["path"], good["path"] = "app/new.py", "app/old.py"
    assert good["status"] == "sample"
    assert "app/old.py:" in review_packet._peer_evidence(bad, [bad, good])
    assert review_packet._peer_evidence(good, [bad, good]) == ""
    assert review_packet._peer_evidence(bad, [bad, good, dict(good, path="app/third.py")]) == ""
    for override in (
        dict(declaration=["different"]), dict(path="other/old.py"), dict(status="defect"),
        dict(expected="'other'"), dict(expression="other()"), dict(observed="'other'"),
    ):
        assert review_packet._peer_evidence(bad, [bad, {**good, **override}]) == ""


CALENDAR = """\
from datetime import date, timedelta
from unit import covers
from unavailable import external

def test_edge():
    a = date(2025, 1, 1)
    b = date(2025, 1, 2)
    assert covers(a, b, timedelta(days=-1))
"""


def test_isolated_calendar_assertion_does_not_need_the_suite(tmp_path):
    code = "def covers(a, b, delta): return abs(b - a) <= delta"
    rows, gaps = run(tmp_path, code, CALENDAR)
    (row,) = rows
    assert not gaps and row["calendar_replay"] and row["test_line"] == 8
    assert row["observed"] == "False" and row["expected"] == "True"
    assert "datetime.timedelta(days=-1)" in row["expression"]
    assert run(tmp_path, code.replace("<= delta", "<= abs(delta)"), CALENDAR) == ([], [])
    assert run(tmp_path, "def covers(*args): return 0", CALENDAR) == ([], [])


@pytest.mark.parametrize(("old", "new"), [
    ("from unit", "from other"),
    ("def test_edge", "@skip\ndef test_edge"),
    ("def test_edge", "pytestmark = skip\ndef test_edge"),
    ("def test_edge", "def setup_module(): pass\ndef test_edge"),
    ("def test_edge", "date = other\ndef test_edge"),
    ("test_edge()", "test_edge(fixture)"),
    ("days=-1", "days=external()"),
    ("days=-1", "days=True"),
    ("assert covers", "assert False\n    assert covers"),
    ("assert covers", "assert True or covers"),
    ("from datetime", "from other"),
])
def test_isolated_calendar_check_rejects_incomplete_bindings(tmp_path, old, new):
    assert run(tmp_path, "def covers(*args): return False", CALENDAR.replace(old, new)) == ([], [])

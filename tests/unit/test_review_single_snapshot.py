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


def test_delimited_field_requires_accepted_capture_and_rejecting_consumer(tmp_path):
    source = r"""
        import re
        pattern = re.compile(r"(?P<kind>basic|two-part)")
        def convert(x): return x
        class Item:
            def __init__(self, text):
                if match := pattern.fullmatch(text):
                    self.kind = convert(match.group("kind"))
        def parse_key(key):
            group, category = key.split("-")
            return group, category
        def consume(text):
            record = Item(text)
            return parse_key(f"{record.code}-{record.kind}")
    """
    rows, gaps = run(tmp_path, source)
    assert not gaps
    (row,) = rows
    assert row["status"] == "relation" and row["name"] == "convert"
    assert "two-part" in row["expression"] and "ValueError" in row["observed"]
    for variant in (
        source.replace("record.kind", "record.count"),
        source.replace("two-part", "two_part"),
        source.replace('key.split("-")', 'key.split("-", 1)'),
        source.replace("return x", "return x.replace('-', '_')"),
    ):
        assert run(tmp_path, variant)[0] == []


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

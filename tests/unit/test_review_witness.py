"""The v6 reviewer must distinguish displayed records, measured values and delegation."""

import doctest
from types import ModuleType

import pytest

from lib import discovery, example_probe, review_intervention, review_packet


def observe(source, extended=True):
    module = ModuleType("catalog.entry")
    module.__file__ = "/snapshot/catalog/entry.py"
    exec(compile(source, module.__file__, "exec"), vars(module))
    test, = [doc for doc in doctest.DocTestFinder().find(module) if doc.examples]
    observer = example_probe.Observer(True, witness=extended)
    observer.run(test, out=lambda _: None)
    return observer.rows


TEXT = '''
def fold(value):
    """
    >>> key = "ÅB"
    >>> assert fold(key) == "Åb"
    """
    return value.lower()
'''


def test_exact_exception_witness_preserves_unicode_and_rejects_legacy():
    row, = observe(TEXT)
    assert row["status"] == "defect" and row["line"] == 5
    assert row["expression"] == r"fold('\xc5B')"
    assert "U+00C5" in review_packet._string_comparison(row)
    assert observe(TEXT, False)[0]["status"] == "example_error"
    assert observe(TEXT.replace('fold(key) == "Åb"', '"Åb" == fold("ÅB")'))[0]["status"] == "defect"
    assert not observe(TEXT.replace('return value.lower()', 'return "Åb"'))


@pytest.mark.parametrize("statement", [
    'assert fold(key) != "åb"',
    'assert fold(key) == key',
    'assert fold(key).upper() == "x"',
    'assert fold(key) == "x", "msg"',
    'assert fold(key) == "x" and True',
    'assert fold(fold(key)) == "x"',
    'assert fold(key) == "x" == key',
])
def test_arbitrary_assertions_are_not_oracles(statement):
    assert observe(TEXT.replace('assert fold(key) == "Åb"', statement))[0]["status"] == "example_error"


def test_an_internal_assertion_error_is_not_a_failed_comparison():
    assert observe(TEXT.replace("return value.lower()", "raise AssertionError"))[0]["status"] == "example_error"


RECORD = '''
class Card:
    def __init__(self, key=None, size=1):
        self.key = key
        self.size = size

    def __repr__(self):
        return "Card(key={}, size={})".format(self.key, self.size)

    def update(self, key):
        """
        >>> Card().update('book2')
        Card(key='book2',
             size=1)
        """
        return Card(key)
'''


def test_display_only_requires_exact_instance_data_and_render():
    assert observe(RECORD)[0]["status"] == "representation_only"
    assert observe(RECORD, False)[0]["status"] == "defect"


@pytest.mark.parametrize(("old", "new"), [
    ("return Card(key)", "return Card(key.upper())"),
    ("return Card(key)", "return Card(key, True)"),
    ("return Card(key)", "return Card(key, '1')"),
    ("return Card(key)", "print('note'); return Card(key)"),
    ("return Card(key)", "return Card(key, 9)"),
    ("size={}", "size=9"),
    ("Card(key='book2',", "Card(key='book3',"),
    ("Card(key='book2',", "Card(key='book2', key='book2',"),
    ("self.key = key", "self.key = key; self.extra = 1"),
    ("Card().update('book2')", "repr(Card().update('book2'))"),
])
def test_never_coerce_values_or_ignore_extra_output(old, new):
    assert observe(RECORD.replace(old, new))[0]["status"] != "representation_only"


def test_conflicting_input_requires_a_matching_fixture_and_successful_controls(tmp_path, monkeypatch):
    monkeypatch.setattr(example_probe, "ROOT", tmp_path)
    tests = tmp_path / "tests"
    tests.mkdir()
    fixture = tests / "test_entry.py"
    source = RECORD.replace("key='book2'", "key='!book3'").replace("return Card(key)", "return Card('!' + key.lstrip('!'))")
    assert observe(source)[0]["status"] == "defect"
    control = '''
from catalog import entry
@pytest.mark.parametrize("word", ["book3", "!book3"])
def test_update(word):
    card = entry.Card().update(word)
    assert card.key == "!book3"
'''
    fixture.write_text(control)
    assert observe(source)[0]["status"] == "conflicting_example"
    assert observe(source.replace("key.lstrip('!')", "key"))[0]["status"] == "defect"
    for changed in [control.replace('"book3",', '"book2",'), control.replace("card.key", "card.other"),
                    control.replace("from catalog", "from misc")]:
        fixture.write_text(changed)
        assert observe(source)[0]["status"] == "defect"


def case_rows():
    return [dict(status="defect", path="names.py", line=i + 1, name=name, observed=value,
                 case_transfer=[value, value.lower()])
            for i, (name, value) in enumerate([("group", "NY"), ("label", "QUICK"), ("both", "UK:FAST")])]


def run_cases(monkeypatch, expression):
    module = ModuleType("names")
    source = f"""
def group(s):
    return s
def label(s):
    return s
def both(s):
    a, b = s.split(':')
    return {expression}
"""
    exec(compile(source, "/snapshot/names.py", "exec"), vars(module))
    monkeypatch.setattr(review_intervention, "_load", lambda _: (module, None))
    before = vars(module).copy()
    rows = case_rows()
    links = review_intervention._case_trials(rows)
    assert vars(module) == before
    assert review_intervention._case_trials(rows[::-1]) == (
        [[0, [2, 1], ["UK", "FAST"]]] if links else []
    )
    assert vars(module) == before
    return links


def test_only_the_jointly_reproduced_caller_stays_unresolved(monkeypatch):
    links = run_cases(monkeypatch, "group(a) + ':' + label(b)")
    assert links == [[2, [0, 1], ["UK", "FAST"]]]
    monkeypatch.setattr(discovery, "_isolated", lambda *a, **k: {"output": links})
    rows, gaps = case_rows(), []
    discovery._case_gaps(None, rows, 8, gaps)
    assert [r["name"] for r in rows] == ["group", "label"]
    assert gaps[0]["replays"] == 2 and gaps[0]["reason"] == "ambiguous_delegation"


@pytest.mark.parametrize("expression", [
    "s", "group(a) + ':' + b", "group(a) + '-' + label(b)",
    "group(a) + ':' + label(b).upper()", "(label(b), s.lower() if group(a).islower() else s)[1]",
])
def test_no_delegation_for_coincidence_or_independent_error(monkeypatch, expression):
    assert not run_cases(monkeypatch, expression)


@pytest.mark.parametrize("second", [None, [], [[2, [0, 1], ["UK", "NO"]]], [[2, [1, 1], ["UK", "FAST"]]]])
def test_unavailable_unstable_or_invalid_interventions_keep_all_rows(monkeypatch, second):
    first = [[2, [0, 1], ["UK", "FAST"]]]
    replies = iter([first if not second else second, second])
    monkeypatch.setattr(discovery, "_isolated", lambda *a, **k: {"output": next(replies)})
    rows, gaps = case_rows(), []
    discovery._case_gaps(None, rows, 8, gaps)
    assert rows == case_rows()


@pytest.mark.parametrize("correct_first", [True, False])
def test_partial_case_change_needs_a_matching_remaining_component(monkeypatch, correct_first):
    module = ModuleType("names")
    source = """
def group(s):
    return s
def label(s):
    return s
def both(s):
    a, b = s.split(':')
    return group(a) + ':' + label(b)
"""
    name = "group" if correct_first else "label"
    source = source.replace(f"def {name}(s):\n    return s", f"def {name}(s):\n    return s.lower()")
    exec(compile(source, "/snapshot/names.py", "exec"), vars(module))
    monkeypatch.setattr(review_intervention, "_load", lambda _: (module, None))
    rows = case_rows()
    rows.pop(0 if correct_first else 1)
    rows[-1]["case_actual"] = "uk:FAST" if correct_first else "UK:fast"
    links = review_intervention._case_trials(rows)
    assert links == [[1, [0], ["FAST" if correct_first else "UK"]]]
    monkeypatch.setattr(discovery, "_isolated", lambda *a, **k: {"output": links})
    discovery._case_gaps(None, rows, 8, [])
    assert len(rows) == 1 and rows[0]["name"] != "both"

"""A wrapper's mismatch is ambiguous only with a matching declared direct replay."""

import doctest
from types import ModuleType

import pytest

from lib import example_probe

SOURCE = '''
from enum import IntEnum
class Style(IntEnum):
    OFF = 0
    UP = 1

def transform(items, style=Style.OFF):
    return list(items)

def convert(items, style=Style.OFF):
    """This is a wrapper around transform(items, style=Style.UP).

    >>> values = ['ab']
    >>> convert(values)
    ['AB']
    """
    return transform(items, style | Style.UP)
'''


def observe(source, *, extended=True):
    module = ModuleType("palette")
    module.__file__ = "/snapshot/palette.py"
    exec(compile(source, module.__file__, "exec"), vars(module))
    test, = [doc for doc in doctest.DocTestFinder().find(module) if doc.examples]
    observer = example_probe.Observer(True, witness=extended)
    result = observer.run(test, out=lambda _: None)
    assert result.failed == 1
    row, = observer.rows
    return row["status"]


def test_exact_documented_call_keeps_uncertainty_local_to_v6():
    assert observe(SOURCE) == "ambiguous_delegation"
    assert observe(SOURCE, extended=False) == "defect"


@pytest.mark.parametrize("body", [
    "return transform(items, Style.OFF)",
    "return list(transform(items, Style.UP))",
    "return transform(['xy'], Style.UP)",
    "transform(items, Style.UP); return transform(items, Style.UP)",
    "out = transform(items, Style.UP); out.append('x'); return out",
    "return ['ab']",
])
def test_wrapper_disagreement_does_not_erase_an_independent_fault(body):
    assert observe(SOURCE.replace("return transform(items, style | Style.UP)", body)) == "defect"


@pytest.mark.parametrize(("old", "new"), [
    ("wrapper around", "sometimes calls"),
    ("style=Style.UP).", "style=Style.OFF)."),
    ("style=Style.UP).", "style=Style.MISSING)."),
    ("style=Style.UP).", "style=Style.UP())."),
    ("return list(items)", "return ['AB'] if type(style) is Style else list(items)"),
    ("return list(items)", "return list(items) if type(style) is int else 1/0"),
])
def test_uncorroborated_documentation_cannot_change_attribution(old, new):
    assert observe(SOURCE.replace(old, new)) == "defect"

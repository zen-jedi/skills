"""Distinguish an observable doctest mismatch from a primary attribution."""

import doctest
from types import ModuleType
from unittest.mock import patch

import pytest

from lib.example_probe import Observer


def last(tmp_path, source, *, extended=True):
    subject = ModuleType("example")
    path = tmp_path / "example.py"
    path.write_text(source)
    subject.__file__ = "/snapshot/example.py"
    exec(compile(source, subject.__file__, "exec"), vars(subject))
    (example,) = doctest.DocTestFinder().find(subject.check, "example.check", module=subject, globs=vars(subject))
    observer = Observer(True, witness=extended)
    with patch("lib.example_probe.Path", return_value=path):
        observer.run(example)
    return observer.rows[-1]["status"]


MESSAGE = '''
def check():
    """
    >>> check()
    Traceback (most recent call last):
        ...
    ValueError: original
    """
    raise ValueError("updated")
'''


def test_same_exception_text_gap_does_not_hide_a_different_exception(tmp_path):
    assert last(tmp_path, MESSAGE) == "unconfirmed_exception_text"
    assert last(tmp_path, MESSAGE, extended=False) == "defect"
    assert last(tmp_path, MESSAGE.replace("raise ValueError", "raise KeyError")) == "defect"
    assert last(tmp_path, MESSAGE.replace('raise ValueError("updated")', "return 1")) == "defect"


BYTES = '''
def check(text) -> bytes:
    """
    >>> check('z')
    b'z'
    >>> check(123)
    '123'
    """
    return str(text).encode()
'''


def test_bytes_conflict_requires_exact_value_annotation_and_a_guard(tmp_path):
    assert last(tmp_path, BYTES) == "conflicting_representation"
    assert last(tmp_path, BYTES, extended=False) == "defect"
    assert last(tmp_path, BYTES.replace(" -> bytes", "")) == "defect"
    assert last(tmp_path, BYTES.replace("b'z'", "'z'")) == "defect"
    assert last(tmp_path, BYTES.replace("'123'", "'abc'")) == "defect"


MAPPED = '''
def project(key):
    return key.upper()

def check(fn, data):
    """
    >>> view = check(project, {'sun': 1})
    >>> view
    {'Sun': 1}
    """
    return {fn(k): v for k, v in data.items()}
'''


@pytest.mark.parametrize("display", [True, False])
def test_callback_must_explain_the_entire_observation(tmp_path, display):
    source = MAPPED if display else MAPPED.replace("view = ", "").replace("    >>> view\n", "")
    assert last(tmp_path, source) == "ambiguous_delegation"
    assert last(tmp_path, source, extended=False) == "defect"
    assert last(tmp_path, source.replace("fn(k): v", "fn(k): v+1")) == "defect"
    assert last(tmp_path, source.replace("fn(k):", "k.upper():")) == "defect"

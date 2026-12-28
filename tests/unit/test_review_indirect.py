"""Only identify a documented owner when its own value is implicated."""

import doctest
from types import ModuleType

import pytest

from lib import example_probe


def observe(source, name, *, extended=True):
    module = ModuleType("render")
    module.__file__ = "/snapshot/render.py"
    exec(compile(source, module.__file__, "exec"), vars(module))
    # A public alias may sort ahead of the definition in the module.
    test, = doctest.DocTestFinder().find(vars(module)[name], name="render." + name,
                                        module=module, globs=vars(module))
    observer = example_probe.Observer(True, witness=extended)
    observer.run(test)
    row, = observer.rows
    return row


ALIAS = '''
def canonical(value):
    """
    >>> public("foo")
    "foo "
    """
    return value

public = canonical
'''


def test_direct_alias_needs_the_actual_declared_function_and_the_new_ballot():
    row = observe(ALIAS, "canonical")
    assert row["status"] == "defect" and row["string_example"]
    assert row["name"] == "render.canonical"
    assert observe(ALIAS, "canonical", extended=False)["status"] == "unconfirmed_mismatch"


@pytest.mark.parametrize("binding", [
    "def public(value): return canonical(value)",
    "def public(value): return value",
    "public = lambda v: canonical(v).upper()",
])
def test_matching_output_or_indirect_calls_do_not_bind_an_alias(binding):
    row = observe(ALIAS.replace("public = canonical", binding), "canonical")
    assert row["status"] == "unconfirmed_mismatch" and "string_example" not in row


FACTORY = '''
from collections import namedtuple
Field = namedtuple("Field", "delimiter")
Spec = namedtuple("Spec", "first rest")

def spec(delimiter):
    """
    >>> fmt = spec("/"); render(["red", "green"], style=fmt) == "red/green"
    True
    """
    return Spec(Field(delimiter), Field("-"))

def render(cells, style):
    return style.rest.delimiter.join(cells)
'''


def test_factory_needs_consumer_replay_and_a_changed_result():
    row = observe(FACTORY, "spec")
    assert row["status"] == "defect"
    assert "fmt.rest.delimiter" in row["factory_example"]
    assert "returned 'red-green'" in row["factory_example"]
    assert "factory_example" not in observe(FACTORY, "spec", extended=False)
    fixed = FACTORY.replace('Field("-")', "Field(delimiter)")
    assert observe(fixed, "spec")["status"] == "guarded"


@pytest.mark.parametrize(("old", "new"), [
    ("style.rest.delimiter.join(cells)", "'-'.join(cells)"),
    ("Field(delimiter),", "Field('!'),"),
    ("red/green", "other/text"),
])
def test_ambiguous_or_unrepairable_factories_are_withheld(old, new):
    source = FACTORY.replace(old, new)
    row = observe(source, "spec")
    assert row["status"] == "ambiguous_delegation" and "factory_example" not in row


def test_multiple_discrepant_peers_do_not_select_one_arbitrarily():
    source = FACTORY.replace("first rest", "first rest third").replace('Field("-")', 'Field("-"), Field("-")')
    assert observe(source, "spec")["status"] == "ambiguous_delegation"


def test_reverting_the_field_must_restore_the_observed_failure():
    unstable = FACTORY.replace("return style.rest.delimiter.join(cells)", """
    render.calls = getattr(render, "calls", 0) + 1
    return ("-" if render.calls <= 2 else "/").join(cells)
    """)
    assert observe(unstable, "spec")["status"] == "ambiguous_delegation"


IDENTITY = '''
EMPTY = object()
def marker(value):
    """
    >>> marker(0) is EMPTY
    True
    """
    return object()
'''


def test_identity_compares_the_actual_return_with_the_documented_singleton():
    row = observe(IDENTITY, "marker")
    assert row["status"] == "defect" and "distinct from EMPTY" in row["identity_check"]
    assert "identity_check" not in observe(IDENTITY, "marker", extended=False)
    assert observe(IDENTITY.replace("return object()", "return EMPTY"), "marker")["status"] == "guarded"
    opposite = IDENTITY.replace(" is EMPTY", " is not EMPTY").replace("    True", "    False")
    assert observe(opposite, "marker")["observed"] == "True"


def test_no_identity_detail_for_nested_call_or_rebound_reference():
    nested = IDENTITY.replace("marker(0)", "marker(int('0'))")
    assert "identity_check" not in observe(nested, "marker")
    rebound = IDENTITY.replace("return object()", "global EMPTY\n    EMPTY = object()\n    return object()")
    assert observe(rebound, "marker")["status"] == "unconfirmed_mismatch"

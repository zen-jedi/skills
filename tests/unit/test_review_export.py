"""A package facade can locate an implementation. Only replay and votes can confirm it."""

import doctest
import json
import subprocess
import sys
from types import ModuleType

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, example_probe, findings, review_map, review_packet

API = "src/fleet/formatting.py"
TEST = "tests/test_signs.py"


def subject(tmp_path, exports, check="import fleet as f\n\ndef test_gate():\n    assert f.sign('red') == 'RED'\n"):
    return init_git_repo(tmp_path / "subject", files={
        API: "def sign(s):\n    return s\n",
        "src/fleet_extra/__init__.py": "def sign(s):\n    return s\n",
        "src/fleet/other.py": "def sign(s):\n    return s.upper()\n",
        "src/fleet/boards/__init__.py": "from ..formatting import sign\n",
        "src/fleet/__init__.py": exports + "\n",
        TEST: check,
    })


def links(repo, inventory):
    mapped = review_map.snapshot_map(repo, "HEAD", analyse=inventory.analyse)
    return discovery._linked_tests(mapped["areas"], mapped["edges"])


@pytest.mark.parametrize("exports", [
    "from .formatting import sign",
    "from fleet.formatting import sign as sign",
    "from .boards import sign",
])
def test_package_binding_is_a_v6_only_hint_even_with_cache(tmp_path, exports):
    repo = subject(tmp_path, exports)
    assert links(repo, discovery.Inventory(tmp_path)) == {}
    for cached in (False, True):
        inventory = discovery.Inventory(tmp_path, contracts=True)
        assert links(repo, inventory) == {API: {TEST: (1, 1)}}
        assert bool(inventory.hits) is cached


@pytest.mark.parametrize("exports", [
    "from .formatting import sign as mark",
    "from .formatting import *",
    "from .formatting import sign\nfrom .other import sign",
    "from .formatting import sign\nsign = None",
    "from .formatting import sign\ndel sign",
    "if False:\n    from .formatting import sign",
    "def later():\n    from .formatting import sign",
    "from .unknown import sign",
    "from fleet_extra import sign",
    "from ..fleet_extra import sign",
    "from fleet import sign",
])
def test_no_guessing_an_implementation(tmp_path, exports):
    assert not links(subject(tmp_path, exports), discovery.Inventory(None, contracts=True))


def packet(repo, version):
    raw = subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "1", "--timeout", "8", "--ballot-version", str(version),
    ])
    return json.loads(raw)["packet"]


def test_facade_only_reaches_the_traced_owner(tmp_path):
    repo = subject(tmp_path, "from .formatting import sign")
    assert not packet(repo, 5)["selected"]
    data = packet(repo, 6)
    assert data["selected"] == [API] and not data.get("preserve_behavior_from")
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    row, = [x for x in data["options"] if x["status"] == "defect"]
    assert row["component"] == API + "::sign"
    assert row["test"].startswith(TEST + "::test_gate")
    assert row["comparison"] == "sign('red') -> 'red' (expected 'RED')"


def test_runtime_replacement_is_not_the_selected_owner(tmp_path):
    repo = subject(tmp_path, "from .formatting import sign", """
import fleet
fleet.sign = lambda s: 'blue'

def test_gate():
    assert fleet.sign('red') == 'RED'
""")
    data = packet(repo, 6)
    assert data["selected"] == [API]
    assert not [x for x in data["options"] if x["status"] == "defect"]


def observe(arg, expected, body="return seq", *, witness=True):
    module = ModuleType("boxes")
    module.__file__ = "/snapshot/boxes.py"
    src = f'def peel(seq):\n    """\n    >>> peel({arg})\n    {expected}\n    """\n    {body}\n'
    exec(compile(src, module.__file__, "exec"), vars(module))
    test, = [t for t in doctest.DocTestFinder().find(module) if t.examples]
    observer = example_probe.Observer(True, witness=witness)
    observer.run(test, out=lambda _: None)
    return observer.rows[0]


@pytest.mark.parametrize(("arg", "want", "body", "detail"), [
    ("['x']", "'x'", "return seq", "Required str 'x'. Both runs returned list ['x']"),
    ("(7,)", "7", "return seq", "Required int 7. Both runs returned tuple (7,)"),
    ("['x']", "['x']", "return seq[0]", "Required list ['x']. Both runs returned str 'x'"),
])
def test_singleton_direction_is_bound_to_the_actual_result(arg, want, body, detail):
    assert detail in observe(arg, want, body)["singleton_comparison"]
    assert "singleton_comparison" not in observe(arg, want, body, witness=False)


@pytest.mark.parametrize(("arg", "want", "body"), [
    ("['x']", "['x']", "return seq"),
    ("['x']", "'z'", "return seq"),
    ("['x', 'y']", "'x'", "return seq"),
    ("[1]", "True", "return seq"),
    ("[1]", "1", "return [True]"),
    ("['x']", "'x'", "print('noise'); return seq"),
    ("list('x')", "'x'", "return seq"),
    ("['x']", "'x'", "return type('Proxy', (list,), {})(seq)"),
    ("['x']", "'x'", "return type('Proxy', (), {'__repr__': lambda self: repr(seq)})()"),
])
def test_no_typed_evidence_from_coincidence_or_custom_displays(arg, want, body):
    assert "singleton_comparison" not in observe(arg, want, body)


def test_explicit_disagreement_still_withholds_the_singleton(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={"boxes.py": '''def peel(seq):
    """
    >>> peel(["x"])
    'x'
    """
    return seq
'''})
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    data = packet(repo, 6)
    assert "Required str 'x'. Both runs returned list ['x']" in review_packet.prompt(data)
    key, = [f"P{i}" for i, r in enumerate(data["options"], 1) if r.get("singleton_example")]
    reply = {"packet": review_packet.packet_id(data), "accept": [], "omit": [], "gaps": [key + ": unclear"]}
    assert not review_packet.expand(data, json.dumps(reply))["findings"]
    reply.update(accept=[key], gaps=[])
    accepted, = review_packet.expand(data, json.dumps(reply))["findings"]
    assert accepted["component"] == "boxes.py::peel" and accepted["provenance"] == "replayed"


@pytest.mark.parametrize(("want", "actual"), [
    ("[(1, 2), ..., (5, 6)]", "[(1, 2), (2, 3), (3, 4), (5, 6)]"),
    ("(1, ..., 3, 4)", "(1, 2, 3, 4)"),
])
def test_elision_records_uncertainty_only_in_extended_review(want, actual):
    assert observe("[]", want, "return " + actual)["status"] == "abbreviated_sequence"
    assert observe("[]", want, "return " + actual, witness=False)["status"] == "defect"


@pytest.mark.parametrize(("want", "actual"), [
    ("[1, ..., 3]", "[1, 2, 4]"),
    ("[1, ..., 3]", "[True, 2, 3]"),
    ("[1, ..., 3]", "(1, 2, 3)"),
    ("[1, ..., 3]", "[1, 3]"),
    ("[1, '...', 3]", "[1, 2, 3]"),
    ("[1, ..., ..., 3]", "[1, 2, 3, 4]"),
    ("[1, ..., 3]", "[1, 2, 3, 5]"),
    ("[1, ..., 3]", "[1, 2, 3]  # note"),
    ("[1, ..., 3]", "[1, value, 3]"),
])
def test_abbreviation_does_not_override_a_literal_failure(want, actual):
    assert not example_probe._abbreviated_sequence(doctest.Example("f()", want), actual + "\n")


def test_explicit_exact_doctest_and_noisy_return_keep_their_mismatch():
    example = doctest.Example("f()", "[1, ..., 3]", options={doctest.ELLIPSIS: False})
    assert not example_probe._abbreviated_sequence(example, "[1, 2, 3]\n")
    assert observe("[]", "[1, ..., 3]", "print('note'); return [1, 2, 3]")["status"] == "defect"

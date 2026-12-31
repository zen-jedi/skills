"""Blind v6 numeric rows require an executed equality on the resolved owner."""

import ast
import json
import subprocess
import sys

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, discovery, findings, review_map

OWNER = "scales/_read.py"
TABLE = "tests/test_examples.py"
SOURCE = """def magnitude(raw):
    return abs(float(raw))
"""
CHECK = """import pytest
from scales import magnitude

@pytest.mark.parametrize(('raw', 'want'), [
    ('-7', -7),
    ('+2', 2),
    ('-1.5', -1.5),
    ('0', -0.0),
])
def test_rows(raw, want):
    assert magnitude(raw) == want
"""


def subject(tmp_path, check=CHECK, source=SOURCE):
    return init_git_repo(tmp_path / "repo", files={
        OWNER: source,
        "scales/__init__.py": "from ._read import magnitude\n",
        "other.py": "def magnitude(raw): return 0\n",
        TABLE: check,
    })


def observe(repo, version=6):
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    out = subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "1", "--timeout", "12", "--ballot-version", str(version),
    ])
    return json.loads(out)["packet"]


@pytest.mark.parametrize("fields", ["'raw, want'", "('raw', 'want')", "['raw', 'want']"])
def test_numeric_table_links_public_import_to_definition_only_in_extended_inventory(tmp_path, fields):
    check = CHECK.replace("('raw', 'want')", fields)
    repo = subject(tmp_path, check)
    for enabled in (False, True, True, False):
        inventory = discovery.Inventory(tmp_path, contracts=enabled)
        mapped = review_map.snapshot_map(repo, "HEAD", analyse=inventory.analyse)
        linked = discovery._linked_tests(mapped["areas"], mapped["edges"])
        assert linked == ({OWNER: {TABLE: (1, 1)}} if enabled else {})
    # No offline inference from the decorator, even with a direct import.
    assert not list(contract_probe._table(ast.parse(check).body[-1], {"magnitude": "magnitude"}))


@pytest.mark.parametrize(("old", "new"), [
    ("'-7', -7", "'+2', -7"),
    ("'-7', -7", "'-7', True"),
    ("'-7', -7", "'-7', None"),
    ("'-7', -7", "'-7', 1e400"),
    ("'-7', -7", "'-7', 1+2"),
    ("'-7', -7", "'-7', -variable"),
    ("'-7', -7", "'-7', 3j"),
    ("'-7', -7", "'-7', " + "9" * 140),
    ("'-7', -7", "'-7', 'seven'"),
    ("'-7', -7", "value(), -7"),
    ("('-7', -7),", "('-7', -7)," * 30),
    ("('-7', -7)", "pytest.param('-7', -7)"),
    ("('raw', 'want')", "('want', 'raw')"),
    ("])", "], indirect=True)"),
    ("== want", "!= want"),
    ("== want", "== round(want)"),
    ("magnitude(raw)", "magnitude(raw.strip())"),
    ("assert magnitude", "assert False\n    assert magnitude"),
])
def test_inexact_numeric_tables_supply_no_direct_oracle(old, new):
    assert old in CHECK
    assert not list(contract_probe.direct_tables(ast.parse(CHECK.replace(old, new))))


def test_numeric_tables_replay_real_input_and_compare_numbers_by_value(tmp_path):
    repo = subject(tmp_path)
    assert OWNER not in observe(repo, 5)["selected"]
    packet = observe(repo)
    assert packet["selected"] == [OWNER] and not packet.get("preserve_behavior_from")
    rows = packet["options"]
    assert {r["component"] for r in rows} == {OWNER + "::magnitude"}
    assert {r["comparison"] for r in rows if r["status"] == "defect"} == {
        "magnitude('-7') -> 7.0 (expected -7)", "magnitude('-1.5') -> 1.5 (expected -1.5)",
    }
    assert {r["comparison"] for r in rows if r["status"] == "guarded"} == {
        "magnitude('+2') -> 2.0 (expected 2)", "magnitude('0') -> 0.0 (expected -0.0)",
    }


@pytest.mark.parametrize("suffix", [
    "pytestmark = pytest.mark.skip(reason='skip')",
    "pytestmark = pytest.mark.xfail(reason='known')",
    "def magnitude(raw): return 42",
])
def test_skipped_or_replaced_execution_is_not_numeric_evidence(tmp_path, suffix):
    repo = subject(tmp_path, CHECK + "\n" + suffix + "\n")
    assert not observe(repo)["options"]


def test_last_import_replaces_the_owner_and_only_the_actual_definition_is_reported(tmp_path):
    repo = subject(tmp_path, CHECK + "\nfrom other import magnitude\n")
    packet = observe(repo)
    assert packet["selected"] == ["other.py"]
    assert {r["component"] for r in packet["options"]} == {"other.py::magnitude"}
    assert any(r["status"] == "defect" for r in packet["options"])


@pytest.mark.parametrize("value", ["False", "float('inf')", "float('nan')", "type('Weight', (int,), {})(6)"])
def test_opaque_or_nonfinite_result_stays_unresolved(tmp_path, value):
    repo = subject(tmp_path, source="def magnitude(raw): return " + value + "\n")
    assert not observe(repo)["options"]


def test_runtime_param_replacement_cannot_supply_an_undeclared_expectation(tmp_path):
    hook = """
def mutate(fn):
    rows = fn.pytestmark[0].args[1]
    rows[:] = [('0', 33)]
    return fn
test_rows = mutate(test_rows)
"""
    assert not observe(subject(tmp_path, CHECK + hook))["options"]

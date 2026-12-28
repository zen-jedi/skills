"""Blind v6 discovery needs an executable assertion and the actual snapshot module."""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, discovery, findings, review_map

API = "src/placards/__init__.py"
TEST = "tests/test_signs.py"
CHECK = '''
import pytest
from placards import render

@pytest.mark.parametrize(("raw", "wanted"), [("é", "E"), ("X", "X")])
def test_examples(raw, wanted):
    assert render(raw) == wanted
'''


def subject(tmp_path, check=CHECK):
    return init_git_repo(tmp_path / "repo", files={
        API: "def render(word):\n    return word\n",
        "src/other/__init__.py": "def render(word):\n    return word.lower()\n",
        TEST: check,
    })


def packet(repo, version):
    out = subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "1", "--timeout", "8", "--ballot-version", str(version),
    ])
    return json.loads(out)["packet"]


@pytest.mark.parametrize("fields", ['"raw, wanted"', '("raw", "wanted")', '["raw", "wanted"]'])
def test_resolved_table_pairs_the_imported_owner_only(tmp_path, fields):
    repo = subject(tmp_path, CHECK.replace('("raw", "wanted")', fields))
    for contracts in (False, True, True):
        inventory = discovery.Inventory(tmp_path, contracts=contracts)
        mapped = review_map.snapshot_map(repo, "HEAD", analyse=inventory.analyse)
        links = discovery._linked_tests(mapped["areas"], mapped["edges"])
        assert links == ({API: {TEST: (1, 1)}} if contracts else {})


@pytest.mark.parametrize(("old", "new"), [
    ('("raw", "wanted")', '("wanted", "raw")'),
    ('("raw", "wanted")', '("raw", variable)'),
    ('("é", "E")', '("é", compute())'),
    ('("é", "E")', 'pytest.param("é", "E", marks=pytest.mark.skip)'),
    ('])', '], indirect=True)'),
    ("== wanted", "!= wanted"),
    ("== wanted", "== wanted.lower()"),
    ("render(raw)", "render(raw.upper())"),
    ("assert render", "assert True\n    assert render"),
])
def test_ambiguous_tables_do_not_supply_a_direct_oracle(old, new):
    assert old in CHECK
    assert not list(contract_probe.direct_tables(ast.parse(CHECK.replace(old, new))))


def test_parameterized_checks_replay_and_preserve_literal_operands(tmp_path):
    repo = subject(tmp_path)
    assert API not in packet(repo, 5)["selected"]
    after = packet(repo, 6)
    assert after["selected"] == [API]
    assert not after.get("preserve_behavior_from")
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    defect, = [o for o in after["options"] if o["status"] == "defect"]
    assert defect["component"] == API + "::render"
    assert defect["comparison"] == "render('é') -> 'é' (expected 'E')"
    assert any(o["status"] == "guarded" and o["component"] == defect["component"] for o in after["options"])


@pytest.mark.parametrize("change", [
    "pytestmark = pytest.mark.skip(reason='not active')",
    "def render(raw): return 'something else'",
])
def test_skipped_and_rebound_calls_do_not_confirm_defects(tmp_path, change):
    repo = subject(tmp_path, CHECK + "\n" + change + "\n")
    assert not [o for o in packet(repo, 6)["options"] if o["status"] == "defect"]


@pytest.mark.parametrize("path", [
    "coast/math/__init__.py", "src/coast/math/__init__.py", "coast/math.py", "src/coast/math.py",
])
def test_namespace_leaf_keeps_stdlib_and_relative_imports_distinct(tmp_path, path):
    code = '''import math
from . import reference

def edge(n):
    """
    >>> edge(4)
    2
    """
    return math.isqrt(n) + reference.offset
'''
    repo = init_git_repo(tmp_path / "repo", files={
        path: code,
        str(Path(path).parent / "reference.py"): "offset = 1\n",
    })
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    assert not [o for o in packet(repo, 5)["options"] if o["status"] == "defect"]
    defect, = [o for o in packet(repo, 6)["options"] if o["status"] == "defect"]
    assert defect["component"] == path + "::edge" and "observed '3'" in defect["behavior"]


def test_no_wrong_origin_fallback_to_loaded_stdlib(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={"math/__init__.py": "def root(x): return x\n"})
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    assert discovery._probe(repo, "math/__init__.py", 8, True, witness=True)["error"] == "module_origin_mismatch"

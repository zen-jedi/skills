"""Single-snapshot assertion provenance and explicit two-snapshot input coverage."""

import ast
import json
import subprocess
import sys

from conftest import LCB_ENTRYPOINT, git_run, init_git_repo
from lib import boundary_probe, findings, review_intervention, review_preservation


def packet(root, *options):
    raw = subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", root, "review", "packet",
        "--ref", "HEAD", "--budget", "1", "--timeout", "8", "--ballot-version", "6", *options,
    ])
    result = json.loads(raw)
    if not findings._namespace_works(root, 20):
        assert result["probe_diagnostics"]["isolation_unavailable"]
        return None
    return {row["component"]: row for row in result["packet"]["options"] if row["status"] == "defect"}


def test_direct_identity_does_not_change_static_ranking():
    source = """\
assert read(1) == 1
assert read(2) is not None
assert False is read(3)
assert read(4) is other
assert read(5) is not 3
assert read(6) is None is other
assert nested(read(7)) is True
assert read(8) is False; assert False
"""
    tree = ast.parse(source)
    assert [call.lineno for call, _ in boundary_probe.direct_assertions(tree, source.splitlines())] == [1]
    assert [(call.lineno, type(op)) for call, _, op in boundary_probe.direct_comparisons(tree, source.splitlines())] == [
        (1, ast.Eq), (2, ast.IsNot), (3, ast.Is)
    ]


def test_identity_failure_needs_the_exact_executed_call(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={
        "catalog.py": (
            "def query(key): raise LookupError(key)\n"
            "def flag(key): return 1\n"
            "def lookup(key): return None\n"
            "def check(key): return False\n"
            "def valid(key): return key\n"
        ),
        "test_catalog.py": (
            "import pytest\nfrom catalog import query as fetch, flag, lookup, check, valid\n"
            "def test_assignment():\n    assert fetch('B') is not None\n"
            "def test_flag():\n    assert True is flag('A')\n"
            "def test_key():\n    assert lookup('C') is not None\n"
            "def test_gate():\n    assert check('D') is not False\n"
            "def test_later():\n    assert valid(False) is not None\n    assert False\n"
            "def test_nested():\n    assert str(valid(1)) is None\n"
            "@pytest.mark.xfail\ndef test_known():\n    assert valid('x') is None\n"
        ),
    })
    rows = packet(repo)
    if rows is None:
        return
    assert set(rows) == {f"catalog.py::{name}" for name in ("flag", "query", "lookup", "check")}
    assert "raised LookupError" in rows["catalog.py::query"]["behavior"]
    assert "returned None" in rows["catalog.py::lookup"]["behavior"]
    assert "returned 1" in rows["catalog.py::flag"]["behavior"]


def test_bounded_inputs_and_inert_binary_results():
    class Opaque(bytes):
        def __repr__(self):
            raise AssertionError("custom bytes must never be rendered")

    assert review_intervention._literal_result((b"x", b"")) == "(b'x', b'')"
    assert review_intervention._literal_result(Opaque(b"x")) is None
    assert review_intervention._literal_result(b"x" * 129) is None
    assert review_intervention._literal_result(b"\xff" * 32) is None
    node = ast.parse("def run(x, codec=None, errors=None): return x").body[0]
    calls = review_preservation._calls("run", node, ["run('a:b')"])
    assert calls[0] == "('a:a:b',)"
    assert len(calls) == len(set(calls)) <= 48
    assert any(type(a[0]) is bytes and a[1:] == ("utf-16-le",) for a in map(ast.literal_eval, calls))


def test_reference_checks_each_changed_function_without_project_names(tmp_path):
    source = r'''
def scrub(text):
    return text.replace("++", "+")
def render(value, encoding="utf-8"):
    return value.encode(encoding)
def range_end(row, col, page):
    if not 0 <= col <= 17:
        raise ValueError
    return page
def width(text):
    return len(text.split("\x1b")[0])
def stable(text):
    return text
'''
    repo = init_git_repo(tmp_path / "subject", files={"helpers.py": source})
    ref = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    (repo / "helpers.py").write_text(
        source.replace('replace("++", "+")', 'replace("++", "++")')
        .replace("encode(encoding)", "encode()").replace("<= 17", "< 17")
        .replace(r'.split("\x1b")[0]', "").replace("    return text\n", "    pass; return text\n")
    )
    git_run(repo, "commit", "-qam", "three transformations, one threshold and a no-op")
    blind = packet(repo)
    if blind is None:
        return
    assert blind == {}
    rows = packet(repo, "--preserve-behavior-from", ref)
    assert set(rows) == {f"helpers.py::{n}" for n in ("scrub", "render", "range_end", "width")}
    assert all(ref in row["behavior"] for row in rows.values())
    assert "raises ValueError" in rows["helpers.py::range_end"]["comparison"]

"""Only a replayed assertion in the collected item can credit an unnamed API."""

import ast

import pytest
from test_review_unittest_runner import ballot

from conftest import init_git_repo
from lib import discovery
from lib.contract_probe import item_checks

PLAIN = """def fee(value, scale):
    return value * scale
"""
WRAPPED = """from functools import wraps

def observe(fn):
    @wraps(fn)
    def wrapper(*args, **kw):
        return fn(*args, **kw)
    return wrapper

@observe
""" + PLAIN
FACTORY = """from ledger import fee
TABLE = {2: 6.0}
BASE = 3

def make(scale):
    def run():
        expected = TABLE[scale]
        assert fee(BASE, scale=scale) == expected
    return run

test_standard = make(2)
"""
CASES = """import pytest
from ledger import fee

@pytest.mark.parametrize("left,right", [(3, 2)])
def test_standard(left, right):
    assert fee(left, right) == 6
"""


def rows(tmp_path, source, suite):
    repo = init_git_repo(tmp_path / "repo", files={"ledger.py": source, "tests/test_ledger.py": suite})
    packet = ballot(repo)
    return [r for r in packet["options"] + packet["relations"] if r.get("test")]


@pytest.mark.parametrize("source,suite,line", [(PLAIN, FACTORY, 8), (WRAPPED, CASES, 6)])
@pytest.mark.parametrize("operation,status", [("*", "guarded"), ("+", "defect")])
def test_bound_item(tmp_path, source, suite, line, operation, status):
    row, = rows(tmp_path, source.replace("value * scale", f"value {operation} scale"), suite)
    assert row["component"] == "ledger.py::fee" and row["test_line"] == line
    assert row["status"] == status and not row.get("unittest_failure")


@pytest.mark.parametrize("body", [
    "return 7", "return fn(*args, **kw) + 1", "return fn(*reversed(args))",
    "fn(*args, **kw); return fn(*args, **kw)", "raise AssertionError()",
    "fn(*args, **kw); raise AssertionError()",
])
def test_missing_transformed_or_ambiguous_calls(tmp_path, body):
    source = WRAPPED.replace("return fn(*args, **kw)", body).replace("value * scale", "value + scale")
    assert not rows(tmp_path, source, CASES)


@pytest.mark.parametrize("suite", [
    FACTORY.replace("from ledger import fee", "def fee(value, scale): return 7"),
    FACTORY.replace("TABLE = ", "import pytest\npytestmark = pytest.mark.xfail(strict=True)\nTABLE = "),
    FACTORY.replace("TABLE = ", "import pytest\npytestmark = pytest.mark.skip\nTABLE = "),
    FACTORY.replace("    return run", "        assert False\n    return run"),
    FACTORY.replace("TABLE[scale]", "float('nan')"),
    FACTORY.replace("TABLE[scale]", "TABLE[scale] if scale else 1"),
])
def test_unrelated_outcome_or_untrusted_oracle(tmp_path, suite):
    assert not rows(tmp_path, PLAIN, suite)


def test_item_hints_never_rank_files():
    area = {"path": "tests/unrelated.py", "item_assertions": [18]}
    assert discovery._saved_lines([area]) == {area["path"]: [18]}
    assert discovery._linked_tests([area], [], standalone=True) == {}


@pytest.mark.parametrize("change", [
    "fee(left, right) == 6 or True", "fee(left, right) == 6 == 6",
    "fee(left, right) == 6; assert False", "fee(left, right) == 1e999",
    "fee(left, other) == 6", "fee(*values) == 6", "fee(left, right) == literal()",
])
def test_no_indirect_comparisons(change):
    suite = CASES.replace("fee(left, right) == 6", change)
    assert not list(item_checks(ast.parse(suite), suite.splitlines()))

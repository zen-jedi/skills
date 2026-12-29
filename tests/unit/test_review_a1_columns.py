"""Blind A1 evidence needs a documented direction, stable indexing and two reversed labels."""

import ast
import json
import subprocess
import sys
from types import ModuleType

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, findings

DOC = "Convert numeric row/col notation to an Excel cell reference string in A1 notation."
SOURCE = '''def address(row, col, row_abs=False, col_abs=False):
    """Convert numeric row/col notation to an Excel cell reference string in A1 notation."""
    letters = ""
    index = col + 1
    while index > 0:
        index, digit = divmod(index - 1, 26)
        letters += chr(65 + digit)
    return letters + str(row + 1)
'''


def measure(tmp_path, source):
    path = tmp_path / "grid.py"
    path.write_text(source)
    module = ModuleType("grid")
    exec(compile(source, str(path), "exec"), vars(module))
    gaps = []
    return list(contract_probe.probe(module, path, tmp_path, None, gaps)), gaps


@pytest.mark.parametrize(("source", "call"), [
    (SOURCE, "address(0, 27)"),
    (SOURCE.replace(", row_abs=False, col_abs=False", "").replace(DOC, "Return an A1 cell reference.")
     .replace("col + 1", "col").replace("row + 1", "row"), "address(1, 28)"),
    (SOURCE.replace("row, col,", "column, row,").replace("index = col +", "index = column +"), "address(27, 0)"),
])
def test_a1_rollover_is_bound_to_actual_coordinates(tmp_path, source, call):
    rows, gaps = measure(tmp_path, source)
    row, = rows
    assert not gaps and row["measurement"] == "a1_columns" and row["status"] == "defect"
    assert row["name"] == "grid.address" and call in row["expression"]
    assert row["expected"] == "['AB1', 'AC1']" and row["observed"] == "['BA1', 'CA1']"
    assert measure(tmp_path, source.replace("return letters", "return letters[::-1]")) == ([], [])


@pytest.mark.parametrize("doc", [
    "", "Return coordinates from an A1 cell reference.", "Return a cell reference.",
    "Convert an A1 address to numeric row and column.", "Return an A1 cell range.",
    "Return an A1 cell address. May reverse letters.", "Return an A1 cell reference. Only for a custom alphabet.",
    "Return a string in R1C1 notation instead of A1 notation.", "Return an A1 cell reference. " + "x" * 600,
])
def test_ambiguous_or_inverse_documentation_supplies_no_contract(doc):
    source = SOURCE.replace(DOC, doc)
    assert contract_probe.surface(ast.parse(source).body[0], source) is None


@pytest.mark.parametrize("parameters", [
    "row, col=0", "row, col, scale=False", "y, x", "row, col, /", "row, col, *args",
    "row, col, row_abs=False, col_abs=True", "row, col, row_abs=0, col_abs=False",
    "row, col, wrap=False, upper=False", "row, col, *, style=None",
])
def test_unrelated_or_ambiguous_signature_is_not_selected(parameters):
    source = SOURCE.replace("row, col, row_abs=False, col_abs=False", parameters)
    assert contract_probe.surface(ast.parse(source).body[0], source) is None


@pytest.mark.parametrize("alternative", [
    "if col == 1: return 'D2'", "if col == 25: return 'Y1'", "if col == 26: return 'AX1'",
    "if col == 28: return 'AC1'", "if col == 28: return 'DA1'", "if col == 28: return 'CA2'",
    "if col == 27: return None", "if col == 27: return '$BA$1'", "if col == 28: return 'X' * 1024",
    "if col == 28: raise ValueError", "if col == 28: raise SystemExit",
])
def test_one_reversal_or_failed_control_is_a_gap(tmp_path, alternative):
    source = SOURCE.replace('letters = ""', alternative + '\n    letters = ""')
    rows, gaps = measure(tmp_path, source)
    assert not rows and len(gaps) == 1
    assert gaps[0]["name"] == "address"
    assert gaps[0]["reason"] in {"contract_control_failed", "contract_measurement_unavailable"}


def test_v6_selects_a_documented_module_without_tests_or_history(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={"grid.py": SOURCE})
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")

    def packet(version):
        return json.loads(subprocess.check_output([
            sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
            "--budget", "1", "--timeout", "15", "--ballot-version", str(version),
        ]))["packet"]

    assert not packet(5)["options"]
    result = packet(6)
    assert result["mode"] == "blind" and not result.get("preserve_behavior_from")
    assert result["selected"] == ["grid.py"]
    option, = result["options"]
    assert option["component"] == "grid.py::address" and "A1 notation" in option["comparison"]
    assert "AB1" in option["comparison"] and "BA1" in option["comparison"]

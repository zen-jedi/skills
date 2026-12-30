"""Blind spreadsheet checks distinguish column production from address assembly."""

import ast
import json
import subprocess
import sys
from types import ModuleType

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, findings, review_packet


def measure(tmp_path, source):
    path = tmp_path / "sheet.py"
    path.write_text(source)
    module = ModuleType("sheet")
    exec(compile(source, str(path), "exec"), vars(module))
    gaps = []
    rows = list(contract_probe.probe(module, path, tmp_path, None, gaps))
    return rows, gaps


LETTERS = '''def encode(position, alphabet):
    """Convert a column number to A1 notation. Use uppercase ASCII letters. One-based."""
    left, right = divmod(position - 1, 26)
    return alphabet[right] + alphabet[left - 1:left]
'''
HELPER = '''def letters(value):
    left, right = divmod(value - 1, 26)
    return (chr(64 + left) if left else "") + chr(65 + right)
'''
EXCEL = HELPER + '''
def show(row, column):
    """Convert row/column to Excel cell address.
    :param row: row starting at 1
    :param column: column starting at 1 for column 'A'
    """
    text = letters(column)
    return text[::-1] + str(row)
'''
PAIR = HELPER + '''
def col_row_to_a1(col, row):
    return letters(col)[::-1] + str(row)

def a1_to_col_row(text):
    return {"col": {"A1": 1, "AA1": 27, "AB1": 28, "AC1": 29}[text], "row": 1}
'''


def test_column_only_uses_documented_alphabet_and_two_positions(tmp_path):
    rows, gaps = measure(tmp_path, LETTERS)
    row, = rows
    assert not gaps and row["measurement"] == "a1_letters" and row["status"] == "defect"
    assert "encode(28" in row["expression"] and "encode(29" in row["expression"]
    assert row["observed"] == "['BA', 'CA']" and row["expected"] == "['AB', 'AC']"
    fixed = LETTERS.replace("alphabet[right] + alphabet[left - 1:left]", "alphabet[left - 1:left] + alphabet[right]")
    assert measure(tmp_path, fixed) == ([], [])


@pytest.mark.parametrize(("old", "new"), [
    ("One-based", "Zero-based"), ("uppercase ASCII", "lowercase ASCII"),
    ("One-based", "One-based only when enabled"), ("One-based", "Reversed one-based"),
    ("A1 notation", "a label"), ("column number", "row number"),
    ("position, alphabet", "position, alphabet=None"), ("position, alphabet", "position, *, alphabet"),
    ("position, alphabet", "position, alphabet, padding=False"),
])
def test_alphabet_without_a_positive_contract_is_not_enough(old, new):
    source = LETTERS.replace(old, new)
    assert contract_probe.surface(ast.parse(source).body[0], source) is None


@pytest.mark.parametrize("result", ["'AC'", "'XY'", "42", "'X' * 600", "b'CA'"])
def test_single_or_inconsistent_letter_mismatch_stays_unknown(tmp_path, result):
    rows, gaps = measure(tmp_path, LETTERS.replace("return alphabet", f"if position == 29: return {result}\n    return alphabet"))
    assert not rows and gaps[0]["name"] == "encode"


@pytest.mark.parametrize(("source", "kind", "status"), [
    (EXCEL, "excel_address", "defect"), (PAIR, "a1_pair", "relation"),
])
def test_address_assembly_requires_a_correct_observed_producer(tmp_path, source, kind, status):
    rows, gaps = measure(tmp_path, source)
    row, = rows
    assert not gaps and row["measurement"] == kind and row["status"] == status
    assert "letters returned AB and AC" in row["expression"]
    assert row["expected"] == "['AB1', 'AC1']" and row["observed"] == "['BA1', 'CA1']"
    assert measure(tmp_path, source.replace("[::-1]", "")) == ([], [])
    broken = source.replace("[::-1]", "").replace("return (chr", "return ((chr").replace(
        "+ chr(65 + right)", "+ chr(65 + right))[::-1]")
    rows, gaps = measure(tmp_path, broken)
    assert not rows and gaps[0]["reason"] == "contract_control_failed"


@pytest.mark.parametrize(("old", "new"), [
    ("row starting at 1", "row starting at 2"), ("column 'A'", "column 'B'"),
    ("Excel cell address", "Excel cell range"), ("starting at 1", "starting at 10"),
    (":param column", ":param col"), ("address.", "address. Custom lettering."),
])
def test_excel_prose_needs_two_indexing_promises(old, new):
    source = EXCEL.replace(old, new)
    assert contract_probe.surface(ast.parse(source).body[-1], source) is None


@pytest.mark.parametrize(("old", "new"), [
    ("def a1_to_col_row", "def decode"), ('"row": 1', '"row": True'), ('"row": 1', '"row": 2'),
    ('"AC1": 29', '"AC1": 28'), ('"row": 1', '"row": 1, "extra": None'),
    ('"AA1": 27', '"AA1": 26'),
    ("def a1_to_col_row(text)", "def a1_to_col_row(text, mode)"),
    ("return {\"col\":", "raise ValueError\n    return {\"col\":"),
    ("return letters(col)", "letters(col)\n    return letters(col)"),
    ("return letters(col)", "return (letters(col) if col < 28 else {28: 'AB', 29: 'AC'}[col])"),
])
def test_name_or_failed_inverse_cannot_establish_a_pair(tmp_path, old, new):
    assert old in PAIR
    rows, gaps = measure(tmp_path, PAIR.replace(old, new))
    assert not rows and len(gaps) == 1 and gaps[0]["name"] == "col_row_to_a1"


def test_trace_preserves_an_existing_profiler_and_cleans_up_on_failure(tmp_path):
    previous = sys.getprofile()

    def listener(*args):
        pass

    try:
        sys.setprofile(listener)
        rows, gaps = measure(tmp_path, EXCEL)
        assert not rows and gaps and sys.getprofile() is listener
        sys.setprofile(None)
        source = EXCEL.replace("text = letters", "if __import__('sys').getprofile(): raise RuntimeError\n    text = letters")
        rows, gaps = measure(tmp_path, source)
        assert not rows and gaps and sys.getprofile() is None
    finally:
        sys.setprofile(previous)


def test_undocumented_pair_remains_outside_public_vote(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={"grid.py": PAIR, "codec.py": LETTERS})
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")

    def packet(version):
        return json.loads(subprocess.check_output([
            sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
            "--budget", "2", "--timeout", "15", "--ballot-version", str(version),
        ]))["packet"]

    assert not packet(5)["options"]
    result = packet(6)
    assert result["mode"] == "blind" and not result.get("preserve_behavior_from")
    assert [r["component"] for r in result["options"]] == ["codec.py::encode"]
    pair, = result["relations"]
    assert pair["component"] == "grid.py::col_row_to_a1"
    assert result["inferred_contracts"] and "a1_to_col_row decoded AB1 and AC1" in pair["behavior"]


    def accept(vote):
        reply = json.dumps(dict(packet=review_packet.packet_id(result), accept=[vote], omit=[], gaps=[]))
        return [item["component"] for item in review_packet.expand(result, reply)["findings"]]

    assert accept("PUBLIC") == ["codec.py::encode"]
    assert accept("R1") == ["grid.py::col_row_to_a1"]

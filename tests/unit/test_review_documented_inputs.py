"""Blind v6 requires executable corroboration of the snapshot's own documentation."""

import ast
import json
import subprocess
import sys
from types import ModuleType

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, findings


def measure(tmp_path, source, manual=None):
    path = tmp_path / "widgets.py"
    path.write_text(source)
    if manual is not None:
        (tmp_path / "README.rst").write_text(manual)
    module = ModuleType("widgets")
    exec(compile(source, str(path), "exec"), vars(module))
    gaps = []
    return list(contract_probe.probe(module, path, tmp_path, None, gaps)), gaps


TABLE = """def token(k):
    \"\"\"Examples: ``0`` => ``'q'``, ``4`` => ``'ev'``\"\"\"
    return 'q' if k == 0 else 've'
"""


def test_explicit_pairs_require_a_separate_matching_control(tmp_path):
    rows, gaps = measure(tmp_path, TABLE)
    row, = rows
    assert not gaps and row["name"] == "widgets.token" and row["status"] == "defect"
    assert row["expected"] == "'ev'" and row["observed"] == "'ve'"
    assert "control 0 => 'q' passed" in row["expression"]
    assert measure(tmp_path, TABLE.replace("'ve'", "'ev'")) == ([], [])
    rows, gaps = measure(tmp_path, TABLE.replace("return 'q'", "return 'm'"))
    assert not rows and gaps == [{"reason": "contract_control_failed", "name": "token"}]


@pytest.mark.parametrize("doc", [
    "``4`` => ``'ev'``",
    "Sometimes: ``0`` => ``'q'``, ``4`` => ``'ev'``",
    "``0`` => ``'q'``, ``0`` => ``'ev'``",
    "``0`` => ``'q'``, ``fn()`` => ``'ev'``",
    "``0`` => ``'q'``, ``4`` => ``call()``",
    "``0`` => ``'q'``, ``4`` => ``'ev'`` unless optional",
    "``0`` => ``'q'``, ``(3,4)`` => ``'ev'``",
    ", ".join(f"``{i}`` => ``'y'``" for i in range(9)),
])
def test_untrusted_or_ambiguous_table_is_not_executable(doc):
    assert not contract_probe._inline_examples(doc)


def test_wrong_type_cannot_satisfy_a_numeric_control(tmp_path):
    source = TABLE.replace("'q'", "1").replace("return 1", "return True")
    rows, gaps = measure(tmp_path, source)
    assert not rows and gaps == [{"reason": "contract_measurement_unavailable", "name": "token"}]


PATHS = '''def files(paths):
    """Visit directories. Any non-directories will be yielded as-is."""
    from pathlib import Path
    for name in paths:
        assert Path(name).is_file()
        yield Path(name).name
'''


def test_file_arguments_retain_parent_components(tmp_path):
    cwd = tmp_path.cwd()
    rows, gaps = measure(tmp_path, PATHS)
    assert not gaps and tmp_path.cwd() == cwd
    row, = rows
    assert row["expected"] == "['nested/unit.py']" and row["observed"] == "['unit.py']"
    assert measure(tmp_path, PATHS.replace("yield Path(name).name", "yield name")) == ([], [])


@pytest.mark.parametrize("source", [
    PATHS.replace("as-is.", "as-is unless nested."),
    PATHS.replace("Any non-directories", "Not all non-directories"),
    PATHS.replace("yield Path(name).name", "yield 'alias'"),
    PATHS.replace("yield Path(name).name", "yield Path(name)"),
    PATHS.replace("yield Path(name).name", "yield name\n        yield name"),
    PATHS.replace("yield Path(name).name", "raise ValueError\n        yield name"),
])
def test_no_path_claim_for_ambiguity_failure_or_wrong_shape(tmp_path, source):
    cwd = tmp_path.cwd()
    assert not measure(tmp_path, source)[0]
    assert tmp_path.cwd() == cwd


CODE = '''CSI = "\\x1b["
def reset_row(mode=2):
    return CSI + str(0) + "K"
'''
MANUAL = "    ESC [ mode K    # reset the row\n"


def test_look_up_action_independently_of_implementation(tmp_path):
    rows, gaps = measure(tmp_path, CODE, MANUAL)
    row, = rows
    assert not gaps and row["measurement"] == "escape_mode"
    assert row["expected"] == repr("\x1b[2K") and row["observed"] == repr("\x1b[0K")
    assert "mode K" in row["expression"]
    assert measure(tmp_path, CODE.replace("str(0)", "str(mode)"), MANUAL) == ([], [])


@pytest.mark.parametrize(("source", "manual"), [
    (CODE, None), (CODE, MANUAL.replace("row", "column")), (CODE, MANUAL.replace("mode", "length")),
    (CODE, MANUAL + MANUAL.replace("K", "J")), (CODE, MANUAL.replace("K", "J")),
    (CODE, MANUAL + "x" * 129000),
    (CODE.replace("str(0)", "str(mode % 2)"), MANUAL),
    (CODE.replace("mode=2", "mode=True"), MANUAL),
    (CODE.replace("mode=2", "mode=9"), MANUAL),
    (CODE.replace("def reset", "@staticmethod\ndef reset"), MANUAL),
])
def test_unused_parameter_or_ambiguous_manual_does_not_prove_a_defect(tmp_path, source, manual):
    assert not measure(tmp_path, source, manual)[0]


def test_documentation_symlink_is_skipped(tmp_path):
    other = tmp_path / "outside"
    other.write_text(MANUAL)
    (tmp_path / "README.md").symlink_to(other)
    assert not measure(tmp_path, CODE)[0]


def test_v6_finds_explicit_pairs_without_history_or_a_paired_test(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={"widgets.py": TABLE})
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    assert contract_probe.surface(ast.parse(TABLE).body[0], TABLE) == "inline_examples"

    def packet(version):
        return json.loads(subprocess.check_output([
            sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
            "--budget", "1", "--timeout", "15", "--ballot-version", str(version),
        ]))["packet"]

    assert not packet(5)["options"]
    result = packet(6)
    assert result["mode"] == "blind" and not result.get("preserve_behavior_from")
    row, = result["options"]
    assert row["component"] == "widgets.py::token" and "control 0" in row["comparison"]


def test_default_agreement_does_not_mask_other_explicit_modes(tmp_path):
    rows, gaps = measure(tmp_path, CODE.replace("mode=2", "mode=0"), MANUAL)
    row, = rows
    assert not gaps and "mode=1" in row["expression"] and row["expected"] == repr("\x1b[1K")


def test_conflicting_manual_files_leave_mode_unresolved(tmp_path):
    (tmp_path / "README.md").write_text(MANUAL.replace("K", "J"))
    assert not measure(tmp_path, CODE, MANUAL)[0]


@pytest.mark.parametrize("result", ["'v' * 101", "1 << 150"])
def test_oversized_values_do_not_enter_packet(tmp_path, result):
    source = TABLE.replace("'ev'", "4" if "<<" in result else "'ev'").replace("'ve'", result)
    rows, gaps = measure(tmp_path, source)
    assert not rows and gaps == [{"reason": "contract_measurement_unavailable", "name": "token"}]

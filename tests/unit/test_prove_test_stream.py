"""Piecewise unittest summary reading (`_unittest_summary`, P11.U3): the counts of the one closing summary on
stderr, and the fail-closed cases (none, duplicates, lines too long to hold whole, counts no runner prints). The
`_run_in` test pins the wired lane end to end (bounded memory, correct counts and tail) against a runner that
prints without bound."""

from __future__ import annotations

import sys
import tempfile
import tracemalloc
from pathlib import Path

import pytest

import lib.ci_guard  # noqa: F401 - `_run_in` imports it late; loaded here, it is not part of the measured memory
from lib.prove_test import _run_in, _unittest_summary

PY = sys.executable
THREE_MB = 3_000_000
TEST = "tests/test_add.py"
CMD = [PY, "-m", "unittest", TEST]


def _summary(data: bytes) -> dict[str, int]:
    """Read one captured stream: a binary tempfile, decoded with errors replaced and newlines normalised."""
    with tempfile.TemporaryFile() as stream:
        stream.write(data)
        stream.seek(0)
        return _unittest_summary(stream)


def test_ordinary_summary() -> None:
    assert _summary(b"FF..\nTraceback (most recent call last):\nImportError: no add\n\nRan 3 tests in 0.001s\n\n"
                    b"FAILED (failures=1, errors=2)\n") == {"ran": 3, "failures": 1, "errors": 2}
    assert _summary(b"Ran 9 tests in 1s\r\n\r\nOK (skipped=4, expected failures=3, unexpected successes=2)\r\n") == {
        "ran": 9, "skipped": 4, "expected failures": 3, "unexpected successes": 2}


def test_last_line_without_a_trailing_newline_is_still_read() -> None:
    assert _summary(b"Ran 2 tests in 0.42s\n\nOK (skipped=1)") == {"ran": 2, "skipped": 1}


def test_long_log_line_is_ignored_without_being_held() -> None:
    # tracemalloc shows only pieces of the 3MB line were ever held, never the whole line.
    with tempfile.TemporaryFile() as stream:
        stream.write(b"x" * THREE_MB + b"\nRan 1 test in 0.001s\nOK\n")
        stream.seek(0)
        tracemalloc.start()
        summary = _unittest_summary(stream)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    assert summary == {"ran": 1}
    assert peak < 1024 * 1024


@pytest.mark.parametrize("line", [b"Ran 5 tests in 0.001s", b"OK", b"FAILED (failures=1)", b"NO TESTS RAN"])
def test_a_summary_line_too_long_to_hold_is_never_credited(line: bytes) -> None:
    # Padded past one piece it could be a genuine line with trailing whitespace or a fake.
    with pytest.raises(ValueError, match="too long"):
        _summary(b"Ran 1 test in 0.001s\n\nOK\n" + line + b" " * THREE_MB + b"\n")


@pytest.mark.parametrize("data", [
    b"Traceback (most recent call last):\nValueError: nope\n",
    b"Ran 1 test in 0.001s\n",
    b"Ran 1 test in 0.001s\n\nOK\nRan 1 test in 0.001s\n\nFAILED (failures=1)\n",
    b"Ran " + b"9" * 4000 + b" tests in 1s\nOK\n",  # more digits than any real run has
    "Ran \u0665 tests in 0.001s\nOK\n".encode(),  # a digit `int` accepts and no runner prints
])
def test_no_single_summary_is_an_error(data: bytes) -> None:
    with pytest.raises(ValueError, match="result lines"):
        _summary(data)


# --- the wired lane (`_run_in`) ---------------------------------------------------------------------------


def test_run_in_reads_a_4mb_stdout_in_bounded_pieces(tmp_path: Path) -> None:
    """The unittest lane runs its runner over private temporary files and reads both streams piecewise: a test
    that prints 4MB to stdout leaves the counts correct (the summary lines are scanned whole-stream, not just
    the tail), the tail the last 2,000 characters of stdout-then-stderr, and tracemalloc shows this process
    never held either stream whole."""
    snap = tmp_path / "snap" / "repo"
    (snap / "tests").mkdir(parents=True)
    (snap / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (snap / TEST).write_text("import sys\nimport unittest\n\nfrom calc import add\n\n\n"
                             "class T(unittest.TestCase):\n"
                             "    def test_add(self):\n"
                             "        sys.stdout.write('x' * 4_000_000)\n"
                             "        self.assertEqual(add(1, 2), 3)\n", encoding="utf-8")
    rundir = tmp_path / "run"
    for sub in ("tmp", "pycache", "probe"):
        (rundir / sub).mkdir(parents=True)
    tracemalloc.start()
    result = _run_in(CMD, snap, rundir, [TEST], tmp_path, set())
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert (result["exit_code"], result["tests_executed"], result["failures"], result["errors"],
            result["report_error"]) == (0, 1, 0, 0, None)
    assert len(result["output_tail"]) == 2000
    assert result["output_tail"].endswith("\nOK\n") and "Ran 1 test in" in result["output_tail"]
    assert result["output_tail"].startswith("x" * 100)  # stdout first, then stderr
    assert peak < 1024 * 1024, peak

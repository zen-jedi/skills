"""Piecewise unittest summary reading (`_unittest_stream_stats`, P11.U3): the file-backed reader behind the
unittest lane's captured streams, and how `_run_in` combines the two streams' stats (`_unittest_result`: counts
from stderr alone, the executed count from both). The reader tests pin ordinary summary stats, lines too long
to hold whole (never credited, never buffered), duplicates, a summary line split across pieces and a last line
the runner truncated; the combination tests pin the smallest credited "Ran N tests" across streams minus the
largest skipped and expected-failure counts, the stderr-only verdict rules, the duplicate-summary and
no-summary diagnostics, and fail-closed ambiguity; the `_run_in` test pins the wired lane end to end (bounded
memory, correct counts and tail) against a runner that prints without bound."""

from __future__ import annotations

import sys
import tempfile
import tracemalloc
from pathlib import Path
from typing import Any

from lib.prove_test import _run_in, _unittest_result, _unittest_stream_stats, _UnittestStreamStats

PY = sys.executable
THREE_MB = 3_000_000
TEST = "tests/test_add.py"
CMD = [PY, "-m", "unittest", TEST]


def _stats(data: bytes) -> _UnittestStreamStats:
    """Read one captured stream: a binary tempfile, decoded with errors replaced and newlines normalised."""
    with tempfile.TemporaryFile() as stream:
        stream.write(data)
        stream.seek(0)
        return _unittest_stream_stats(stream)


def _result(stdout: bytes, stderr: bytes, probe: dict[str, Any] | None = None) -> dict[str, Any]:
    """`_unittest_result` over two captured streams, with the result dict `_run_in` hands it."""
    result: dict[str, Any] = {"exit_code": 1, "tests_executed": 0, "failures": 0, "errors": 0, "failed_tests": [],
                              "executed_per_test": dict.fromkeys([TEST], 0), "report_error": None,
                              "output_tail": "", "_kinds": [], "_in_tests": 0}
    _unittest_result(result, CMD, _stats(stdout), _stats(stderr), [TEST], set(), probe)
    return result


def test_ordinary_summary_and_traceback_lines() -> None:
    stats = _stats(b"FF..\nTraceback (most recent call last):\n  File \"t.py\", line 3, in test_add\n"
                   b"ImportError: cannot import name 'add'\n\nRan 3 tests in 0.001s\n\nFAILED (failures=1, "
                   b"errors=2)\n")
    assert stats == _UnittestStreamStats(ran_lines=1, ran_min=3, verdict_lines=1, first_verdict="FAILED",
                                         failures=1, errors=2, import_error=True)


def test_duplicates_are_counted_and_counts_are_maxima() -> None:
    stats = _stats(b"Ran 5 tests in 0.001s\nRan 2 tests in 0.3s\nOK (skipped=1)\nFAILED (errors=7)\n"
                   b"OK (skipped=4, expected failures=6, unexpected successes=2)\nNO TESTS RAN\n")
    assert stats == _UnittestStreamStats(ran_lines=2, ran_min=2, verdict_lines=4, first_verdict="OK",
                                         skipped=4, expected_failures=6, failures=0, errors=7,
                                         unexpected_successes=2)


def test_long_log_line_is_ignored_without_being_held() -> None:
    # An ordinary 3MB log line (no summary token) never reaches the summary counts and is not ambiguous;
    # tracemalloc shows only pieces of it were ever held, never the whole line.
    line = b"x" * THREE_MB + b"\nRan 1 test in 0.001s\nOK\n"
    with tempfile.TemporaryFile() as stream:
        stream.write(line)
        stream.seek(0)
        tracemalloc.start()
        stats = _unittest_stream_stats(stream)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    assert stats == _UnittestStreamStats(ran_lines=1, ran_min=1, verdict_lines=1, first_verdict="OK")
    assert peak < 1024 * 1024


def test_extraordinarily_long_summary_line_is_ambiguous_and_never_credited() -> None:
    # "Ran 5 tests in 0.001s" padded past one piece could be a genuine line with unbounded trailing whitespace
    # (both regexes accept it) or a fake; the piecewise read cannot tell, so the stream is ambiguous and the
    # line is credited for nothing.
    stats = _stats(b"Ran 5 tests in 0.001s" + b" " * THREE_MB + b"\nOK\n")
    assert stats == _UnittestStreamStats(ran_lines=0, verdict_lines=1, first_verdict="OK", ambiguous=True)
    for token in (b"OK", b"FAILED (failures=1)", b"NO TESTS RAN"):
        assert _stats(token + b" " * THREE_MB + b"\n").ambiguous


def test_overwide_counts_are_overflow_not_numbers() -> None:
    stats = _stats(f"Ran {'9' * 4000} tests in 1s\nOK (failures={'7' * 4000})\n".encode())
    assert stats == _UnittestStreamStats(verdict_lines=1, first_verdict="OK", ambiguous=True)


def test_non_ascii_digit_counts_are_ambiguous_not_numbers_or_exceptions() -> None:
    # A plain malformed summary — a count spelled with a Unicode digit `str.isdigit` accepts but no real
    # runner prints — yields no credit rather than an exception: `int` refuses superscripts and circled
    # digits (a ValueError out of the reader), and would carry Arabic-Indic digits as a number, so every
    # count not spelled in plain ASCII decimal digits is ambiguous overflow, fail closed.
    stats = _stats("OK (skipped=²)\nFAILED (failures=①)\nRan ٥ tests in 0.001s\n".encode())
    assert stats == _UnittestStreamStats(verdict_lines=2, first_verdict="OK", ambiguous=True)


def test_last_line_without_a_trailing_newline_is_still_read() -> None:
    stats = _stats(b"Ran 2 tests in 0.42s\n\nOK (skipped=1)")  # the runner died before the final newline
    assert stats == _UnittestStreamStats(ran_lines=1, ran_min=2, verdict_lines=1, first_verdict="OK", skipped=1)


# --- how `_run_in` combines the two streams (`_unittest_result`) ------------------------------------------


def test_executed_count_takes_the_smallest_ran_minus_the_largest_skipped_and_expected() -> None:
    # `unittest_tests_ran`'s rule, unchanged: min "Ran N tests" across both streams, minus the largest
    # skipped= and the largest expected failures= on either, floored at 0. The stdout verdict line is not a
    # stderr verdict, so it neither counts as a duplicate nor contributes failures.
    result = _result(b"Ran 5 tests in 0.1s\nOK (skipped=2)\n",
                     b"Ran 4 tests in 0.001s\n\nOK (expected failures=1)\n")
    assert (result["tests_executed"], result["failures"], result["errors"], result["report_error"],
            result["_kinds"]) == (1, 0, 0, None, [])


def test_executed_count_is_floored_at_zero() -> None:
    result = _result(b"Ran 5 tests in 0.1s\nOK (skipped=4)\n", b"Ran 2 tests in 0.001s\n\nOK\n")
    assert (result["tests_executed"], result["report_error"]) == (0, None)


def test_unexpected_successes_on_stderr_count_as_failures() -> None:
    result = _result(b"", b"Ran 2 tests in 0.001s\n\nOK (unexpected successes=1)\n")
    assert (result["failures"], result["errors"], result["_in_tests"]) == (1, 0, 1)
    assert result["executed_per_test"] == {TEST: 2}


def test_duplicate_stderr_summaries_disallow_credit() -> None:
    # The same diagnostic text the whole-capture reader produced: two Ran and two result lines on stderr.
    result = _result(b"", b"Ran 1 test in 0.001s\n\nOK\nRan 1 test in 0.001s\n\nFAILED (failures=1)\n")
    assert (result["tests_executed"], result["failures"]) == (1, 1)
    assert result["report_error"] == "unittest printed 2 'Ran N tests' and 2 result lines"
    assert result["_kinds"] == ["test_error", "assertion"]  # a duplicate summary is a test error, never credit
    assert result["executed_per_test"] == {TEST: 1}  # the credit itself is irrelevant: the run is UNPROVEN


def test_missing_summary_is_no_report() -> None:
    result = _result(b"", b"Traceback (most recent call last):\n  File \"t.py\", line 1\nValueError: nope\n")
    assert (result["tests_executed"], result["report_error"]) == (0, "unittest printed 0 'Ran N tests' and 0 "
                                                                     "result lines")
    assert result["_kinds"] == ["no_report"]


def test_failed_verdict_without_counts_is_a_test_error() -> None:
    result = _result(b"", b"Ran 1 test in 0.001s\n\nFAILED\n")
    assert (result["failures"], result["errors"], result["report_error"], result["_kinds"]) == (0, 0, None,
                                                                                                ["test_error"])


def test_ambiguous_stream_fails_closed() -> None:
    # A summary-shaped line no piecewise read could verify whole (here on stdout; stderr alone is the same):
    # nothing from that stream may be credited, so the run fails closed instead of guessing what it said.
    padded = b"Ran 1 test in 0.001s" + b" " * THREE_MB + b"\n"
    for stdout, stderr in ((padded, b"Ran 1 test in 0.001s\n\nOK\n"), (b"", padded)):
        result = _result(stdout, stderr)
        assert result["report_error"] == "unittest printed a summary line too long to read whole", result
        assert "test_error" in result["_kinds"]


def test_error_kind_falls_back_to_stderr_traceback_lines_without_a_probe() -> None:
    result = _result(b"", b"Traceback (most recent call last):\n  File \"t.py\", line 3, in test_add\n"
                          b"SyntaxError: invalid syntax\n\nRan 1 test in 0.001s\n\nFAILED (errors=1)\n")
    assert (result["errors"], result["_kinds"]) == (1, ["syntax_error"])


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
            result["report_error"], result["_kinds"]) == (0, 1, 0, 0, None, [])
    assert result["executed_per_test"] == {TEST: 1}
    assert len(result["output_tail"]) == 2000
    assert result["output_tail"].endswith("\nOK\n") and "Ran 1 test in" in result["output_tail"]
    assert result["output_tail"].startswith("x" * 100)  # stdout first, then stderr
    assert peak < 1024 * 1024, peak

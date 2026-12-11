"""Piecewise unittest summary reading (`_unittest_stream_stats`, P11.U3): the file-backed reader behind the
unittest lane's captured streams. Wiring it into `_run_in` (and combining stdout with stderr) is the next
change; these tests pin only what the reader itself computes: ordinary summary stats, lines too long to hold
whole (never credited, never buffered), duplicates, a summary line split across pieces and a last line the
runner truncated. Each test feeds one stream, as `_run_in` will (stdout and stderr read separately)."""

from __future__ import annotations

import tempfile
import tracemalloc

from lib.prove_test import _unittest_stream_stats, _UnittestStreamStats

THREE_MB = 3_000_000


def _stats(data: bytes) -> _UnittestStreamStats:
    """Read one captured stream: a binary tempfile, decoded with errors replaced and newlines normalised."""
    with tempfile.TemporaryFile() as stream:
        stream.write(data)
        stream.seek(0)
        return _unittest_stream_stats(stream)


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


def test_last_line_without_a_trailing_newline_is_still_read() -> None:
    stats = _stats(b"Ran 2 tests in 0.42s\n\nOK (skipped=1)")  # the runner died before the final newline
    assert stats == _UnittestStreamStats(ran_lines=1, ran_min=2, verdict_lines=1, first_verdict="OK", skipped=1)

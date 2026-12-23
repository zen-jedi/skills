"""Regressions for event-streamed evidence probes (partial lines, timeouts, malformed streams)."""

from __future__ import annotations

import json
import sys
import textwrap
import time
from pathlib import Path

import pytest

from lib import example_probe, findings, isolation


def _passthrough(monkeypatch, tmp_path):
    """Replace the namespace wrapper with a bind-faking one so the merge paths run without bwrap."""
    bindir = tmp_path / "binds"
    wrapper = tmp_path / "wrap.py"
    wrapper.write_text(
        textwrap.dedent(
            """\
            #!/usr/bin/env python3
            import os, shutil, sys
            argv = sys.argv[1:]
            bindir = BINDIR
            os.makedirs(bindir, exist_ok=True)
            i = 0
            while argv[i] != "--":
                if argv[i] == "--ro-bind":
                    try:
                        shutil.copy(argv[i + 1], os.path.join(bindir, os.path.basename(argv[i + 2])))
                    except OSError:
                        pass
                    i += 3
                elif argv[i] in ("--dev", "--chdir", "--tmpfs", "--proc"):
                    i += 2
                else:
                    i += 1
            cmd = argv[i + 1:]
            for n in ("reviewer.py", "probe_helper.py", "boundaries.py"):
                cmd = [c.replace("/" + n, os.path.join(bindir, n)) for c in cmd]
            os.execvp(cmd[0], cmd)
            """.replace("BINDIR", repr(str(bindir)))
        )
    )
    wrapper.chmod(0o755)
    real_command = findings._bwrap_command

    def passthrough(*args, **kwargs):
        return [str(wrapper), *real_command(*args, **kwargs)[1:]]

    monkeypatch.setattr(isolation, "_bwrap_command", passthrough)


def test_partial_line_is_ignored_but_only_at_the_end_of_a_killed_stream():
    row = {"name": "fee", "status": "defect"}
    good = json.dumps({"examples": [row]})
    # A killed writer can leave one unterminated partial line at the very end.
    merged = findings.merge_events(good + "\n" + '{"examples": [ {"name": "ba', truncated=True)
    assert merged == {"examples": [row], "gaps": []}
    # The same malformation inside a completed stream is refused, not salvaged.
    with pytest.raises(ValueError):
        findings.merge_events(good + "\n" + '{"examples": [ {"name": "ba' + "\n" + good)
    # An empty or entirely unparsable stream is not a plausible observation either.
    with pytest.raises(ValueError):
        findings.merge_events("")
    with pytest.raises(ValueError):
        findings.merge_events("not json at all\n")


def test_timeout_returns_the_output_shape_with_events_and_a_flag(monkeypatch, tmp_path):
    _passthrough(monkeypatch, tmp_path)
    row = {"name": "fee", "status": "defect"}
    child = "import json, time; print(json.dumps({'examples': " + json.dumps([row]) + "}), flush=True); time.sleep(30)"
    result = findings._isolated(tmp_path, ["python3", "-c", child], 1, stream_events=True)
    # One consistent return shape: `output` is present and already merged.
    assert result == {"output": {"examples": [row], "gaps": []}, "timed_out": True}
    # Without flushed events the timeout stays a plain gap-producing error.
    result = findings._isolated(tmp_path, ["python3", "-c", "import time; time.sleep(30)"], 1, stream_events=True)
    assert result == {"error": "timeout"}


def test_completed_stream_interior_malformation_and_nonfinite_values_are_errors(monkeypatch, tmp_path):
    _passthrough(monkeypatch, tmp_path)
    row = {"name": "fee", "status": "defect"}
    payload = json.dumps([row])
    good = f"import json; print(json.dumps({{'examples': {payload}}}))"
    malformed = f"import json; print(json.dumps({{'examples': {payload}}})); print('not json')"
    nonfinite = 'print(\'{"examples": [{"observed": NaN}]}\')'
    for child in (malformed, nonfinite):
        result = findings._isolated(tmp_path, ["python3", "-c", child], 10, stream_events=True)
        assert result["error"] == "invalid_json_output"
    result = findings._isolated(tmp_path, ["python3", "-c", good], 10, stream_events=True)
    assert result["output"] == {"examples": [row], "gaps": []}


def test_non_streaming_callers_keep_their_return_shape(monkeypatch, tmp_path):
    _passthrough(monkeypatch, tmp_path)
    child = "import json; print(json.dumps({'examples': [1]}))"
    assert findings._isolated(tmp_path, ["python3", "-c", child], 10) == {
        "exit_code": 0,
        "stderr": "",
        "output": {"examples": [1]},
    }
    assert findings._isolated(tmp_path, ["python3", "-c", "import time; time.sleep(30)"], 1) == {"error": "timeout"}


def test_probe_keeps_flushed_rows_and_records_the_timeout_as_a_gap(monkeypatch, tmp_path):
    _passthrough(monkeypatch, tmp_path)
    from lib import discovery

    # One early good doctest and a slow later one in the same module.
    (tmp_path / "mod.py").write_text(
        'def fee(x):\n    """\n    >>> fee(0)\n    1\n    """\n    return 1\n\n'
        'def slow(x):\n    """\n    >>> slow(0)\n    0\n    """\n    import time; time.sleep(30); return x\n'
    )
    probe = tmp_path / "reviewer.py"
    probe.write_text(Path(example_probe.__file__).read_text().replace("/snapshot", str(tmp_path)))
    monkeypatch.setattr(discovery, "PROBE", probe)
    result = discovery._probe(tmp_path, "mod.py", 2, local=True)
    assert result["examples"] == [
        {
            "line": 3,
            "name": "mod.fee",
            "expression": "fee(0)",
            "expected": "1",
            "observed": "1",
            "status": "guarded",
            "edges": [],
        }
    ]
    assert result["gaps"] == [{"reason": "timeout"}]


def test_paired_observers_publish_whichever_completes_first(monkeypatch, tmp_path):
    """A hanging sibling observer must not discard the other observer's finished records."""
    from lib import example_probe as probe_lib

    row = {"name": "fee", "status": "defect"}
    fast = json.dumps({"examples": [row]})
    hanging = tmp_path / "hanging.py"
    hanging.write_text(f"import time\nprint({fast!r}, flush=True)\ntime.sleep(30)\n")
    # A wall-clock cutoff during the sibling stream keeps the flushed record.
    examples, gaps = probe_lib.collect_stream(
        [sys.executable, str(hanging)], {}, time.monotonic() + 1, "doctest_incomplete"
    )
    assert examples == [row]
    assert gaps == [{"reason": "doctest_incomplete"}]

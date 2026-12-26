"""W13. The supervisor's parent-death notification must not change an ordinary group SIGTERM."""

from __future__ import annotations

import os
import signal
import subprocess
import sys

import pytest

from lib import prove_test

pytestmark = pytest.mark.skipif(not prove_test._PDEATHSIG, reason="requires the Linux prove-test supervisor")

_LAUNCH = """
import os, signal, sys
mode = sys.argv[1]
signal.signal(signal.SIGTERM, signal.SIG_IGN if mode == 'ignore' else signal.SIG_DFL)
signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
if mode == 'masked':
    signal.signal(signal.SIGRTMIN, signal.SIG_IGN)
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGRTMIN})
os.execv(sys.executable, [sys.executable, '-I', *sys.argv[2:]])
"""

_RUNNER = """
import os, signal, sys
# Only signal the new session led by our own supervisor.
if os.getsid(0) != os.getppid() or os.getpgrp() != os.getppid():
    raise SystemExit(70)
if sys.argv[1] == 'masked':
    assert signal.SIGRTMIN in signal.pthread_sigmask(signal.SIG_BLOCK, set())
    assert signal.getsignal(signal.SIGRTMIN) == signal.SIG_IGN
else:
    os.killpg(0, signal.SIGTERM)
raise SystemExit(23)
"""


@pytest.mark.parametrize("mode,expected", [("default", -signal.SIGTERM), ("ignore", 23), ("masked", 23)])
def test_group_term_and_inherited_signal_state(tmp_path, mode, expected):
    supervisor = tmp_path / "supervisor.py"
    supervisor.write_text(prove_test._SUPERVISOR_SOURCE)
    error = tmp_path / "supervisor.err"
    result = subprocess.run(
        [sys.executable, "-I", "-c", _LAUNCH, mode, str(supervisor), str(os.getpid()), str(error),
         os.path.realpath(sys.executable), sys.executable, "-I", "-c", _RUNNER, mode],
        cwd=tmp_path, start_new_session=True, timeout=15, capture_output=True,
    )
    assert not error.exists()
    assert result.returncode == expected, result.stderr

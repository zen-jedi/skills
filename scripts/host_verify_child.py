#!/usr/bin/env python3
"""The private child half of lcb's driven second verification (TD-28); never a registered subcommand.

Launched only by `lib.host_verify.driven_host_verification` as a fresh trusted interpreter: it reads one JSON
request on stdin (the checkout, the verify command, the saved reply, the receipt path), re-runs exactly
`guard.run_verification` with `isolated=True` — the same preparation, Bubblewrap namespace and `review check`
replay `run resume` already trusts, unchanged — and answers with one JSON envelope on stdout: the receipt and
its empty-oracle flag, or the typed LcbError of the first refusal. Its own process group is bounded by the
coordinator's `--verify-seconds` budget, so a wedged verifier can no longer hold the coordinator lock.
"""

from __future__ import annotations

import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from lib.host_verify import _child_main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(_child_main())

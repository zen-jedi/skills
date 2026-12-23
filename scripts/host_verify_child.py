#!/usr/bin/env python3
"""The private child half of lcb's driven second verification (TD-28); never a registered subcommand.

Launched only by `lib.host_verify.driven_host_verification` as a fresh trusted interpreter: it reads one JSON
request on stdin (the checkout, the verify command, the saved reply), re-runs exactly
`guard.run_verification` with `isolated=True` — the same preparation, Bubblewrap namespace and `review check`
replay `run resume` already trusts, unchanged — and answers with one JSON envelope on stdout: the receipt and
its empty-oracle flag, or the typed LcbError of the first refusal. Its own process group is bounded by the
coordinator's `--verify-seconds` budget, so a wedged verifier can no longer hold the coordinator lock.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from lib.git_ops import LcbError, json_emit  # noqa: E402


def _driven_child() -> int:
    """The private child half of `driven_host_verification` (never a registered subcommand).

    Reads one JSON request ({"cmd": [...], "reply": str | null, "allow_tree_mutation": bool}) on stdin, runs
    exactly `guard.run_verification` with `isolated=True` (preparation, the `review check` replay and the
    command, unchanged), and writes one JSON envelope on stdout: {"receipt": ..., "empty_oracle": bool} on
    success, or the typed {"lcb_error": <exc.to_dict()>} of the first refusal. The exit code is 0 in both
    cases (the envelope carries the outcome); anything else is a crash of the child itself.
    """
    from lib import guard

    request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    # Exactly the host verification `run resume` runs: nothing is written to the worktree, so the
    # `.lcb/verify_receipt.json` hint is left exactly as it was (only `verify` writes a receipt).
    receipt, empty_oracle = guard.run_verification(
        Path(request["root"]), list(request["cmd"]), reply=request["reply"],
        allow_tree_mutation=bool(request["allow_tree_mutation"]), isolated=True,
    )
    json_emit({"receipt": receipt, "empty_oracle": empty_oracle})
    return 0


def _child_main() -> int:
    """`_driven_child` wrapped so every refusal is the typed envelope, not a crash."""
    try:
        return _driven_child()
    except LcbError as exc:
        json_emit({"lcb_error": exc.to_dict()})
        return 0
    except Exception as exc:  # the child crashed; the supervisor reports it as its own infrastructure error
        json_emit({"lcb_error": {"ok": False, "error": str(exc), "code": "internal_error",
                                 "exit_code": 5}})
        return 0


if __name__ == "__main__":
    raise SystemExit(_child_main())

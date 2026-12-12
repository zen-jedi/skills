"""Targeted U6 acceptance: host-specific evidence on actually supported callbacks.

Operator workflow (U6, F3): host-specific evidence (per-host adapter callbacks like the
OpenCode 2.5.1 `execute.before` tool hook) is reported only for hosts whose supported
callbacks were actually exercised, with per-host limits stated honestly; no untested
host outcome (ZCode) is hard-coded as an answer.

This file was split from the former combined `test_u5_u6_host_guard_contracts.py` so
the CI `Test` step and the Stop hook resolve it for the ticked P12.U6 (both gates glob
`tests/acceptance/phase12/test_u6_*.py`; a combined name cannot match the ticked unit);
the test function moved intact with all its assertions.

The shipped host evidence is `docs/F3-INTEGRATION.md` (OpenCode 2.5.1: live-verified
`execute.before` tool hook, allowed in-scope edit and blocked out-of-scope edit; stop
via `experimental.idle`; `session.idle` and `shell.env` recorded as 2.5.1 limits) plus
`SUPPORT.md` rows for Gemini CLI 0.47.0 and Codex CLI 0.176.0-alpha.10 (single local
qualification runs recorded with per-host limits; `pack --target gemini`/`--target
codex` stay `verification_status: "unverified"`). ZCode 0.18.4 is schema-conformant
only (no live hook run) and stays unverified.
"""

from __future__ import annotations

from pathlib import Path


def test_host_specific_evidence_names_only_supported_callbacks(tmp_path: Path) -> None:
    """U6 (F3): host-specific evidence is per host and honest — only hosts whose
    supported callback was actually exercised carry a measured row; others stay
    unmeasured with their per-host limit stated, never a hard-coded outcome.

    The live probes measured OpenCode 2.5.1 (`execute.before` allow and deny, stop via
    `experimental.idle`), Gemini CLI 0.47.0 (`BeforeTool` allow/deny and `AfterAgent`
    stop deny/retry on a packed, linked extension — see the SUPPORT.md row and the
    recorded qualification run) and Codex CLI 0.176.0-alpha.10 (`PreToolUse`
    allow/deny and `Stop` deny/accept through the `$CODEX_HOME/hooks.json` operator
    route). The assertions below require the shipped evidence source to name the
    measured hosts and their supported callbacks, to state that the measured Gemini and
    Codex routes are single local qualification runs that keep the packaging
    `unverified`, and to carry no verified claim for ZCode (0.18.4, schema-conformant
    only, no live hook run).
    """
    root = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
    # The shipped host-evidence sources: the F3 integration record and the support
    # matrix that carries the per-host measured rows and their limits.
    sources = [root / "docs" / "F3-INTEGRATION.md", root / "SUPPORT.md"]
    text = "\n".join(p.read_text(encoding="utf-8") for p in sources if p.is_file())
    assert "OpenCode" in text, "host-specific evidence must name the measured host"
    # Measured hosts and their actually supported callbacks, as recorded live.
    for host, callback in (("OpenCode", "execute.before"), ("Gemini", "BeforeTool"),
                           ("Codex", "PreToolUse")):
        assert host in text, f"host-specific evidence must name {host}"
        assert callback in text, f"{host} evidence must name its measured callback"
    # The measured Gemini/Codex runs are single local qualification runs: the docs must
    # keep saying so, and the packaging status must stay unverified (no release claim).
    assert "verification_status: \"unverified\"" in text
    assert "single local qualification run" in text
    # ZCode stays genuinely unverified: schema-conformant only, no live hook run, and
    # no wording that presents it as a verified host outcome.
    assert "ZCode" in text
    assert "ZCode: verified" not in text and "ZCode verified" not in text

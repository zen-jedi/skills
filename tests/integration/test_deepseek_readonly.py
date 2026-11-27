"""Read-only integration tests running `lcb.py ground --tsc` against deepseek-harness."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from lib.git_ops import EXIT_OK

DEEPSEEK_REPO = Path("/home/dan/Documents/HOMELAB/deepseek-harness")


def _deepseek_git_status() -> str:
    proc = subprocess.run(
        ["git", "-C", str(DEEPSEEK_REPO), "status", "-s"],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


@pytest.mark.skipif(not DEEPSEEK_REPO.is_dir(), reason="deepseek-harness repo not present")
def test_ground_deepseek_readonly_with_nearest_tsconfig(run_lcb) -> None:
    status_before = _deepseek_git_status()
    assert status_before == "", f"deepseek-harness must be clean before test, got: {status_before}"

    res = run_lcb(
        "--repo",
        str(DEEPSEEK_REPO),
        "ground",
        "--citations",
        "[packages/core/session/src/index.ts:Session]",
        "packages/core/session/src/index.ts:Session.append",
        "packages/core/session/src/index.ts:Session.#appendEvents",
        "packages/core/session/src/index.ts:SessionStore",
        "packages/core/session/src/index.ts:SessionStore._forkBoundary",
        "packages/core/session/src/index.ts:appendPluginRecord",
        "packages/core/session/src/index.ts:PLUGIN_RECORD_TYPE",
        "packages/core/session/src/index.ts:decodeSeqRanges",
        "packages/core/session/src/index.ts:default",
        "packages/core/session/src/index.ts:@deepseek-ai/cordis",
        "packages/experimental/cua/src/held-inputs.ts:CuaHeldInputs",
        "packages/experimental/cua/src/held-inputs.ts:CuaHeldInputs.ready",
        "packages/experimental/cua/src/held-inputs.ts:CuaHeldInputs.install",
        "packages/experimental/cua/src/held-inputs.ts:renderInputs",
        "--tsc",
    )

    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    data = json.loads(res.stdout)
    assert data["ok"] is True
    assert all(c["exists"] is True for c in data["citations"])
    assert data["tsc_checked"] is True
    assert data["tsc_ok"] is True
    assert data["tsc_projects"] == [
        "packages/core/session/tsconfig.json",
        "packages/experimental/cua/tsconfig.json",
    ]

    status_after = _deepseek_git_status()
    assert status_after == "", f"deepseek-harness working tree mutated: {status_after}"

"""Read-only grounding across two packages, with optional native checking at the eval anchor."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib.git_ops import EXIT_OK

CITATIONS = (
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
)

PROJECTS = [
    "packages/core/session/tsconfig.json",
    "packages/experimental/cua/tsconfig.json",
]


def _check_ground(run_lcb, repo: Path, **kwargs) -> None:
    status_before = git_run(repo, "status", "--porcelain").stdout
    assert status_before == "", f"{repo} must be clean before test, got: {status_before}"
    res = run_lcb("--repo", str(repo), "ground", "--citations", *CITATIONS, "--tsc", **kwargs)
    status_after = git_run(repo, "status", "--porcelain").stdout
    assert status_after == "", f"{repo} working tree mutated: {status_after}"
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    data = json.loads(res.stdout)
    assert data["ok"] is True
    assert len(data["citations"]) == len(CITATIONS) == 14
    assert all(c["exists"] is True for c in data["citations"])
    assert data["tsc_checked"] is True
    assert data["tsc_ok"] is True
    assert data["tsc_projects"] == PROJECTS


def test_ground_deepseek_readonly_with_nearest_tsconfig(run_lcb) -> None:
    anchor = json.loads((Path(__file__).parents[1] / "scenarios/tasks.json").read_text())
    repo = Path(anchor["anchor_repo"])
    if not repo.is_dir():
        pytest.skip("deepseek-harness repo not present")
    head = git_run(repo, "rev-parse", "--verify", "HEAD").stdout.strip()
    if head != anchor["anchor_sha"]:
        pytest.skip(f"deepseek-harness at {head}, expected eval anchor {anchor['anchor_sha']}")
    _check_ground(run_lcb, repo)


def test_ground_two_package_fixture_records_nearest_tsc_invocations(tmp_path, run_lcb) -> None:
    # Exercise the same citations on every runner. Only the compiler is a recording double.
    repo = init_git_repo(tmp_path / "two packages", files={
        "tsconfig.json": '{"files": []}',
        **{project: '{"compilerOptions": {"target": "es2022"}}' for project in PROJECTS},
        "packages/core/session/src/index.ts": """
            export default class Session {
                append() {}
                #appendEvents() {}
            }
            export class SessionStore {
                _forkBoundary() {}
            }
            export function appendPluginRecord() {}
            export const PLUGIN_RECORD_TYPE = 1;
            export function decodeSeqRanges() {}
            declare module '@deepseek-ai/cordis' {}
        """,
        "packages/core/session/src/cordis.d.ts": "declare module '@deepseek-ai/cordis' {}",
        "packages/experimental/cua/src/held-inputs.ts": """
            export class CuaHeldInputs {
                ready() {}
                install() {}
            }
            export function renderInputs() {}
        """,
        ".gitignore": "node_modules/\n",
    })
    log = tmp_path / "compiler.args"
    tsc = repo / "node_modules/.bin/tsc"
    tsc.parent.mkdir(parents=True)
    tsc.write_text('#!/bin/sh\nprintf "%s\\n" "$#" "$@" >> "$TSC_LOG"\n')
    tsc.chmod(0o755)
    _check_ground(run_lcb, repo, env={"TSC_LOG": str(log)})
    assert log.read_text().splitlines() == [
        arg for project in PROJECTS
        for arg in ("5", "--noEmit", "--pretty", "false", "-p", str(repo / project))
    ]

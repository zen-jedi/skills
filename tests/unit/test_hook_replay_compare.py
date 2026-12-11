"""Unit tests for `tests/tools/hook_replay/replay.py compare` (CU-07 / FOLLOWUPS L90).

Identical `scripts/` copies installed at two different locations embed their own absolute `lcb.py` path in
every hint, so `compare` used to report them as differing. The fix normalizes only each copy's actual
executable path for the diff; the `--keep` files stay raw, and any genuinely different decision, exit code,
error code or path in a finding still surfaces. The simulator below is a controlled fake (ordinary deny
payloads shaped like the hooks' real ones); no corpus is replayed here."""

from __future__ import annotations

import importlib.util
import json
import shlex
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import REPO_ROOT

REPLAY = REPO_ROOT / "tests" / "tools" / "hook_replay" / "replay.py"


@pytest.fixture
def replay(monkeypatch: pytest.MonkeyPatch):
    """The replay module with the git fixture builder and the simulator faked out."""
    sys_path = list(sys.path)
    try:
        spec = importlib.util.spec_from_file_location("hook_replay_under_test", REPLAY)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = sys_path  # the module adds phase0's helpers to sys.path at import
    monkeypatch.setattr(module, "build_lanes", lambda scripts, work: {"policy": work / "lanes" / "policy"})
    return module


def _simulator(new: Path, mutate=None, *, quote: bool = False):
    """A controlled stand-in for `replay.run`: every hook call answers with the deny payload every mode
    really emits, the hint naming this copy's absolute `lcb.py` path (shell-quoted when `quote`, as the
    hints are after CU-20/L152). `mutate` rewrites the new copy's records for genuinely different
    behavior."""

    def run(scripts: Path, all_jobs, home: Path) -> dict[tuple[str, str, str | None], dict[str, Any]]:
        out: dict[tuple[str, str, str | None], dict[str, Any]] = {}
        for lane, mode, repo, _payload, cmd in all_jobs:
            exe = str(scripts / "lcb.py")
            prefix = f"python3 {shlex.quote(exe) if quote else exe} --repo {shlex.quote(repo)}"
            out[(lane, mode, cmd)] = {
                "lane": lane,
                "mode": mode,
                "cmd": cmd,
                "rc": 2,
                "stdout": json.dumps(
                    {"decision": "deny", "reason": f"blocked: 'src/a.py'. Next: run `{prefix} verify`."},
                    sort_keys=True,
                ),
                "stderr": f"diag from {exe}\n",
            }
        if scripts == new and mutate is not None:
            mutate(out)
        return out

    return run


def _copies(tmp_path: Path):
    corpus = tmp_path / "corpus.json"
    corpus.write_text(json.dumps(["rm -rf .lcb", "cat src/a.py"]), encoding="utf-8")
    old, new = tmp_path / "old-install" / "scripts", tmp_path / "new-install" / "scripts"
    for scripts in (old, new):
        scripts.mkdir(parents=True)
        (scripts / "lcb.py").write_text("# a copy of scripts/\n", encoding="utf-8")
    return old, new, corpus


def test_identical_copies_at_two_locations_compare_equal(tmp_path: Path, replay) -> None:
    old, new, corpus = _copies(tmp_path)
    replay.run = _simulator(new)
    assert replay.compare(old, new, corpus, None) == 0


def test_identical_copies_at_an_install_path_with_spaces_compare_equal(tmp_path: Path, replay) -> None:
    old, new, corpus = _copies(tmp_path)
    spaced = tmp_path / "space pkg" / "my scripts"
    spaced.mkdir(parents=True)
    (spaced / "lcb.py").write_text("# a copy of scripts/\n", encoding="utf-8")
    for quote in (False, True):  # the unquoted hint of today and the quoted one of CU-20/L152
        replay.run = _simulator(spaced, quote=quote)
        assert replay.compare(old, spaced, corpus, None) == 0


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda out: out.update((k, {**r, "rc": 0}) for k, r in out.items()), id="exit_code"),
        pytest.param(
            lambda out: out.update(
                (k, {**r, "stdout": json.dumps({"decision": "allow"}, sort_keys=True)}) for k, r in out.items()
            ),
            id="decision",
        ),
        pytest.param(
            lambda out: out.update(
                (k, {**r, "stdout": json.dumps({"decision": "deny", "code": "other_code"}, sort_keys=True)})
                for k, r in out.items()
            ),
            id="error_code",
        ),
        pytest.param(
            lambda out: out.update(
                (k, {**r, "stdout": r["stdout"].replace("src/a.py", "src/b.py")}) for k, r in out.items()
            ),
            id="path_in_a_finding",
        ),
    ],
)
def test_genuinely_different_behavior_still_differs(tmp_path: Path, replay, mutate) -> None:
    old, new, corpus = _copies(tmp_path)
    replay.run = _simulator(new, mutate)
    assert replay.compare(old, new, corpus, None) == 1


def test_keep_files_hold_the_raw_outputs(tmp_path: Path, replay) -> None:
    old, new, corpus = _copies(tmp_path)
    replay.run = _simulator(new)
    keep = tmp_path / "keep"
    assert replay.compare(old, new, corpus, keep) == 0
    for name, scripts in (("old", old), ("new", new)):
        record = json.loads((keep / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()[0])
        assert str(scripts / "lcb.py") in record["stdout"], record
        assert "<lcb.py>" not in record["stdout"], record
        assert str(scripts / "lcb.py") in record["stderr"], record

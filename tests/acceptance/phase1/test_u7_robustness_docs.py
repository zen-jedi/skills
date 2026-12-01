"""P1.U7: hooks fail closed on a bad cwd or a fake git; OpenCode honours a policy without a scope; docs match."""

from __future__ import annotations

import re
from pathlib import Path

import p1_helpers as h

FAKE_GIT = "#!/bin/sh\necho 'fatal: not a git repository' >&2\nexit 128\n"


def test_missing_cwd_falls_back_to_repo(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    target = {"file_path": str(repo / "migrations" / "001.sql"), "content": "x"}
    decision, reason = h.hook(repo, "Write", target, cwd=repo / "deleted" / "dir")
    assert decision == "deny", reason


def test_fake_git_on_path_does_not_open_the_hooks(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    fake = h.fake_bin(tmp_path, "git", FAKE_GIT)
    target = {"file_path": "migrations/001.sql", "content": "x"}
    decision, reason = h.hook(repo, "Write", target, path_prefix=[fake])
    assert decision == "deny", reason


def test_opencode_runs_the_guard_for_a_policy_without_scope() -> None:
    text = (h.LCB_ROOT / "adapters" / "opencode" / "index.mjs").read_text(encoding="utf-8")
    assert ".lcb-policy.json" in text, "the OpenCode adapter must also trigger on a committed policy"


def test_docs_are_current() -> None:
    readme = (h.LCB_ROOT / "README.md").read_text(encoding="utf-8")
    assert "pip install -r requirements-dev.txt" in readme
    adapters = (h.LCB_ROOT / "adapters" / "README.md").read_text(encoding="utf-8")
    assert "--no-require-verify" not in adapters


def test_declared_python_matches_ci() -> None:
    readme = (h.LCB_ROOT / "README.md").read_text(encoding="utf-8")
    declared = {tuple(map(int, v.split("."))) for v in re.findall(r"(3\.\d+)\+", readme)}
    assert len(declared) == 1, f"README declares {declared}"
    ci = (h.LCB_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    matrix = re.search(r"python-version:\s*\[([^\]]+)\]", ci)
    assert matrix, "ci.yml has no python-version matrix"
    versions = [tuple(map(int, v.strip().strip("'\"").split("."))) for v in matrix.group(1).split(",")]
    assert min(versions) == next(iter(declared)), (declared, versions)

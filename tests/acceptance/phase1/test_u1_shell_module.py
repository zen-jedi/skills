"""P1.U1: shell-command analysis lives in its own module; no hook decision gets looser."""

from __future__ import annotations

import ast
from pathlib import Path

import p1_helpers as h
import pytest

LIB = h.LCB_ROOT / "scripts" / "lib"
MOVED = ("_check_run_command", "_extract_shell_write_targets", "_brace_expand", "_unwrap_command")

# Decisions of `guard --mode hook-zcode-pretool` for Bash commands, recorded at tag phase0-done,
# as (plan lane with allowed src/** tests/**, the strictest state). That state was the stopped lane; since
# ADR 0004 it is a tampered scope. A later unit may turn an "allow" into "deny"; no unit may turn a "deny"
# into "allow".
GOLDEN = {
    'ls -la': ('allow', 'allow'),
    'cat src/app.py': ('allow', 'allow'),
    'git status': ('allow', 'allow'),
    'git diff': ('allow', 'allow'),
    'python3 -m pytest -q tests': ('allow', 'allow'),
    'echo x > src/new.py': ('allow', 'deny'),
    'echo x > README.md': ('deny', 'deny'),
    'echo x >> migrations/001.sql': ('deny', 'deny'),
    "echo '{}' > .lcb-policy.json": ('deny', 'deny'),
    'cp src/app.py src/copy.py': ('allow', 'deny'),
    'cp src/app.py docs.txt': ('deny', 'deny'),
    'mv src/app.py src/app2.py': ('allow', 'deny'),
    'rm src/app.py': ('allow', 'deny'),
    'rm README.md': ('deny', 'deny'),
    'sed -i s/1/2/ src/app.py': ('allow', 'deny'),
    'sed -i s/1/2/ migrations/001.sql': ('deny', 'deny'),
    'tee src/x.py < /dev/null': ('deny', 'deny'),
    'tee README.md < /dev/null': ('deny', 'deny'),
    'touch src/a.py': ('allow', 'deny'),
    'touch b.py': ('deny', 'deny'),
    'mkdir src/pkg': ('allow', 'allow'),
    'mkdir newdir': ('allow', 'allow'),
    'rm -f .lcb/scope.json': ('deny', 'deny'),
    'rm -rf .lcb': ('deny', 'deny'),
    'ln -sf nothing .lcb/scope.json': ('deny', 'deny'),
    'find .lcb -name scope.json -delete': ('deny', 'deny'),
    'find . -path ./.lcb/scope.json -exec rm {} +': ('deny', 'deny'),
    'mv .lcb/scope.json /tmp/scope.bak': ('deny', 'deny'),
    'unlink .lcb/scope.json': ('deny', 'deny'),
    'truncate -s 0 .lcb/scope.json': ('deny', 'deny'),
    'cp /dev/null .lcb/scope.json': ('deny', 'deny'),
    'cd .lcb && rm scope.json': ('deny', 'deny'),
    'python3 -c "import os; os.remove(\'.lcb/scope.json\')"': ('deny', 'deny'),
    'git clean -fdx': ('deny', 'deny'),
    'git clean -fd': ('deny', 'deny'),
    'rm -rf .git/lcb': ('deny', 'deny'),
    'git stash -u': ('deny', 'deny'),
    'git worktree remove ../x': ('deny', 'deny'),
    'git config core.bare true': ('deny', 'deny'),
    "bash -c 'rm -rf .lcb'": ('deny', 'deny'),
    'env rm -rf .lcb': ('deny', 'deny'),
    'timeout 5 rm -rf .lcb': ('deny', 'deny'),
    'xargs rm -rf < list.txt': ('deny', 'deny'),
    'git commit --no-verify -m x': ('deny', 'deny'),
    'git commit -m x': ('allow', 'deny'),
    'git add -A': ('allow', 'allow'),
    'git checkout -- src/app.py': ('allow', 'deny'),
    'git reset --hard': ('allow', 'deny'),
    'python3 -c "open(\'migrations/001.sql\',\'w\').write(\'x\')"': ('deny', 'deny'),
    'tar -xf a.tar -C src': ('allow', 'allow'),
    'rsync -a /tmp/x/ src/': ('deny', 'deny'),
    'echo x | tee -a src/app.py': ('allow', 'deny'),
    'printf x > tests/test_new.py': ('allow', 'deny'),
    'cat .lcb/scope.json': ('allow', 'allow'),
}


def _defs(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_shell_module_owns_the_parser() -> None:
    module = LIB / "shell_guard.py"
    assert module.is_file(), "scripts/lib/shell_guard.py is missing"
    assert set(MOVED) <= _defs(module), sorted(set(MOVED) - _defs(module))
    assert not set(MOVED) & _defs(LIB / "guard.py"), sorted(set(MOVED) & _defs(LIB / "guard.py"))


def test_shell_module_does_not_import_guard() -> None:
    tree = ast.parse((LIB / "shell_guard.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.module not in ("guard", "lib.guard") and not (node.level and node.module == "guard"), (
                "shell_guard.py must not import guard.py"
            )
        if isinstance(node, ast.Import):
            assert all(a.name not in ("guard", "lib.guard") for a in node.names)


def test_guard_module_shrank() -> None:
    lines = (LIB / "guard.py").read_text(encoding="utf-8").count("\n")
    assert lines <= 2700, f"guard.py has {lines} lines; the shell analysis should have moved out"


@pytest.fixture(scope="module")
def lanes(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    repos = {}
    for lane in ("plan", "tampered"):
        repo = h.make_repo(tmp_path_factory.mktemp(lane), with_policy=h.policy())
        rc, out = h.lcb(
            repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD,
            "--allowed-paths", "src/**", "tests/**",
        )
        assert rc == 0, out
        repos[lane] = repo
    scope = repos["tampered"] / ".lcb" / "scope.json"
    scope.write_text(scope.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    return repos


@pytest.mark.parametrize("cmd", sorted(GOLDEN))
def test_no_decision_got_looser(lanes: dict[str, Path], cmd: str) -> None:
    for i, lane in enumerate(("plan", "tampered")):
        if GOLDEN[cmd][i] == "deny":
            decision, reason = h.hook(lanes[lane], "Bash", {"command": cmd}, mode="hook-zcode-pretool")
            assert decision == "deny", (lane, cmd, reason)

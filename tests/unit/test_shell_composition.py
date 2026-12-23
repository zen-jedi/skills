"""Composition contracts for the shell parser and recursive wrapper checks."""

import subprocess
import sys

import pytest

from conftest import SCRIPTS_DIR
from lib import shell_work, wrapper_writes


@pytest.mark.parametrize("first, second", [
    ("positional_params", "wrapper_writes"),
    ("wrapper_writes", "positional_params"),
])
def test_shell_helpers_load_without_the_walker(first, second):
    script = """
import sys
sys.path.insert(0, sys.argv[1])
for helper in sys.argv[2:]:
    __import__("lib." + helper)
assert "lib.shell_guard" not in sys.modules
from lib import shell_commands, shell_guard, shell_work
tokens = ["taskset", "1", "echo", "a b"]
assert shell_guard._unwrap_command(tokens) == shell_commands.unwrap_command(tokens) == (tokens[2:], None)
assert shell_guard._unwrap_command(tokens, enrolled=False) == (None, None)
assert shell_guard._unwrap_command(["env", "echo"], enrolled=False) == (["echo"], None)
assert shell_guard._Budget is shell_work._Budget
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", script, str(SCRIPTS_DIR), first, second],
                   check=True, timeout=30)


@pytest.mark.parametrize("wrapper, prefix", [
    (wrapper_writes.time_output_denial, ["time", "-p"]),
    (wrapper_writes.busybox_applet_denial, ["busybox"]),
])
def test_nested_command_preserves_the_callers_budget_and_result(tmp_path, wrapper, prefix):
    budget = shell_work._Budget([100, 1000])
    policy = {"protected_paths": []}
    existing = set()
    calls = []

    def check_write(*args, **kwargs):
        pytest.fail("read-only command should have no direct write")

    def recheck(root, cwd, scope, program, paths, active_policy, **kwargs):
        assert root == cwd == tmp_path
        assert scope is None and active_policy is policy and paths is existing
        assert kwargs["check_write"] is check_write
        assert kwargs["_work_budget"] is budget and kwargs["_depth"] == 2
        calls.append(list(program.commands[0].argv))
        return "nested decision"

    extra = ({tmp_path}, None) if wrapper is wrapper_writes.time_output_denial else ()
    result = wrapper(tmp_path, tmp_path, None, policy, [*prefix, "echo", "a b"], existing,
                     check_write, budget, 1, *extra, recheck=recheck)
    assert result == "nested decision"
    assert calls == [["echo", "a b"]]
    assert budget[0] == 99 and budget[1] < 1000

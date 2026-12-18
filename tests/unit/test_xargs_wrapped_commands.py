"""P0.U11: the command run on input paths may be hidden by an applet or env split."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import init_git_repo
from lib import guard
from lib.shell_guard import _check_run_command

POLICY = {
    "schema_version": "1.0", "verify_commands": [["true"]], "ci_commands": [["true"]],
    "protected_paths": ["migrations/**"], "locked_tests": [], "approvers": [],
}
SCOPE = {
    "lane": "direct", "allowed_paths": ["**"], "locked_test_paths": [],
    "max_nontest_files": 10, "tampered": None,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return init_git_repo(tmp_path_factory.mktemp("xargs") / "repo", files={
        "src/a.py": "x = 1\n", "migrations/a.sql": "SELECT 1;\n",
    })


def _check(repo: Path, line: str, *, scoped: bool = True, budget: list[int] | None = None) -> str | None:
    return _check_run_command(
        repo, repo, SCOPE if scoped else None, line, set(), POLICY,
        check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize("line", [
    "xargs busybox rm -rf < list.txt",
    "xargs -n 2 -P 4 /bin/busybox mv",
    "xargs -I '{}' busybox cp '{}' out",
    "xargs busybox busybox env rm -rf",
    "xargs env busybox timeout 5 rm",
    "xargs timeout 5 busybox find",
    "parallel busybox unlink ::: src/a.py",
    "xargs env -S'rm -rf'",
    "xargs -- env -S 'rm -rf'",
    "xargs env -iS'X=1 rm -rf'",
    "xargs env --split-string='busybox rm -rf'",
    "xargs env --split-string 'timeout 5 rm'",
    "xargs env -S '-u UNUSED' busybox rm",
    "xargs env -S 'odd-name=one rm'",
    "xargs env -S '# comment' rm",
    "xargs -I ITEM env -S ITEM",
    "parallel busybox {} ::: rm", "parallel {} ::: rm",
    "xargs env -S 'env -S' 'busybox' rm",
    "xargs env -S 'env -S \"rm -rf\"'",
    "xargs env -S 'bash -o pipefail -c \"rm target\"'",
    "xargs env -S 'sh -c' 'rm target'",
    "parallel env -S 'rm -rf' ::: src/a.py",
    "xargs busybox env -S 'rm -rf'",
    "xargs env -- FLAG=ok busybox rm",
    "xargs bash -o pipefail -c 'rm target'",
    "xargs env rm -rf",
])
def test_unknown_input_targets_are_denied(repo: Path, line: str) -> None:
    reason = _check(repo, line)
    assert reason and "Next:" in reason, (line, reason)


@pytest.mark.parametrize("line", [
    "xargs busybox cat", "xargs -n 2 env busybox printf '%s'", "xargs busybox timeout 5 ls",
    "xargs env -S'cat -n'", "xargs env -S 'printf \"%s %s\"' rm",
    "xargs env -S 'echo' '>' migrations/a.sql", "xargs env -S 'env -S \"cat -n\"'",
    "xargs env -S 'sh -c' 'printf hello'", "xargs env -u busybox cat",
    "xargs -I busybox echo rm", "parallel env -S 'cat' ::: rm busybox",
    "xargs -I ITEM env -S cat ITEM", "parallel busybox cat {} ::: rm",
    "xargs env -S 'printf \"#ok\"'", "xargs env -S 'printf foo#bar'",
    "xargs env -S 'env -S' 'busybox' cat",
    "xargs -I ITEM ITEM -rf", "xargs -I SLOT busybox cat SLOT",
    "xargs echo busybox rm", "xargs bash -o pipefail -c 'printf hello'",
])
def test_readers_and_literal_arguments_stay_allowed(repo: Path, line: str) -> None:
    assert _check(repo, line) is None, line


@pytest.mark.parametrize("line", [
    "xargs busybox rm -rf", "xargs env -S 'rm -rf'", "parallel busybox unlink",
])
def test_no_inferred_target_without_a_scope(repo: Path, line: str) -> None:
    assert _check(repo, line, scoped=False) is None


@pytest.mark.parametrize("line", [
    "xargs env -S '   '", "xargs env -S 'X=one'",
    "xargs env -S '\"unfinished'", "xargs env -S '${TOOL} -rf'",
    "xargs env -S 'env -S' 'env -S' 'env -S' 'env -S' 'rm'",
])
def test_unreadable_and_excessively_nested_commands_fail_closed(repo: Path, line: str) -> None:
    reason = _check(repo, line)
    assert reason and "Next:" in reason, (line, reason)


@pytest.mark.parametrize("budget", [[0, 8192], [4096, 1]])
def test_split_recheck_charges_the_shared_budget(repo: Path, budget: list[int]) -> None:
    reason = _check(repo, "xargs env -S 'cat -n'", budget=budget)
    assert reason and "Next:" in reason and min(budget) < 0, (budget, reason)

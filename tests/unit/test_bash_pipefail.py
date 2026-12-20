"""Exact Bash pipefail clusters may run literal readers under the normal guard."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

SCOPE = {
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
    "tampered": None, "max_nontest_files": 2,
}
POLICY = {"protected_paths": ["migrations/**"], "locked_tests": [], "approvers": []}
PREFIXES = (
    "-e", "-u", "-x", "-eu", "-ex", "-eux", "-o pipefail", "-eo pipefail",
    "-euo pipefail", "-euxo pipefail", "-e -u", "-e -x", "-e -u -x", "-e -o pipefail",
    "-u -o pipefail", "-x -o pipefail", "-eu -o pipefail", "-ex -o pipefail",
    "-e -u -o pipefail", "-e -u -x -o pipefail",
)


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("bash") / "repo", files={
        "src/app.py": "", "migrations/001.sql": "",
    })


def check(repo, line, scope=SCOPE, policy=POLICY, budget=None):
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), policy, check_write=guard._check_proposed_write,
        _work_budget=budget,
    )


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("scope", [None, SCOPE])
def test_exact_spellings_keep_protected_writes_blocked(repo, prefix, scope):
    for script in ("rm migrations/001.sql", "echo x > migrations/001.sql", "rm .lcb/scope.json"):
        assert "Next:" in (check(repo, f"bash {prefix} -c '{script}'", scope) or "")
    assert check(repo, f"bash {prefix} -c 'ls src'", scope) is None


@pytest.mark.parametrize("reads", ["ls;cat src/app.py", "ls src; cat src/app.py"])
def test_each_quoted_reader_is_checked_independently_of_spacing(repo, reads):
    assert check(repo, f"bash -euo pipefail -c '{reads}'") is None
    assert check(repo, f"bash -euo pipefail -c '{reads}; touch src/output'")


def test_exact_cluster_uses_the_recursive_guard(repo):
    line = '/bin/bash -euo pipefail -c "cat src/app.py"'
    assert check(repo, line, policy=None) is None
    assert "nested shell commands" in check(repo, line, budget=[0])
    assert check(repo, "bash -euo pipefail -c 'cat .lcb/scope.json'", None) is None
    assert "LCB state" in check(repo, "bash -euo pipefail -c 'cat .lcb/scope.json'")
    assert check(repo, "bash -euo pipefail -c 'echo x > README.md'", policy=None)


def test_mid_cluster_literal_read(repo):
    assert check(repo, "bash -eou pipefail -c 'ls src'") is None


@pytest.mark.parametrize("line", [
    "sh -euo pipefail -c 'ls src'", "busybox bash -euo pipefail -c 'ls src'",
    "bash -euo posix -c 'ls src'",
    "bash -euo pipefail -c 'ls src' arg", "bash -euo pipefail -c $'ls src'",
    "bash -euo pipefail -c 'ls '$'src'", 'bash -euo pipefail -c "$script"',
    "bash -euo pipefail -c 'ls src' > src/out", "bash -euo pipefail -c 'touch src/out'",
    "bash -euo pipefail -c 'ls src; touch src/out'", "bash -euo pipefail -c 'cat src/app.py > src/out'",
])
def test_other_cluster_forms_keep_the_previous_refusal(repo, line):
    assert "Next:" in (check(repo, line) or "")

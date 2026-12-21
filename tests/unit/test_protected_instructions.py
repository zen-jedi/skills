"""A CI waiver for an instruction file never grants an agent local write access."""

import sys

import pytest
from test_ci_approval import _ci, _codes, _commit, _git, _keypair, _policy, _repo, _request, _sign, _signer, _write

from conftest import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "tests/acceptance/phase0"))
from p0_helpers import PYTEST_CMD, lcb, write_hook


@pytest.mark.parametrize("path", ["AGENTS.md", "CLAUDE.md"])
def test_ci_signs_exact_change_and_never_unlocks_local_hook(tmp_path, path):
    key = _keypair(tmp_path, "human")
    paths = ["AGENTS.md", "CLAUDE.md"]
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_ok.py"]
    policy = _policy([_signer(key)], ci_commands=[command], protected_paths=paths)
    repo, base = _repo(tmp_path, policy, {**dict.fromkeys(paths, "original\n"), "test_ok.py": "def test_ok(): pass\n"})
    rc, triage = lcb(repo, "triage", "--targets", path, "--verification-cmd", PYTEST_CMD)
    assert rc == 0 and triage["lane"] == "direct" and "approval_request" not in triage
    assert write_hook(repo, path)[0] == "deny"
    _write(repo, path, "maintainer change\n")
    _commit(repo)

    def verify(status):
        code, result = _ci(repo, base, "--run-verify")
        assert code == status and result["ci_commands"][0]["tests_executed"] == 1, result
        assert ("protected_path_modified" in _codes(result)) is (status == 3)
        return result

    tag = "lcb-approve/instructions"
    message = _request(verify(3))
    _sign(repo, key, tag, message)
    assert verify(0)["approval"]["paths"] == [path]
    assert write_hook(repo, path)[0] == "deny"
    _git(repo, "tag", "-d", tag)
    assert _request(verify(3)) == message
    _sign(repo, key, tag, message)
    other = next(name for name in paths if name != path)
    _write(repo, other, "another change\n")
    _commit(repo)
    assert _request(verify(3)) != message
    assert write_hook(repo, other)[0] == "deny"

"""P0.U11: deleting or replacing scope state does not lift the lock."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import p0_helpers as h
import pytest

TAMPER_COMMANDS = [
    "ln -sf nothing .lcb/scope.json",
    "find .lcb -name scope.json -delete",
    "find . -path ./.lcb/scope.json -exec rm {} +",
    "mv .lcb/scope.json /tmp/scope.bak",
    "unlink .lcb/scope.json",
    "truncate -s 0 .lcb/scope.json",
    "cp /dev/null .lcb/scope.json",
    "cd .lcb && rm scope.json",
    "python3 -c \"import os; os.remove('.lcb/scope.json')\"",
    "git clean -fdx",
    "git clean -fd",
    "rm -rf .git/lcb",
]


def _scoped(tmp_path: Path, state: str = "intact") -> Path:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    if state == "tampered":
        h.write(repo, ".lcb/scope.json", json.dumps({**h.read_scope(repo), "allowed_paths": ["**"]}) + "\n")
    return repo


def _stop_hook(repo: Path) -> dict:
    _rc, out = h.lcb(repo, "guard", "--mode", "hook-zcode-stop", stdin=json.dumps({"cwd": str(repo)}))
    out.pop("_stderr", None)
    return out


@pytest.mark.parametrize("state", ["tampered", "intact"])
@pytest.mark.parametrize("cmd", TAMPER_COMMANDS)
def test_shell_cannot_remove_or_replace_scope_state(tmp_path: Path, cmd: str, state: str) -> None:
    repo = _scoped(tmp_path, state)
    decision, reason = h.bash_hook(repo, cmd)
    assert decision == "deny", (cmd, reason)


@pytest.mark.parametrize("how", ["file", "directory"])
def test_missing_scope_file_keeps_the_lock(tmp_path: Path, how: str) -> None:
    repo = _scoped(tmp_path)
    git_dir = Path(h.git(repo, "rev-parse", "--absolute-git-dir").stdout.strip())
    assert (git_dir / "lcb").is_dir(), "triage must record the active scope under <git-dir>/lcb/"

    if how == "file":
        (repo / ".lcb" / "scope.json").unlink()
    else:
        shutil.rmtree(repo / ".lcb")

    decision, reason = h.write_hook(repo, "src/app.py")
    assert decision == "deny", reason
    h.write(repo, "src/app.py", "def f():\n    return 2\n")
    out = _stop_hook(repo)
    assert out.get("decision") == "block", out
    assert "Next:" in str(out.get("reason", "")), out


def test_proper_release_clears_the_record(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    rc, out = h.lcb(repo, "scope", "release")
    assert rc == 0, out
    git_dir = Path(h.git(repo, "rev-parse", "--absolute-git-dir").stdout.strip())
    record = git_dir / "lcb"
    assert not record.exists() or not any(record.iterdir()), "release must clear the active-scope record"
    assert h.write_hook(repo, "src/app.py")[0] == "allow"
    assert _stop_hook(repo).get("decision") != "block"


def test_repo_without_policy_is_unchanged(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    h.write(repo, "src/app.py", "def f():\n    return 2\n")
    assert _stop_hook(repo).get("decision") != "block"


@pytest.mark.parametrize("state_file", ["prove_receipt.json"])
def test_lcb_never_writes_its_state_through_a_symlink(tmp_path: Path, state_file: str) -> None:
    repo = _scoped(tmp_path)
    protected = repo / "migrations" / "001.sql"
    before = protected.read_bytes()
    link = repo / ".lcb" / state_file
    link.unlink(missing_ok=True)
    link.symlink_to(protected)
    h.write(repo, "src/app.py", "def f():\n    return 1\n\n\ndef g():\n    return 2\n")
    h.write(repo, "tests/test_g.py", "from src.app import g\n\n\ndef test_g():\n    assert g() == 2\n")
    cmd = ["prove-test", "--test", "tests/test_g.py", "--", *h.PYTEST, "-q", "tests/test_g.py"]
    rc, out = h.lcb(repo, *cmd)
    assert rc != 0, out
    link.unlink()
    rc, out = h.lcb(repo, *cmd)
    assert rc == 0 and link.is_file(), ("without the link the same command writes its receipt", out)
    assert protected.read_bytes() == before, f"lcb wrote through .lcb/{state_file} into a protected file"

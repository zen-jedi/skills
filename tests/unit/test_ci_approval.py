"""Unit tests for P1.U6: a signed `lcb-approve` tag waives a protected or policy change in CI only for the
exact diff a base-policy approver signed, read before any `ci_commands` entry runs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

from lib.approval import approval_id, verify_approval
from lib.policy import read_policy_at

REPO_ROOT = Path(__file__).resolve().parents[2]
LCB = REPO_ROOT / "scripts" / "lcb.py"
APPROVABLE = {"protected_path_modified", "policy_modified"}
MIGRATION = "migrations/001.sql"


def _env(home: Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE", "PYTEST_ADDOPTS"):
        env.pop(key, None)
    env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(["git", "-C", str(repo), *args], env=_env(repo.parent), capture_output=True, text=True,
                         check=True)
    return res.stdout.strip()


def _write(repo: Path, rel: str, text: str) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text, encoding="utf-8")


def _commit(repo: Path, msg: str = "change") -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _keypair(tmp_path: Path, name: str) -> Path:
    if shutil.which("ssh-keygen") is None:
        pytest.fail("ssh-keygen is required for approval signing (install openssh-client)")
    key = tmp_path / f"{name}_key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True)
    return key


def _signer(key: Path) -> str:
    return f"{key.stem}@example.com " + key.with_name(key.name + ".pub").read_text(encoding="utf-8").strip()


def _policy(approvers: list[str], **overrides: object) -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "verify_commands": [[sys.executable, "-m", "pytest"]],
        "ci_commands": [[sys.executable, "-c", "pass"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": [],
        "approvers": approvers,
        **overrides,
    }


def _sign(repo: Path, key: Path, tag: str, message: str) -> None:
    _git(repo, "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}.pub", "tag", "-s", "-m", message, tag)


def _ci(repo: Path, base: str, *extra: str, env: dict[str, str] | None = None) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(LCB), "--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base, *extra],
        env={**_env(repo.parent), **(env or {})}, capture_output=True, text=True, check=False,
    )
    return proc.returncode, json.loads(proc.stdout)


def _codes(out: dict) -> set[str]:
    return {v["code"] for v in out["violations"]}


def _request(out: dict) -> str:
    req = out["approval_request"]
    assert req["message"] == f"lcb-approve {req['id']}", out
    return req["message"]


@pytest.fixture
def keys(tmp_path: Path) -> tuple[Path, Path]:
    return _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")


def _repo(tmp_path: Path, policy: dict[str, object], files: dict[str, str] | None = None) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"),
                     ("tag.gpgsign", "false")):
        _git(repo, "config", key, val)
    for rel, text in {"README.md": "# r\n", MIGRATION: "create table t (id int);\n",
                      ".lcb-policy.json": json.dumps(policy, indent=2) + "\n", **(files or {})}.items():
        _write(repo, rel, text)
    base = _commit(repo, "base")
    _git(repo, "checkout", "-q", "-b", "change")
    return repo.resolve(), base


@pytest.fixture
def repo(tmp_path: Path, keys: tuple[Path, Path]) -> tuple[Path, str]:
    return _repo(tmp_path, _policy([_signer(keys[0])]))


def _approve_current(repo: Path, base: str, key: Path, tag: str) -> str:
    rc, out = _ci(repo, base)
    assert rc == 3 and _codes(out) & APPROVABLE, out
    message = _request(out)
    _sign(repo, key, tag, message)
    return message


def test_approved_diff_passes_and_the_output_names_the_tag(repo: tuple[Path, str], keys: tuple[Path, Path]) -> None:
    root, base = repo
    _write(root, MIGRATION, "create table t (id int, name text);\n")
    _commit(root)
    _approve_current(root, base, keys[0], "lcb-approve/m1")
    rc, out = _ci(root, base)
    assert rc == 0, out
    assert out["approval"]["tag"] == "lcb-approve/m1" and out["approval"]["paths"] == [MIGRATION], out
    assert out["approval"]["id"] == out["approval_request"]["id"], out
    schema = json.loads((REPO_ROOT / "schemas" / "guard_result.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(out, schema)


def test_hint_names_the_request_to_sign(repo: tuple[Path, str]) -> None:
    root, base = repo
    _write(root, MIGRATION, "drop table t;\n")
    _commit(root)
    _rc, out = _ci(root, base)
    [violation] = [v for v in out["violations"] if v["code"] == "protected_path_modified"]
    assert out["approval_request"]["message"] in violation["message"] and "Next:" in violation["message"], out


def test_same_paths_on_a_different_base_are_not_covered(tmp_path: Path, keys: tuple[Path, Path]) -> None:
    root, old_base = _repo(tmp_path, _policy([_signer(keys[0])]))
    _git(root, "checkout", "-q", "main")
    _write(root, "README.md", "# r2\n")
    new_base = _commit(root, "main moves on")
    _git(root, "checkout", "-q", "change")
    _git(root, "merge", "-q", "--ff-only", "main")
    _write(root, MIGRATION, "create table t (id int, name text);\n")
    _commit(root)
    # Both bases are ancestors with the same policy and the same blob at HEAD; only the base differs.
    _rc, old_out = _ci(root, old_base)
    _rc, new_out = _ci(root, new_base)
    assert old_out["approval_request"]["id"] != new_out["approval_request"]["id"]
    _sign(root, keys[0], "lcb-approve/old-base", _request(old_out))
    rc, out = _ci(root, new_base)
    assert rc == 3 and "protected_path_modified" in _codes(out), out
    assert _ci(root, old_base)[0] == 0


def test_a_tag_for_an_earlier_version_does_not_cover_a_later_one(
    repo: tuple[Path, str], keys: tuple[Path, Path]
) -> None:
    root, base = repo
    _write(root, MIGRATION, "create table t (id int, name text);\n")
    _commit(root, "v1")
    _approve_current(root, base, keys[0], "lcb-approve/v1")
    for text in ("drop table t;\n", "create table t (id int, name text);  \n"):
        _write(root, MIGRATION, text)
        _commit(root, "v2")
        rc, out = _ci(root, base)
        assert rc == 3 and "protected_path_modified" in _codes(out), out
    # The signature binds content, not history: the exact approved content at HEAD is covered again.
    _write(root, MIGRATION, "create table t (id int, name text);\n")
    _commit(root, "back to v1")
    assert _ci(root, base)[0] == 0


@pytest.mark.parametrize("change", ["delete", "rename_out", "rename_within", "exec_bit", "symlink"])
def test_an_edit_approval_does_not_cover_a_delete_rename_or_retype(
    repo: tuple[Path, str], keys: tuple[Path, Path], change: str
) -> None:
    root, base = repo
    edited = "create table t (id int, name text);\n"
    _write(root, MIGRATION, edited)
    _commit(root, "edit")
    _approve_current(root, base, keys[0], "lcb-approve/edit")
    if change == "delete":
        _git(root, "rm", "-q", MIGRATION)
    elif change == "rename_out":
        _git(root, "mv", MIGRATION, "docs.sql")
    elif change == "rename_within":
        _git(root, "mv", MIGRATION, "migrations/002.sql")
    elif change == "exec_bit":
        (root / MIGRATION).chmod(0o755)
    else:
        (root / MIGRATION).unlink()
        (root / MIGRATION).symlink_to(edited)  # a symlink whose target text equals the approved blob
    _commit(root, change)
    rc, out = _ci(root, base)
    assert rc == 3 and "protected_path_modified" in _codes(out), out


def test_a_deletion_is_approved_on_its_own_request(repo: tuple[Path, str], keys: tuple[Path, Path]) -> None:
    root, base = repo
    _git(root, "mv", MIGRATION, "notes.sql")
    _commit(root, "move it out of migrations/")
    _approve_current(root, base, keys[0], "lcb-approve/del")
    rc, out = _ci(root, base)
    assert rc == 0, out
    # Putting new content back at the deleted path is not what was signed.
    _write(root, MIGRATION, "drop table t;\n")
    _commit(root, "re-add")
    rc, out = _ci(root, base)
    assert rc == 3 and "protected_path_modified" in _codes(out), out


def test_a_tag_valid_only_under_the_changes_own_policy_is_ignored(
    repo: tuple[Path, str], keys: tuple[Path, Path]
) -> None:
    human, agent = keys
    root, base = repo
    _write(root, ".lcb-policy.json", json.dumps(_policy([_signer(human), _signer(agent)]), indent=2) + "\n")
    _write(root, MIGRATION, "drop table t;\n")
    _commit(root, "add my own key and sneak in a migration")
    _rc, out = _ci(root, base)
    assert {"policy_modified", "protected_path_modified"} <= _codes(out), out
    message = _request(out)
    _sign(root, agent, "lcb-approve/self", message)
    # The attack is real: under the change's own policy the agent's tag verifies.
    expected = message.split()[1]
    assert verify_approval(root, read_policy_at(root, "HEAD"), "lcb-approve/self", expected)["tag"]
    rc, out = _ci(root, base)
    assert rc == 3 and {"policy_modified", "protected_path_modified"} <= _codes(out), out
    assert [r["tag"] for r in out["approval_rejected"]] == ["lcb-approve/self"], out
    jsonschema.validate(out, json.loads((REPO_ROOT / "schemas" / "guard_result.schema.json").read_text(encoding="utf-8")))


def test_base_policy_without_approvers_waives_nothing(tmp_path: Path, keys: tuple[Path, Path]) -> None:
    root, base = _repo(tmp_path, _policy([]))
    _write(root, MIGRATION, "drop table t;\n")
    _commit(root)
    _approve_current(root, base, keys[0], "lcb-approve/any")
    rc, out = _ci(root, base)
    assert rc == 3 and "protected_path_modified" in _codes(out), out


@pytest.mark.parametrize("valid_first", [True, False])
def test_two_tags_one_valid(repo: tuple[Path, str], keys: tuple[Path, Path], valid_first: bool) -> None:
    human, agent = keys
    root, base = repo
    _write(root, MIGRATION, "drop table t;\n")
    _commit(root)
    _rc, out = _ci(root, base)
    message = _request(out)
    names = ["lcb-approve/a", "lcb-approve/b"]
    good, bad = names if valid_first else names[::-1]
    _sign(root, agent, bad, message)
    _sign(root, human, good, message)
    rc, out = _ci(root, base)
    assert rc == 0 and out["approval"]["tag"] == good, out
    if not valid_first:
        assert [r["tag"] for r in out["approval_rejected"]] == [bad], out


def test_two_tags_neither_valid_for_this_diff(repo: tuple[Path, str], keys: tuple[Path, Path]) -> None:
    """A human tag for an earlier version and an agent tag for the current one do not add up to approval."""
    human, agent = keys
    root, base = repo
    _write(root, MIGRATION, "create table t (id int, name text);\n")
    _commit(root, "v1")
    _approve_current(root, base, human, "lcb-approve/human-v1")
    _write(root, MIGRATION, "drop table t;\n")
    _commit(root, "v2")
    _approve_current(root, base, agent, "lcb-approve/agent-v2")
    rc, out = _ci(root, base)
    assert rc == 3 and "protected_path_modified" in _codes(out), out
    # The human's tag also carries a valid signature over a different id, so it never matched the request.
    assert [r["tag"] for r in out["approval_rejected"]] == ["lcb-approve/agent-v2"], out


def test_approval_does_not_cover_uncommitted_changes(
    repo: tuple[Path, str], keys: tuple[Path, Path]
) -> None:
    root, base = repo
    _write(root, MIGRATION, "create table t (id int, name text);\n")
    _commit(root)
    _approve_current(root, base, keys[0], "lcb-approve/m")
    _write(root, MIGRATION, "drop table t;\n")  # a step before the guard rewrote the checked-out file
    rc, out = _ci(root, base)
    assert rc == 3 and "protected_path_modified" in _codes(out), out
    assert any("uncommitted" in r["reason"] for r in out["approval_rejected"]), out


MAKE_TAG = """\
import os, pathlib, subprocess
msg = pathlib.Path("approve.txt")
if msg.exists():
    subprocess.run(["git", "-c", "gpg.format=ssh", "-c", "user.signingkey=" + os.environ["HUMAN_KEY"] + ".pub",
                    "tag", "-s", "-m", msg.read_text().strip(), "lcb-approve/during-ci"], check=True)
"""


def test_a_tag_created_by_a_ci_command_does_not_count(tmp_path: Path, keys: tuple[Path, Path]) -> None:
    """Tags are read before the first ci_commands entry: one made during the run is not seen by it."""
    human = keys[0]
    policy = _policy([_signer(human)], ci_commands=[[sys.executable, "make_tag.py"], [sys.executable, "-c", "pass"]])
    root, base = _repo(tmp_path, policy, {"make_tag.py": MAKE_TAG})
    _write(root, MIGRATION, "drop table t;\n")
    _commit(root)
    _rc, out = _ci(root, base, "--run-verify")
    _write(root, "approve.txt", _request(out) + "\n")  # not protected, so the request id stays the same
    _commit(root, "the change's own code will sign during CI")
    env = {"HUMAN_KEY": str(human)}
    rc, out = _ci(root, base, "--run-verify", env=env)
    assert all(r["exit_code"] == 0 for r in out["ci_commands"]), out
    assert _git(root, "tag", "-l", "lcb-approve/during-ci"), "the ci_commands entry did not create the tag"
    assert rc == 3 and "protected_path_modified" in _codes(out) and "approval" not in out, out
    # The tag itself is valid: a later run, which reads it before its ci_commands, accepts it.
    _git(root, "rm", "-q", "approve.txt")
    _commit(root, "stop tagging")
    rc, out = _ci(root, base, "--run-verify", env=env)
    assert rc == 0 and out["approval"]["tag"] == "lcb-approve/during-ci", out


def test_local_approval_does_not_lift_a_stop_with_more_criteria(tmp_path: Path, keys: tuple[Path, Path]) -> None:
    """A signature for one set of stop criteria cannot lift a triage that triggered another."""
    human = keys[0]
    root, _base = _repo(tmp_path, _policy([_signer(human)]))
    _git(root, "checkout", "-q", "main")
    triage = [sys.executable, str(LCB), "--repo", str(root), "triage", "--targets", MIGRATION,
              "--verification-cmd", f"{sys.executable} -m pytest"]

    def run(*extra: str) -> tuple[int, dict]:
        proc = subprocess.run([*triage, *extra], env=_env(root.parent), capture_output=True, text=True, check=False)
        return proc.returncode, json.loads(proc.stdout)

    rc, shown = run("--dry-run")
    assert rc == 4 and "mixed_tidy_and_fix" not in shown["stop_criteria_triggered"], shown
    _sign(root, human, "lcb-approve/seam", shown["approval_request"]["message"])
    rc, mixed = run("--dry-run", "--intent", "mixed")
    assert "mixed_tidy_and_fix" in mixed["stop_criteria_triggered"], mixed
    assert mixed["approval_request"]["id"] != shown["approval_request"]["id"]
    expected = approval_id(mixed["base_ref"], mixed["targets"], mixed["stop_criteria_triggered"])
    assert mixed["approval_request"]["id"] == expected
    rc, out = run("--intent", "mixed", "--approval", "lcb-approve/seam")
    assert (rc, out.get("code")) == (3, "approval_invalid"), out
    assert not (root / ".lcb" / "scope.json").exists()
    rc, out = run("--approval", "lcb-approve/seam")
    assert rc == 0 and out["approval"]["tag"] == "lcb-approve/seam", out

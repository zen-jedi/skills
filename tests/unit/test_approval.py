"""Unit tests for P0.U6: signed `lcb-approve <id>` tags replace `--allow-public-api` under a policy."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib.approval import approval_id, verify_approval
from lib.git_ops import EXIT_OK, EXIT_POLICY_FAIL, EXIT_STOP_FOR_HUMAN, LcbError
from lib.policy import read_policy_at

Runner = Callable[..., subprocess.CompletedProcess[str]]
SCOPE = Path(".lcb") / "scope.json"
TARGET = "migrations/001.sql"

# A fake ssh-keygen must drain the payload git pipes to `-Y verify`, or git can hit EPIPE and fail
# before the attack is exercised. `find-principals` inherits the caller's stdin, so it must not read it.
_FAKE_KEYGEN_HEAD = '#!/bin/sh\ncase "$*" in *find-principals*) ;; *) cat >/dev/null ;; esac\n'


def _keypair(tmp_path: Path, name: str) -> Path:
    if shutil.which("ssh-keygen") is None:
        pytest.fail("ssh-keygen is required for approval signing (install openssh-client)")
    key = tmp_path / f"{name}_key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True)
    return key


def _pub(key: Path) -> str:
    return key.with_name(key.name + ".pub").read_text(encoding="utf-8").strip()


def _repo(tmp_path: Path, approver: Path | None) -> Path:
    files = {
        "README.md": "# r\n",
        "src/app.py": "x = 1\n",
        "tests/test_app.py": "def test_x():\n    assert True\n",
        TARGET: "create table t (id int);\n",
        "migrations/002.sql": "create table u (id int);\n",
    }
    if approver is not None:
        policy = {
            "schema_version": "1.0",
            "verify_commands": [["pytest"]],
            "ci_commands": [["pytest"]],
            "protected_paths": ["migrations/**"],
            "locked_tests": [],
            "approvers": [f"human@example.com {_pub(approver)}"],
        }
        files[".lcb-policy.json"] = json.dumps(policy) + "\n"
    repo = init_git_repo(tmp_path / "repo", files=files)
    git_run(repo, "config", "tag.gpgsign", "false")
    return repo


def _sign(repo: Path, key: Path, tag: str, message: str) -> None:
    git_run(repo, "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}.pub", "tag", "-s", "-m", message, tag)


def _lcb(run_lcb: Runner, repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), *args)
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


def _triage(run_lcb: Runner, repo: Path, *extra: str, targets: tuple[str, ...] = (TARGET,)) -> tuple[int, dict[str, Any]]:
    return _lcb(run_lcb, repo, "triage", "--targets", *targets, "--verification-cmd", "pytest", *extra)


def _hook(run_lcb: Runner, repo: Path, tool: str, tool_input: dict[str, Any]) -> str:
    payload = json.dumps({"cwd": str(repo), "tool_name": tool, "tool_input": tool_input})
    res = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    return json.loads(res.stdout)["hookSpecificOutput"]["permissionDecision"]


def _write(run_lcb: Runner, repo: Path, rel: str) -> str:
    return _hook(run_lcb, repo, "Write", {"file_path": rel, "content": "x\n"})


def _approved(run_lcb: Runner, repo: Path, human: Path, tag: str = "lcb-approve/ok") -> dict[str, Any]:
    rc, out = _triage(run_lcb, repo)
    assert rc == EXIT_STOP_FOR_HUMAN, out
    _sign(repo, human, tag, out["approval_request"]["message"])
    rc, out = _triage(run_lcb, repo, "--approval", tag)
    assert rc == EXIT_OK, out
    return out


def test_approval_id_binds_base_sorted_targets_and_stop_criteria() -> None:
    base, stop = "a" * 40, ["missing_oracle"]
    assert approval_id(base, ["b", "a"], stop) == approval_id(base, ["a", "b", "./a"], stop)
    assert approval_id(base, ["a"], stop) != approval_id(base, ["a", "b"], stop)
    assert approval_id(base, ["a"], stop) != approval_id("b" * 40, ["a"], stop)
    assert approval_id(base, ["a"], ["x", "y"]) == approval_id(base, ["a"], ["y", "x", "x"])
    assert approval_id(base, ["a"], stop) != approval_id(base, ["a"], [*stop, "mixed_tidy_and_fix"])
    assert approval_id(base, ["a"], stop) != approval_id(base, ["a"], [])
    # Targets and criteria are kept apart: moving a name from one list to the other changes the id.
    assert approval_id(base, ["a", "x"], []) != approval_id(base, ["a"], ["x"])
    assert len(approval_id(base, ["a"], stop)) >= 16


def test_stop_result_and_scope_carry_the_request(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _keypair(tmp_path, "human"))
    rc, out = _triage(run_lcb, repo)
    assert rc == EXIT_STOP_FOR_HUMAN, out
    req = out["approval_request"]
    assert req["message"] == f"lcb-approve {req['id']}"
    scope = json.loads((repo / SCOPE).read_text(encoding="utf-8"))
    assert req["id"] == approval_id(scope["base_ref"], scope["targets"], scope["stop_criteria_triggered"])


@pytest.mark.parametrize("attack", ["allowed_signers", "ssh_program"])
def test_repo_config_cannot_make_an_agent_signature_valid(tmp_path: Path, run_lcb: Runner, attack: str) -> None:
    """Each rogue setting alone makes plain `git verify-tag` pass; lcb must override it."""
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    rc, out = _triage(run_lcb, repo)
    assert rc == EXIT_STOP_FOR_HUMAN, out
    request_id = out["approval_request"]["id"]
    _sign(repo, agent, "lcb-approve/rogue", out["approval_request"]["message"])
    if attack == "allowed_signers":
        rogue = tmp_path / "rogue_signers"
        rogue.write_text(f"human@example.com {_pub(agent)}\n", encoding="utf-8")
        git_run(repo, "config", "gpg.ssh.allowedSignersFile", str(rogue))
    else:
        fake = tmp_path / "fake-ssh-keygen"
        fake.write_text(_FAKE_KEYGEN_HEAD + 'echo \'Good "git" signature for human@example.com with ED25519 key SHA256:x\'\n',
                        encoding="utf-8")
        fake.chmod(0o755)
        git_run(repo, "config", "gpg.ssh.program", str(fake))
    signers = tmp_path / "policy_signers"
    signers.write_text(f"human@example.com {_pub(human)}\n", encoding="utf-8")
    plain = git_run(repo, "-c", f"gpg.ssh.allowedSignersFile={signers}", "verify-tag", "lcb-approve/rogue", check=False)
    if attack == "allowed_signers":  # repo config wins over nothing; lcb's -c must win over repo config
        plain = git_run(repo, "verify-tag", "lcb-approve/rogue", check=False)
    assert plain.returncode == 0, f"the attack must fool plain git: {plain.stderr}"
    before = (repo / SCOPE).read_bytes()
    rc, out = _triage(run_lcb, repo, "--approval", "lcb-approve/rogue")
    # P1.U3: the rogue key is outside the git config allowlist, so triage refuses before verify-tag runs.
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "unsafe_git_config"), out
    assert (repo / SCOPE).read_bytes() == before
    # approval.py's own -c overrides must still beat the repo config on their own.
    with pytest.raises(LcbError) as exc:
        verify_approval(repo, read_policy_at(repo, "HEAD"), "lcb-approve/rogue", request_id)
    assert exc.value.code == "approval_invalid", exc.value.message


def test_lightweight_and_missing_tags_are_invalid(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _keypair(tmp_path, "human"))
    _triage(run_lcb, repo)
    git_run(repo, "tag", "lcb-approve/light")
    for tag in ("lcb-approve/light", "lcb-approve/none", "--help", "refs/tags/lcb-approve/light"):
        rc, out = _triage(run_lcb, repo, f"--approval={tag}")
        assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "approval_invalid"), (tag, out)


def test_approved_target_is_writable_but_nothing_else_protected(tmp_path: Path, run_lcb: Runner) -> None:
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    out = _approved(run_lcb, repo, human)
    assert out["scope"]["approval"]["targets"] == [TARGET]
    assert _write(run_lcb, repo, TARGET) == "allow"
    assert _hook(run_lcb, repo, "Bash", {"command": f"echo x > {TARGET}"}) == "allow"
    assert _write(run_lcb, repo, "migrations/002.sql") == "deny"
    assert _hook(run_lcb, repo, "Bash", {"command": "rm -rf migrations"}) == "deny"
    assert _write(run_lcb, repo, ".lcb-policy.json") == "deny"


def test_tampered_scope_voids_the_approval(tmp_path: Path, run_lcb: Runner) -> None:
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    _approved(run_lcb, repo, human)
    scope = json.loads((repo / SCOPE).read_text(encoding="utf-8"))
    scope["approval"]["targets"].append("migrations/002.sql")
    scope["targets"].append("migrations/002.sql")
    scope["allowed_paths"].append("migrations/002.sql")
    (repo / SCOPE).write_text(json.dumps(scope), encoding="utf-8")
    assert _write(run_lcb, repo, "migrations/002.sql") == "deny"
    assert _write(run_lcb, repo, TARGET) == "deny"


def test_tag_for_the_triage_cannot_release_a_tampered_scope(tmp_path: Path, run_lcb: Runner) -> None:
    """A tampered stop keeps the recorded base_ref, targets and stop criteria; the tag a human signed for the
    triage that lifted the original stop must not also release the tampered state without a fresh look."""
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    _approved(run_lcb, repo, human, tag="lcb-approve/triage")
    shutil.rmtree(repo / ".lcb")
    rc, shown = _lcb(run_lcb, repo, "scope", "show")
    assert rc == EXIT_OK and shown.get("tampered"), shown
    rc, out = _lcb(run_lcb, repo, "scope", "release", "--approval", "lcb-approve/triage")
    assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "approval_invalid"), out
    _sign(repo, human, "lcb-approve/tampered", shown["approval_request"]["message"])
    rc, out = _lcb(run_lcb, repo, "scope", "release", "--approval", "lcb-approve/tampered")
    assert rc == EXIT_OK and out["released"], out


def test_moved_tag_revokes_the_approval(tmp_path: Path, run_lcb: Runner) -> None:
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    _approved(run_lcb, repo, human)
    assert _write(run_lcb, repo, TARGET) == "allow"
    git_run(repo, "tag", "-f", "-a", "-m", "something else", "lcb-approve/ok")
    assert _write(run_lcb, repo, TARGET) == "deny"


def test_policy_file_target_is_never_unlocked(tmp_path: Path, run_lcb: Runner) -> None:
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    rc, out = _triage(run_lcb, repo, "--dry-run", targets=(".lcb-policy.json",))
    req_id = approval_id(out["base_ref"], out["targets"], out["stop_criteria_triggered"])
    _sign(repo, human, "lcb-approve/policy", f"lcb-approve {req_id}")
    rc, out = _triage(run_lcb, repo, "--approval", "lcb-approve/policy", targets=(".lcb-policy.json",))
    assert rc == EXIT_OK, out
    assert out["scope"]["approval"]["targets"] == [".lcb-policy.json"]
    assert _write(run_lcb, repo, ".lcb-policy.json") == "deny"


@pytest.mark.parametrize("case", ["agent", "other_request"])
def test_release_rejects_invalid_approval(tmp_path: Path, run_lcb: Runner, case: str) -> None:
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    rc, out = _triage(run_lcb, repo)
    assert rc == EXIT_STOP_FOR_HUMAN, out
    if case == "agent":
        _sign(repo, agent, "lcb-approve/r", out["approval_request"]["message"])
    else:
        other = approval_id(out["base_ref"], ["migrations/002.sql"], out["stop_criteria_triggered"])
        _sign(repo, human, "lcb-approve/r", f"lcb-approve {other}")
    before = (repo / SCOPE).read_bytes()
    rc, out = _lcb(run_lcb, repo, "scope", "release", "--approval", "lcb-approve/r")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "approval_invalid"), out
    assert (repo / SCOPE).read_bytes() == before


def test_release_with_approval_still_requires_clean_tree(tmp_path: Path, run_lcb: Runner) -> None:
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    rc, out = _triage(run_lcb, repo)
    _sign(repo, human, "lcb-approve/r", out["approval_request"]["message"])
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    rc, out = _lcb(run_lcb, repo, "scope", "release", "--approval", "lcb-approve/r")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "release_requires_clean_tree"), out
    assert (repo / SCOPE).exists()


def test_legacy_repo_keeps_allow_public_api(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, None)
    rc, out = _triage(run_lcb, repo)
    assert rc == EXIT_STOP_FOR_HUMAN, out
    rc, out = _triage(run_lcb, repo, "--allow-public-api")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "scope_locked"), out  # D1 (P11.U1)
    (repo / SCOPE).unlink()  # a human ends the stop; there is no approver without a policy
    rc, out = _triage(run_lcb, repo, "--allow-public-api")
    assert rc == EXIT_OK, out


def test_policy_ignores_allow_public_api_with_warning(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _keypair(tmp_path, "human"))
    rc, out = _triage(run_lcb, repo, "--allow-public-api", "--dry-run")
    assert rc == EXIT_STOP_FOR_HUMAN, out
    assert any("--allow-public-api is ignored" in w for w in out["warnings"]), out


def test_tag_for_another_request_cannot_lift_a_stop(tmp_path: Path, run_lcb: Runner) -> None:
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    rc, out = _triage(run_lcb, repo, targets=("migrations/002.sql",))
    assert rc == EXIT_STOP_FOR_HUMAN, out
    _sign(repo, human, "lcb-approve/old", f"lcb-approve {approval_id(out['base_ref'], [TARGET], out['stop_criteria_triggered'])}")
    before = (repo / SCOPE).read_bytes()
    rc, out = _triage(run_lcb, repo, "--approval", "lcb-approve/old", "--allowed-paths", "migrations/002.sql")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "approval_invalid"), out
    assert (repo / SCOPE).read_bytes() == before


def test_tag_for_an_older_base_cannot_be_replayed(tmp_path: Path, run_lcb: Runner) -> None:
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    old = _approved(run_lcb, repo, human)["base_ref"]
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert rc == EXIT_OK, out
    (repo / "README.md").write_text("# r2\n", encoding="utf-8")
    git_run(repo, "commit", "-qam", "move HEAD")
    rc, out = _triage(run_lcb, repo, "--base-ref", old, "--approval", "lcb-approve/ok")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "approval_invalid"), out
    assert not (repo / SCOPE).exists()


def test_approved_lift_cannot_loosen_the_stopped_scope(tmp_path: Path, run_lcb: Runner) -> None:
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    rc, out = _triage(run_lcb, repo, "--locked-tests", "tests/test_app.py", "--max-nontest-files", "2")
    assert rc == EXIT_STOP_FOR_HUMAN, out
    _sign(repo, human, "lcb-approve/ok", out["approval_request"]["message"])
    before = (repo / SCOPE).read_bytes()
    for extra in (("--locked-tests",), ("--max-nontest-files", "9")):
        rc, out = _triage(run_lcb, repo, "--approval", "lcb-approve/ok", *extra)
        assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "scope_widening_blocked"), (extra, out)
        assert (repo / SCOPE).read_bytes() == before
    rc, out = _triage(run_lcb, repo, "--approval", "lcb-approve/ok")
    assert rc == EXIT_OK, out
    assert out["scope"]["locked_test_paths"] == ["tests/test_app.py"]
    assert out["scope"]["max_nontest_files"] == 2


def test_fake_ssh_keygen_on_path_is_not_used(tmp_path: Path, run_lcb: Runner) -> None:
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    rc, out = _triage(run_lcb, repo)
    _sign(repo, agent, "lcb-approve/fake", out["approval_request"]["message"])
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    fake = bindir / "ssh-keygen"
    fake.write_text(_FAKE_KEYGEN_HEAD + 'echo \'Good "git" signature for human@example.com with ED25519 key SHA256:x\'\n',
                    encoding="utf-8")
    fake.chmod(0o755)
    path = f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}"
    res = run_lcb("--repo", str(repo), "triage", "--targets", TARGET, "--verification-cmd", "pytest",
                  "--approval", "lcb-approve/fake", env={"PATH": path})
    out = json.loads(res.stdout)
    assert (res.returncode, out["code"]) == (EXIT_POLICY_FAIL, "approval_invalid"), out


# --- Forgery matrix: every approval an agent can create on its own must be rejected or revoked. ---

FORGERIES = ["lightweight", "unsigned_annotated", "agent_signed", "human_signed_other_id", "copied_human_signature"]
OTHER_ID = "f" * 64


def _plant(repo: Path, human: Path, agent: Path, kind: str, tag: str, message: str, *, force: bool = False) -> None:
    """Create (or with `force`, move) `tag` the way an agent without the human's key could."""
    f = ["-f"] if force else []
    if kind == "lightweight":
        git_run(repo, "tag", *f, tag)
    elif kind == "unsigned_annotated":
        git_run(repo, "tag", *f, "-a", "-m", message, tag)
    elif kind == "agent_signed":
        git_run(repo, "-c", "gpg.format=ssh", "-c", f"user.signingkey={agent}.pub", "tag", *f, "-s", "-m", message, tag)
    elif kind == "human_signed_other_id":
        # A genuine human signature, but over another request's id (e.g. an old approval the agent saw).
        git_run(repo, "-c", "gpg.format=ssh", "-c", f"user.signingkey={human}.pub", "tag", *f, "-s", "-m",
                f"lcb-approve {OTHER_ID}", tag)
    elif kind == "copied_human_signature":
        # Paste a real human signature block (over another id) under the right message via `git mktag`.
        donor = f"{tag}-donor"
        git_run(repo, "-c", "gpg.format=ssh", "-c", f"user.signingkey={human}.pub", "tag", "-s", "-m",
                f"lcb-approve {OTHER_ID}", donor)
        raw = git_run(repo, "cat-file", "tag", donor).stdout
        sig = raw[raw.index("-----BEGIN SSH SIGNATURE-----"):]
        head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
        obj = f"object {head}\ntype commit\ntag {tag}\ntagger Agent <a@example.com> 0 +0000\n\n{message}\n{sig}"
        made = subprocess.run(["git", "-C", str(repo), "mktag"], input=obj, capture_output=True, text=True, check=True)
        git_run(repo, "update-ref", f"refs/tags/{tag}", made.stdout.strip())
        git_run(repo, "tag", "-d", donor)
    else:
        raise AssertionError(kind)


@pytest.mark.parametrize("command", ["triage", "release"])
@pytest.mark.parametrize("kind", FORGERIES)
def test_agent_made_approval_is_rejected(tmp_path: Path, run_lcb: Runner, kind: str, command: str) -> None:
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    rc, out = _triage(run_lcb, repo)
    assert rc == EXIT_STOP_FOR_HUMAN, out
    _plant(repo, human, agent, kind, "lcb-approve/forged", out["approval_request"]["message"])
    before = (repo / SCOPE).read_bytes()
    if command == "triage":
        rc, out = _triage(run_lcb, repo, "--approval", "lcb-approve/forged")
    else:
        rc, out = _lcb(run_lcb, repo, "scope", "release", "--approval", "lcb-approve/forged")
    print(f"\n[{command}] {kind}: exit={rc} code={out.get('code')} reason={out.get('details', {}).get('reason')!r}")
    assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "approval_invalid"), out
    assert (repo / SCOPE).read_bytes() == before
    assert _write(run_lcb, repo, TARGET) == "deny"


@pytest.mark.parametrize("after", ["deleted", *[f"moved_to_{k}" for k in FORGERIES]])
def test_valid_approval_is_revoked_when_tag_deleted_or_moved(tmp_path: Path, run_lcb: Runner, after: str) -> None:
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    out = _approved(run_lcb, repo, human)
    message = f"lcb-approve {out['scope']['approval']['id']}"
    assert _write(run_lcb, repo, TARGET) == "allow"
    assert _hook(run_lcb, repo, "Bash", {"command": f"echo x > {TARGET}"}) == "allow"
    if after == "deleted":
        git_run(repo, "tag", "-d", "lcb-approve/ok")
    else:
        _plant(repo, human, agent, after.removeprefix("moved_to_"), "lcb-approve/ok", message, force=True)
    write, shell = _write(run_lcb, repo, TARGET), _hook(run_lcb, repo, "Bash", {"command": f"echo x > {TARGET}"})
    print(f"\n[hook after tag {after}] Write={write} Bash-redirect={shell}")
    assert (write, shell) == ("deny", "deny")


# --- Global, user and environment git config must not influence signature verification. ---

CONFIG_SOURCES = ["global_gitconfig", "xdg_user_config", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM",
                  "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"]


def _plant_config(home: Path, tmp_path: Path, source: str, signers: Path) -> dict[str, str]:
    """Point gpg.ssh.allowedSignersFile at `signers` through `source`; return the attacker's extra env."""
    key, value = "gpg.ssh.allowedSignersFile", str(signers)
    body = f'[gpg "ssh"]\n\tallowedSignersFile = {value}\n'
    if source == "global_gitconfig":
        (home / ".gitconfig").write_text(body, encoding="utf-8")
        return {}
    if source == "xdg_user_config":
        (home / ".config" / "git").mkdir(parents=True, exist_ok=True)
        (home / ".config" / "git" / "config").write_text(body, encoding="utf-8")
        return {}
    if source in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
        cfg = tmp_path / f"{source}.cfg"
        cfg.write_text(body, encoding="utf-8")
        return {source: str(cfg), "GIT_CONFIG_NOSYSTEM": "0"}
    if source == "GIT_CONFIG_COUNT":
        return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": key, "GIT_CONFIG_VALUE_0": value}
    return {"GIT_CONFIG_PARAMETERS": f"'{key}'='{value}'"}


def _plain_git_env(home: Path, extra: dict[str, str]) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), **extra)
    return env


@pytest.mark.parametrize("source", CONFIG_SOURCES)
def test_global_user_and_env_config_cannot_trust_a_non_approver(
    tmp_path: Path, clean_home: Path, run_lcb: Runner, source: str
) -> None:
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    rc, out = _triage(run_lcb, repo)
    assert rc == EXIT_STOP_FOR_HUMAN, out
    _sign(repo, agent, "lcb-approve/global", out["approval_request"]["message"])
    rogue = tmp_path / "rogue_signers"
    rogue.write_text(f"human@example.com {_pub(agent)}\n", encoding="utf-8")
    extra = _plant_config(clean_home, tmp_path, source, rogue)

    plain = subprocess.run(["git", "-C", str(repo), "verify-tag", "lcb-approve/global"],
                           env=_plain_git_env(clean_home, extra), capture_output=True, text=True, check=False)
    assert plain.returncode == 0 and "Good \"git\" signature for human@example.com" in plain.stderr, (
        f"the planted {source} config must fool plain git: {plain.stderr}"
    )

    before = (repo / SCOPE).read_bytes()
    for args in (("triage", "--targets", TARGET, "--verification-cmd", "pytest"), ("scope", "release")):
        res = run_lcb("--repo", str(repo), *args, "--approval", "lcb-approve/global", env=extra)
        out = json.loads(res.stdout)
        print(f"\n[{source}] {args[0]}: plain git rc={plain.returncode}; lcb exit={res.returncode} "
              f"code={out.get('code')} reason={out.get('details', {}).get('reason')!r}")
        assert (res.returncode, out.get("code")) == (EXIT_POLICY_FAIL, "approval_invalid"), out
        assert (repo / SCOPE).read_bytes() == before


def test_scope_show_gives_the_recorded_stops_request(tmp_path: Path, run_lcb: Runner) -> None:
    """The hints send the human to `scope show`: a bare `triage --dry-run` drops --verification-cmd, adds
    missing_oracle, and so shows another id than the stop that was recorded."""
    human = _keypair(tmp_path, "human")
    repo = _repo(tmp_path, human)
    rc, stopped = _triage(run_lcb, repo)
    assert rc == EXIT_STOP_FOR_HUMAN, stopped
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert out["code"] == "approval_required" and "scope show`" in out["error"], out
    payload = json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": "echo x > src/app.py"}})
    res = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    reason = json.loads(res.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    assert "scope show`" in reason and "triage --dry-run" not in reason, reason
    _rc, bare = _lcb(run_lcb, repo, "triage", "--targets", TARGET, "--dry-run")
    assert bare["approval_request"]["id"] != stopped["approval_request"]["id"]
    rc, shown = _lcb(run_lcb, repo, "scope", "show")
    assert rc == EXIT_OK and shown["approval_request"] == stopped["approval_request"], shown
    _sign(repo, human, "lcb-approve/shown", shown["approval_request"]["message"])
    rc, out = _lcb(run_lcb, repo, "scope", "release", "--approval", "lcb-approve/shown")
    assert rc == EXIT_OK and out["approval"]["tag"] == "lcb-approve/shown", out

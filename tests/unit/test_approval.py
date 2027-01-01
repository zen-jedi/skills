"""Signed `lcb-approve <id>` tags: only an approver's own signature over the exact request counts.

The requests come from `guard --mode ci`, which waives a protected change for such a tag."""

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
from lib.approval import verify_approval
from lib.git_ops import EXIT_OK, EXIT_POLICY_FAIL, LcbError
from lib.policy import read_policy_at

Runner = Callable[..., subprocess.CompletedProcess[str]]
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


def _repo(tmp_path: Path, approver: Path) -> Path:
    """A policy that protects migrations/, and a committed change there."""
    policy = {
        "schema_version": "1.0",
        "verify_commands": [["pytest"]],
        "ci_commands": [["pytest"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": [],
        "approvers": [f"human@example.com {_pub(approver)}"],
    }
    repo = init_git_repo(tmp_path / "repo", files={
        "README.md": "# r\n", TARGET: "create table t (id int);\n", ".lcb-policy.json": json.dumps(policy) + "\n",
    })
    git_run(repo, "config", "tag.gpgsign", "false")
    (repo / TARGET).write_text("create table t (id int, name text);\n", encoding="utf-8")
    git_run(repo, "commit", "-qam", "change a protected file")
    return repo


def _sign(repo: Path, key: Path, tag: str, message: str) -> None:
    git_run(repo, "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}.pub", "tag", "-s", "-m", message, tag)


def _ci(run_lcb: Runner, repo: Path, env: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), "guard", "--mode", "ci", "--base-ref", "HEAD~1", env=env)
    return res.returncode, json.loads(res.stdout)


def _request(run_lcb: Runner, repo: Path) -> str:
    rc, out = _ci(run_lcb, repo)
    assert rc == EXIT_POLICY_FAIL, out
    return out["approval_request"]["message"]


def _assert_refused(rc: int, out: dict[str, Any]) -> None:
    assert rc == EXIT_POLICY_FAIL and "approval" not in out, out
    assert "protected_path_modified" in {v["code"] for v in out["violations"]}, out


def _assert_invalid(repo: Path, tag: str, message: str) -> None:
    with pytest.raises(LcbError) as exc:
        verify_approval(repo, read_policy_at(repo, "HEAD"), tag, message.removeprefix("lcb-approve "))
    assert exc.value.code == "approval_invalid", exc.value.message


@pytest.mark.parametrize("attack", ["allowed_signers", "ssh_program"])
def test_repo_config_cannot_make_an_agent_signature_valid(tmp_path: Path, run_lcb: Runner, attack: str) -> None:
    """Each rogue setting alone makes plain `git verify-tag` pass; lcb must override it."""
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    message = _request(run_lcb, repo)
    _sign(repo, agent, "lcb-approve/rogue", message)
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
    _assert_refused(*_ci(run_lcb, repo))
    _assert_invalid(repo, "lcb-approve/rogue", message)


def test_lightweight_and_missing_tags_are_invalid(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, _keypair(tmp_path, "human"))
    message = _request(run_lcb, repo)
    git_run(repo, "tag", "lcb-approve/light")
    for tag in ("lcb-approve/light", "lcb-approve/none", "--help", "refs/tags/lcb-approve/light"):
        _assert_invalid(repo, tag, message)


def test_fake_ssh_keygen_on_path_is_not_used(tmp_path: Path, run_lcb: Runner) -> None:
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    _sign(repo, agent, "lcb-approve/fake", _request(run_lcb, repo))
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    fake = bindir / "ssh-keygen"
    fake.write_text(_FAKE_KEYGEN_HEAD + 'echo \'Good "git" signature for human@example.com with ED25519 key SHA256:x\'\n',
                    encoding="utf-8")
    fake.chmod(0o755)
    path = f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}"
    _assert_refused(*_ci(run_lcb, repo, env={"PATH": path}))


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


@pytest.mark.parametrize("kind", FORGERIES)
def test_agent_made_approval_is_rejected(tmp_path: Path, run_lcb: Runner, kind: str) -> None:
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    message = _request(run_lcb, repo)
    _plant(repo, human, agent, kind, "lcb-approve/forged", message)
    _assert_refused(*_ci(run_lcb, repo))
    _assert_invalid(repo, "lcb-approve/forged", message)


@pytest.mark.parametrize("after", ["deleted", *[f"moved_to_{k}" for k in FORGERIES]])
def test_valid_approval_is_revoked_when_tag_deleted_or_moved(tmp_path: Path, run_lcb: Runner, after: str) -> None:
    human, agent = _keypair(tmp_path, "human"), _keypair(tmp_path, "agent")
    repo = _repo(tmp_path, human)
    message = _request(run_lcb, repo)
    _sign(repo, human, "lcb-approve/ok", message)
    rc, out = _ci(run_lcb, repo)
    assert rc == EXIT_OK and out["approval"]["tag"] == "lcb-approve/ok", out
    if after == "deleted":
        git_run(repo, "tag", "-d", "lcb-approve/ok")
    else:
        _plant(repo, human, agent, after.removeprefix("moved_to_"), "lcb-approve/ok", message, force=True)
    _assert_refused(*_ci(run_lcb, repo))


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
    _sign(repo, agent, "lcb-approve/global", _request(run_lcb, repo))
    rogue = tmp_path / "rogue_signers"
    rogue.write_text(f"human@example.com {_pub(agent)}\n", encoding="utf-8")
    extra = _plant_config(clean_home, tmp_path, source, rogue)

    plain = subprocess.run(["git", "-C", str(repo), "verify-tag", "lcb-approve/global"],
                           env=_plain_git_env(clean_home, extra), capture_output=True, text=True, check=False)
    assert plain.returncode == 0 and "Good \"git\" signature for human@example.com" in plain.stderr, (
        f"the planted {source} config must fool plain git: {plain.stderr}"
    )
    _assert_refused(*_ci(run_lcb, repo, env=extra))

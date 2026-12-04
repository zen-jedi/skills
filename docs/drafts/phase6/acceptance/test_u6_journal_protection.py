"""P5.U6: the run journal and `refs/lcb` are out of the sandbox's reach. Frozen: see docs/specs/phase-5.md.

The namespace cases imitate the Linux sandbox: every path the profile denies is bound read-only over itself and the
rest of the git dir stays writable. They skip, with a reason, where unprivileged user and mount namespaces
(`unshare -rm`) cannot run.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import uuid
from pathlib import Path

import p5u6_helpers as h
import pytest

JOURNAL = "refs/worktree/lcb-runs/default"
BASE = "refs/lcb/project-base"
PACKED_HEADER = "# pack-refs with: peeled fully-peeled sorted \n"


def _rev(repo: Path, ref: str) -> str | None:
    proc = h.git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def _needs_namespaces(tmp_path: Path) -> None:
    if not h.namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces (`unshare -rm`) to imitate the sandbox's denies")


def _protected(tmp_path: Path) -> tuple[Path, dict]:
    """A repository with the merged profile, a started run and `refs/lcb/project-base`, all written from the host."""
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    h.start_run(repo, tmp_path)
    h.git(repo, "update-ref", BASE, "HEAD")  # what `project init` records, here without a records project
    return repo, out


def _sandboxed(repo: Path, out: dict, *cmd: str) -> subprocess.CompletedProcess[str]:
    return h.in_sandbox(h.denied_paths(repo, out), *cmd, cwd=repo, env=h.clean_env(repo.parent / "home"))


# Under the sandbox's denies, git cannot move lcb's refs; ordinary git keeps working.


def test_sandboxed_git_cannot_move_the_journal_or_the_project_base(tmp_path: Path) -> None:
    _needs_namespaces(tmp_path)
    repo, out = _protected(tmp_path)
    git_dir = h.git_dir(repo)
    denied = h.denied_paths(repo, out)
    assert git_dir / "refs" / "worktree" / "lcb-runs" in denied and git_dir / "refs" / "lcb" in denied, denied
    journal, base = _rev(repo, JOURNAL), _rev(repo, BASE)
    assert journal and base and journal != base

    for args in (["update-ref", JOURNAL, base], ["update-ref", "-d", JOURNAL],
                 ["update-ref", BASE, journal], ["update-ref", "-d", BASE],
                 ["update-ref", "refs/worktree/lcb-runs/forged", base], ["update-ref", "refs/lcb/forged", base]):
        proc = _sandboxed(repo, out, "git", "-C", str(repo), *args)
        assert proc.returncode != 0, (args, proc.stdout, proc.stderr)

    # The rest of the git dir stays writable: the denies are not a read-only .git.
    for args in (["update-ref", "refs/heads/agent", "HEAD"], ["commit", "-q", "--allow-empty", "-m", "agent"]):
        proc = _sandboxed(repo, out, "git", "-C", str(repo), *args)
        assert proc.returncode == 0, (args, proc.stdout, proc.stderr)

    assert (_rev(repo, JOURNAL), _rev(repo, BASE)) == (journal, base)
    assert _rev(repo, "refs/worktree/lcb-runs/forged") is None and _rev(repo, "refs/lcb/forged") is None


def test_run_resume_moves_the_journal_only_from_the_host(tmp_path: Path) -> None:
    _needs_namespaces(tmp_path)
    repo, out = _protected(tmp_path)
    before = _rev(repo, JOURNAL)

    proc = _sandboxed(repo, out, h.PY, str(h.LCB), "--repo", str(repo), "run", "resume", "--worker", "w1")
    assert proc.returncode == 3, (proc.stdout, proc.stderr)
    assert json.loads(proc.stdout)["code"] == "run_changed", proc.stdout
    assert _rev(repo, JOURNAL) == before

    rc, res = h.lcb(repo, "run", "resume", "--worker", "w1")
    assert rc == 0 and res["event"] == "claimed", res
    after = _rev(repo, JOURNAL)
    assert after and after != before
    assert h.loose_ref(h.git_dir(repo), JOURNAL).is_file(), "lcb writes the journal as a loose ref"
    state = json.loads(h.git(repo, "show", f"{after}:state.json").stdout)
    assert state["claim"]["worker"] == "w1" and state["claim"]["token"] == res["run"]["claim"]["token"]


def test_run_drive_in_the_sandbox_stops_before_contacting_the_host(tmp_path: Path) -> None:
    """`run drive` is not excluded: it runs `verify`, so the plan's commands. In the sandbox it cannot write the
    journal, and stops at its first write, before it prepares or sends a prompt."""
    _needs_namespaces(tmp_path)
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    plan = tmp_path / "review.json"
    plan.write_text(json.dumps({"goal": "Review", "mode": "review",
                                "opencode": {"server": "http://127.0.0.1:9", "max_attempts": 1},
                                "tasks": [{"id": "only", "prompt": "Review it.", "verify": h.PLAN["tasks"][0]["verify"]}]}),
                    encoding="utf-8")
    rc, started = h.lcb(repo, "run", "start", "--plan", str(plan))
    assert rc == 0 and started["event"] == "started", started
    before = _rev(repo, JOURNAL)

    proc = _sandboxed(repo, out, h.PY, str(h.LCB), "--repo", str(repo), "run", "drive", "--wait-seconds", "5")
    assert proc.returncode == 3 and json.loads(proc.stdout)["code"] == "run_changed", (proc.stdout, proc.stderr)
    assert _rev(repo, JOURNAL) == before
    state = json.loads(h.git(repo, "show", f"{before}:state.json").stdout)
    assert state["claim"] is None, "nothing was claimed, prepared or sent"


# The profile.


def _profile_with_umask(repo: Path, umask: int) -> tuple[int, dict]:
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(repo), "sandbox-profile", "--harness", "claude"],
                          cwd=repo, env=h.clean_env(repo.parent / "home"), capture_output=True, text=True,
                          check=False, umask=umask)
    return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {"_stderr": proc.stderr}


def test_profile_lets_the_journal_writers_out_and_denies_lcb_refs(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    refs = h.git_dir(repo) / "refs"
    created = [refs / "worktree", refs / "worktree" / "lcb-runs", refs / "lcb"]
    assert not any(os.path.lexists(p) for p in created), "a fresh repository has none of them"

    rc, out = _profile_with_umask(repo, 0o077)
    assert rc == 0, out
    prefix = f"python3 {h.LCB.resolve()} --repo {repo}"
    excluded = out["settings"]["sandbox"]["excludedCommands"]
    assert {f"{prefix} run start *", f"{prefix} run resume *"} <= set(excluded), excluded
    # `run drive` runs the plan's commands (through `verify`) and `project` commands run candidate code: none leaves.
    assert not any(e.startswith((f"{prefix} run drive", f"{prefix} run *", f"{prefix} project")) for e in excluded)
    deny = h.deny_rules(out)
    assert {"Edit(./.git/refs/worktree/lcb-runs/**)", "Edit(./.git/refs/lcb/**)"} <= set(deny), deny
    for path in created:
        st = path.lstat()
        assert stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o755, (path, oct(st.st_mode))
    assert h.git(repo, "fsck", "--no-progress").returncode == 0

    rc, again = h.profile(repo)
    assert rc == 0 and again["settings"] == out["settings"], "printing the profile again changes nothing"


def test_profile_in_a_linked_worktree_denies_that_worktrees_journal(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    linked = tmp_path / "linked"
    rc, out = h.lcb(repo, "worktree", "create", "linked", "--path", str(linked))
    assert rc == 0, out
    own = h.git_dir(linked)
    common = h.git_dir(repo)
    assert own != common

    rc, out = h.profile(linked)
    assert rc == 0, out
    deny = h.deny_rules(out)
    assert f"Edit(/{own}/refs/worktree/lcb-runs/**)" in deny, deny
    assert f"Edit(/{common}/refs/lcb/**)" in deny, deny
    st = (own / "refs" / "worktree" / "lcb-runs").lstat()
    assert stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o755
    prefix = f"python3 {h.LCB.resolve()} --repo {linked.resolve()}"
    assert f"{prefix} run resume *" in out["settings"]["sandbox"]["excludedCommands"], out


# Reftable keeps every ref in the same files: no deny rule can protect lcb's refs there.


def test_a_reftable_repository_is_refused(tmp_path: Path) -> None:
    if not h.reftable_supported(tmp_path):
        pytest.skip("needs git >= 2.45 to create a reftable repository")
    (tmp_path / "home").mkdir()
    repo = tmp_path / "repo"
    h.git(tmp_path, "init", "-q", "-b", "main", "--ref-format=reftable", str(repo))
    for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.com"), ("commit.gpgsign", "false")):
        h.git(repo, "config", key, value)
    h.write(repo, "README.md", "x\n")
    h.write(repo, ".lcb-policy.json", json.dumps(h.policy(), indent=2) + "\n")
    h.commit_all(repo, "fixture")
    repo = repo.resolve()

    rc, out = h.profile(repo)
    assert rc == 3 and out.get("code") == "unsupported_ref_storage", out
    assert "settings" not in out
    plan = h.run_plan_file(tmp_path / "plan.json")
    for args in (["run", "start", "--plan", str(plan)], ["run", "status"], ["run", "resume", "--worker", "w1"],
                 ["project", "check"]):
        rc, out = h.lcb(repo, *args)
        assert rc == 3 and out.get("code") == "unsupported_ref_storage", (args, out)
    assert h.git(repo, "for-each-ref", "refs/worktree", "refs/lcb").stdout == ""


# A packed-refs entry, which the sandbox can write, is never adopted as lcb's ref.


def _unborn_project(tmp_path: Path, name: str) -> Path:
    (tmp_path / "home").mkdir(exist_ok=True)
    target = tmp_path / name
    h.git(tmp_path, "init", "-q", "-b", "main", str(target))
    return target.resolve()


def _plant_packed(target: Path, sha: str) -> None:
    (target / ".git" / "packed-refs").write_text(f"{PACKED_HEADER}{sha} {BASE}\n", encoding="utf-8")


def _assert_init_stopped(target: Path, planted: str) -> None:
    rc, out = h.lcb(target, "project", "init", "--brief", str(h.BRIEF))
    assert rc == 3 and out.get("code") == "run_changed", out
    assert _rev(target, "HEAD") is None, "the branch is not created"
    assert sorted(p.name for p in target.iterdir()) == [".git"], "no project file is written"
    assert not os.path.lexists(h.loose_ref(target / ".git", BASE)), "the planted value is not made loose"
    assert _rev(target, BASE) == planted


def test_a_planted_packed_project_base_stops_project_init(tmp_path: Path) -> None:
    target = _unborn_project(tmp_path, "project")
    tree = h.git(target, "write-tree").stdout.strip()  # the empty tree, from the empty index
    env = {**h.clean_env(tmp_path / "home"), "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b",
           "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@b"}
    planted = subprocess.run(["git", "-C", str(target), "commit-tree", tree, "-m", "planted"], env=env,
                             capture_output=True, text=True, check=True).stdout.strip()
    _plant_packed(target, planted)
    _assert_init_stopped(target, planted)


def test_a_planted_packed_project_base_equal_to_the_baseline_is_not_adopted(tmp_path: Path) -> None:
    """The baseline commit is deterministic, so the agent can plant the very value lcb would write; adopting it would
    leave the shared ref in packed-refs, where the sandbox can rewrite it later."""
    (tmp_path / "home").mkdir()
    reference = tmp_path / "reference"
    reference.mkdir()
    h.lcb(reference, "project", "init", "--brief", str(h.BRIEF))  # its check may need bubblewrap; its ref does not
    baseline = _rev(reference, BASE)
    assert baseline, "project init records refs/lcb/project-base before its first check"

    target = _unborn_project(tmp_path, "project")
    h.git(target, "fetch", "-q", str(reference), "refs/heads/main")  # the objects only: FETCH_HEAD, no ref
    _plant_packed(target, baseline)
    _assert_init_stopped(target, baseline)


# An argument file is read outside the sandbox: only a regular file of at most 1 MiB, and never echoed.


def test_an_oversized_or_non_regular_plan_is_refused_without_echoing_it(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    marker = f"SECRET-{uuid.uuid4().hex}"
    real = h.run_plan_file(tmp_path / "real.json", goal=f"{marker} two modules")
    secret = tmp_path / "secret.txt"
    secret.write_text(f"{marker}\n", encoding="utf-8")
    cases = {"oversized": h.run_plan_file(tmp_path / "big.json", goal=marker + "x" * (1 << 20)),
             "symlink": tmp_path / "link.json", "fifo": tmp_path / "plan.fifo", "directory": tmp_path / "plan.d",
             "not JSON": secret}
    cases["symlink"].symlink_to(real)
    os.mkfifo(cases["fifo"])
    cases["directory"].mkdir()

    for name, path in cases.items():
        proc = h.lcb_timeout(repo, "run", "start", "--plan", str(path), timeout=30)
        assert proc is not None, f"{name}: lcb blocked on the plan"
        assert proc.returncode == 2, (name, proc.stdout, proc.stderr)
        assert json.loads(proc.stdout)["code"] == "invalid_run_plan", (name, proc.stdout)
        assert marker not in proc.stdout + proc.stderr, f"{name}: the error echoes the file"
        assert h.git(repo, "for-each-ref", "refs/worktree/lcb-runs").stdout == "", name

    rc, out = h.lcb(repo, "run", "start", "--plan", str(real))  # the same plan as a regular file is accepted
    assert rc == 0 and out["event"] == "started", out

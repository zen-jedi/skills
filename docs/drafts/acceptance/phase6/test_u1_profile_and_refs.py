"""P6.U1: the profile denies lcb's refs; `run start` and `run resume` leave the sandbox. See docs/specs/phase-6.md.

The namespace cases imitate the Linux sandbox: every path the profile denies is bound read-only over itself and the
rest of the git dir stays writable. They skip, with a reason, only where `unshare -rm` cannot run.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path

import p6_helpers as h
import pytest

import lcb
from lib import build, coordinator
from lib import project as project_lib

REF_DIRS = ("refs/worktree", "refs/worktree/lcb-runs", "refs/worktree/lcb-project")


def _protected(tmp_path: Path) -> tuple[Path, dict]:
    """A repository with the merged profile, a started run and the project base ref, all written from the host."""
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    h.start_run(repo, tmp_path)
    h.git(repo, "update-ref", h.BASE, "HEAD")  # what `project init` records, here without a project
    return repo, out


def _sandboxed_git(repo: Path, out: dict, *args: str) -> subprocess.CompletedProcess[str]:
    return h.in_sandbox(h.denied_paths(repo, out), "git", "-C", str(repo), *args, cwd=repo,
                        env=h.clean_env(repo.parent / "home"))


def _profile_with_umask(repo: Path, umask: int) -> tuple[int, dict]:
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(repo), "sandbox-profile", "--harness", "claude"],
                          cwd=repo, env=h.clean_env(repo.parent / "home"), capture_output=True, text=True,
                          check=False, umask=umask)
    return proc.returncode, h.parse(proc)


def _modes(git_dir: Path) -> dict[str, int]:
    return {rel: (git_dir / rel).lstat().st_mode for rel in REF_DIRS}


# Under the sandbox's denies, git cannot move lcb's refs; ordinary git keeps working.


def test_sandboxed_git_cannot_move_the_journal_or_the_project_base(tmp_path: Path) -> None:
    h.needs_namespaces(tmp_path)
    repo, out = _protected(tmp_path)
    git_dir = h.git_dir(repo)
    denied = h.denied_paths(repo, out)
    assert {git_dir / "refs/worktree/lcb-runs", git_dir / "refs/worktree/lcb-project"} <= set(denied), denied
    journal, base = h.rev(repo, h.JOURNAL), h.rev(repo, h.BASE)
    assert journal and base and journal != base

    for args in (["update-ref", h.JOURNAL, base], ["update-ref", "-d", h.JOURNAL],
                 ["update-ref", h.BASE, journal], ["update-ref", "-d", h.BASE],
                 ["update-ref", "refs/worktree/lcb-runs/forged", base],
                 ["update-ref", "refs/worktree/lcb-project/forged", base]):
        proc = _sandboxed_git(repo, out, *args)
        assert proc.returncode != 0, (args, proc.stdout, proc.stderr)
        assert "Read-only file system" in proc.stderr, (args, proc.stderr)

    # The rest of the git dir stays writable: the denies are not a read-only .git.
    for args in (["update-ref", "refs/heads/agent", "HEAD"], ["update-ref", "refs/worktree/agent", "HEAD"],
                 ["commit", "-q", "--allow-empty", "-m", "agent"]):
        proc = _sandboxed_git(repo, out, *args)
        assert proc.returncode == 0, (args, proc.stdout, proc.stderr)

    assert (h.rev(repo, h.JOURNAL), h.rev(repo, h.BASE)) == (journal, base)
    assert h.rev(repo, "refs/worktree/lcb-runs/forged") is None
    assert h.rev(repo, "refs/worktree/lcb-project/forged") is None
    assert h.rev(repo, "refs/heads/agent") and h.rev(repo, "refs/worktree/agent")


def test_run_resume_moves_the_journal_only_from_the_host(tmp_path: Path) -> None:
    h.needs_namespaces(tmp_path)
    repo, out = _protected(tmp_path)
    before = h.rev(repo, h.JOURNAL)

    rc, res = h.lcb_in_sandbox(repo, out, "run", "resume", "--worker", "w1")
    assert rc == 3 and res.get("ok") is False, res  # U3 pins the code
    assert h.rev(repo, h.JOURNAL) == before

    rc, res = h.lcb(repo, "run", "resume", "--worker", "w1")
    assert rc == 0 and res["event"] == "claimed", res
    after = h.rev(repo, h.JOURNAL)
    assert after and after != before
    loose = h.loose_ref(h.git_dir(repo), h.JOURNAL)
    assert stat.S_ISREG(loose.lstat().st_mode), "lcb writes the journal as a loose ref"
    assert loose.read_text(encoding="utf-8").strip() == after
    state = json.loads(h.git(repo, "show", f"{after}:state.json").stdout)
    assert state["claim"]["worker"] == "w1" and state["claim"]["token"] == res["run"]["claim"]["token"]


def test_run_drive_in_the_sandbox_stops_before_it_claims_or_contacts_the_server(tmp_path: Path) -> None:
    """`run drive` is not excluded: it runs `verify`, so the plan's commands. A fresh unclaimed run stops at its
    first journal write (F13)."""
    h.needs_namespaces(tmp_path)
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    with h.FakeOpenCode().running() as host:
        plan = h.review_plan(tmp_path / "review.json", host.url)
        rc, started = h.lcb(repo, "run", "start", "--plan", str(plan))
        assert rc == 0 and started["event"] == "started", started
        before = h.rev(repo, h.JOURNAL)

        env = {**h.clean_env(repo.parent / "home"), "OPENCODE_SERVER_PASSWORD": "never-sent"}
        rc, res = h.lcb_in_sandbox(repo, out, "run", "drive", "--wait-seconds", "120", env=env)  # stops at once
        assert rc == 3 and res.get("ok") is False, res  # U3 pins the code
        assert host.requests == [], "nothing was sent to the host"
    assert h.rev(repo, h.JOURNAL) == before
    state = json.loads(h.git(repo, "show", f"{before}:state.json").stdout)
    assert state["claim"] is None, "nothing was claimed or prepared"


# The profile, without a namespace.


def test_profile_lets_the_journal_writers_out_and_denies_lcb_refs(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    git_dir = h.git_dir(repo)
    assert not any(os.path.lexists(git_dir / rel) for rel in REF_DIRS), "a fresh repository has none of them"

    rc, out = _profile_with_umask(repo, 0o077)
    assert rc == 0, out
    p = h.prefix(repo)
    assert out["settings"]["sandbox"]["excludedCommands"] == [
        f"{p} triage *", f"{p} scope *", f"{p} run start *", f"{p} run resume *"]
    deny = h.deny_rules(out)
    assert {"Edit(./.git/refs/worktree/lcb-runs/**)", "Edit(./.git/refs/worktree/lcb-project/**)"} <= set(deny), deny
    assert not any(rule.startswith("Edit(./.git/refs/worktree/**") or rule == "Edit(./.git/refs/**)"
                   for rule in deny), "the user's own per-worktree refs stay writable (Decision 1)"
    for rel in REF_DIRS:
        st = (git_dir / rel).lstat()
        assert stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o755, (rel, oct(st.st_mode))
    assert h.git(repo, "fsck", "--no-progress", "--strict").returncode == 0
    assert h.git(repo, "gc", "-q").returncode == 0  # F5: no placeholder in the ref store
    modes = _modes(git_dir)

    rc, again = _profile_with_umask(repo, 0o077)
    assert rc == 0 and again["settings"] == out["settings"], "printing the profile again changes nothing"
    assert _modes(git_dir) == modes


@pytest.mark.parametrize(("rel", "kind"), [*((rel, kind) for rel in REF_DIRS for kind in ("symlink", "file")),
                                         ("refs", "symlink")])  # a file at `refs` is no repository for git at all
def test_a_symlink_or_file_at_a_ref_directory_is_refused(tmp_path: Path, rel: str, kind: str) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    git_dir = h.git_dir(repo)
    path = git_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    elsewhere = tmp_path / "elsewhere"
    if rel == "refs":
        path.rename(elsewhere)  # git still finds its refs through the link
    else:
        elsewhere.mkdir()
    before = sorted(p.relative_to(elsewhere).as_posix() for p in elsewhere.rglob("*"))
    if kind == "symlink":
        path.symlink_to(elsewhere, target_is_directory=True)
    else:
        path.write_text("", encoding="utf-8")

    rc, out = h.profile(repo)
    assert rc == 3 and out.get("code") == "invalid_path", out
    assert "settings" not in out
    assert path.is_symlink() if kind == "symlink" else (path.is_file() and not path.is_symlink()), "left as it is"
    assert sorted(p.relative_to(elsewhere).as_posix() for p in elsewhere.rglob("*")) == before, "never followed"


def test_profile_in_a_linked_worktree_denies_that_worktrees_ref_directories(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    linked = tmp_path / "linked"
    rc, out = h.lcb(repo, "worktree", "create", "linked", "--path", str(linked))
    assert rc == 0, out
    own = h.git_dir(linked)
    common = h.git_dir(repo)
    assert own.parent == common / "worktrees", own

    rc, out = h.profile(linked)
    assert rc == 0, out
    deny = h.deny_rules(out)
    assert f"Edit(/{own}/refs/worktree/lcb-runs/**)" in deny, deny
    assert f"Edit(/{own}/refs/worktree/lcb-project/**)" in deny, deny
    for rel in REF_DIRS:
        st = (own / rel).lstat()
        assert stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o755, (rel, oct(st.st_mode))
    p = h.prefix(linked)
    assert out["settings"]["sandbox"]["excludedCommands"] == [
        f"{p} triage *", f"{p} scope *", f"{p} run start *", f"{p} run resume *"]

    h.start_run(linked, tmp_path)
    assert h.loose_ref(own, h.JOURNAL).is_file(), "the linked worktree's journal is in its own git dir"


# `project init` writes `refs/worktree/lcb-project/base`; `project build` reads it there.


def test_project_init_writes_the_new_base_ref_and_nothing_under_refs_lcb(tmp_path: Path) -> None:
    target, sha = h.make_project(tmp_path)
    assert h.rev(target, h.BASE) == sha
    assert h.loose_ref(target / ".git", h.BASE).read_text(encoding="utf-8").strip() == sha
    assert h.git(target, "for-each-ref", "refs/lcb").stdout == ""
    assert not os.path.lexists(target / ".git" / "refs" / "lcb")


STORE = "import json\n\ndef load(path):\n    return json.loads(path.read_text()) if path.exists() else []\n\n" \
        "def save(path, rows):\n    path.write_text(json.dumps(rows))\n"
MERGE = """def merge(rows, text):
    import json
    known = {row['id']: row for row in rows}
    for line in text.splitlines():
        row = json.loads(line)
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k] for k in ('id','value')):
            raise ValueError('invalid record')
        known.setdefault(row['id'], {k: row[k] for k in ('id', 'value')})
    return list(known.values())
"""


def test_project_build_reads_the_base_ref_where_project_init_wrote_it(tmp_path, capsys, monkeypatch) -> None:
    """As phase 5's `test_compact_wave_deliveries_survive_resume`: a new project is built in two waves."""
    repo = tmp_path / "new"
    replies = iter(["```python\n" + STORE + "```", "```python\n" + MERGE + "```"])
    monkeypatch.setattr(coordinator, "_receive",
                        lambda *a: ("answered", {"text": next(replies), "reply_id": "msg_answer"}))
    monkeypatch.setattr(coordinator, "time", h.Clock())  # no wall-clock budget
    code = lcb.main(["--repo", str(repo), "project", "build", "--server", "http://127.0.0.1:8080"])
    result = json.loads(capsys.readouterr().out)
    assert code == 0 and result["status"] == "accepted", result
    base = h.rev(repo, h.BASE)
    assert base and base == result["run"]["base_sha"]
    assert h.loose_ref(repo / ".git", h.BASE).is_file()
    assert h.git(repo, "for-each-ref", "refs/lcb").stdout == ""


def test_a_linked_worktree_does_not_inherit_the_project_base(tmp_path: Path) -> None:
    """The base ref is per worktree: a hosted-build `run start` in a linked worktree with no base of its own stops
    as a checkout without a baseline does (`missing_project_baseline`), before any baseline check runs."""
    project, sha = h.make_project(tmp_path)
    linked = tmp_path / "linked"
    rc, out = h.lcb(project, "worktree", "create", "linked", "--path", str(linked))
    assert rc == 0, out
    linked = linked.resolve()
    assert h.rev(linked, "HEAD") == sha and h.rev(linked, h.BASE) is None
    plan = tmp_path / "build.json"
    plan.write_text(json.dumps(build.plan(project_lib.make_contract(project_lib.GOAL, None), "http://127.0.0.1:9", 1)),
                    encoding="utf-8")

    rc, out = h.lcb(linked, "run", "start", "--plan", str(plan))
    assert rc == 3 and out.get("code") == "missing_project_baseline", out
    assert h.git(linked, "for-each-ref", "refs/worktree").stdout == ""


# `run` and `project` refuse unsafe git config and a foreign git dir before their first other git call.


@pytest.mark.parametrize("args", [["run", "status"], ["run", "resume", "--worker", "w1"],
                                  ["run", "start", "--plan", "PLAN"], ["project", "check"],
                                  ["project", "init", "--brief", "BRIEF"]])
def test_run_and_project_refuse_unsafe_git_config(tmp_path: Path, args: list[str]) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    h.start_run(repo, tmp_path)
    plan = h.run_plan_file(tmp_path / "other.json")
    h.git(repo, "config", "core.pager", "less")  # outside the allowlist
    args = [str(plan) if a == "PLAN" else str(h.BRIEF) if a == "BRIEF" else a for a in args]
    journal = h.rev(repo, h.JOURNAL)

    rc, out = h.lcb(repo, *args)
    assert rc == 3 and out.get("code") == "unsafe_git_config", out
    assert out["details"]["keys"] == ["core.pager"], out
    assert h.rev(repo, h.JOURNAL) == journal


@pytest.mark.parametrize("args", [["run", "status"], ["run", "start", "--plan", "PLAN"], ["project", "check"]])
def test_run_and_project_refuse_a_foreign_git_dir(tmp_path: Path, args: list[str]) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    plain = tmp_path / "plain"
    h.git(repo, "worktree", "add", "-q", "-b", "plain", str(plain))  # not made by `lcb worktree create`
    args = [str(h.run_plan_file(tmp_path / "plan.json")) if a == "PLAN" else a for a in args]

    rc, out = h.lcb(plain.resolve(), *args)
    assert rc == 3 and out.get("code") == "foreign_git_dir", out
    assert h.git(repo, "for-each-ref", "refs/worktree").stdout == ""


# Docs.


def _paragraphs(text: str) -> list[str]:
    """Blank-line paragraphs, with each list item on its own."""
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n|\n(?=\s*[-*] |\s*\d+\. )", text) if p.strip()]


def test_the_docs_describe_the_new_boundary() -> None:
    adapter = (h.LCB_ROOT / "adapters" / "claude" / "README.md").read_text(encoding="utf-8")
    paragraphs = _paragraphs(adapter)
    for needle in ("`run start`", "`run resume`", "`run status`", "refs/worktree/lcb-runs", "refs/worktree/lcb-project",
                   "four `excludedCommands`"):
        assert needle in adapter, needle

    def said(*terms: str, any_of: tuple[str, ...] = ()) -> bool:
        return any(all(t in p for t in terms) and (not any_of or any(t in p for t in any_of)) for p in paragraphs)

    flat = " ".join(adapter.split())
    for sentence in (
        "A manual `verify` through Claude's Bash tool runs under the profile.",
        "The verifier of a host-side `run drive` runs on the host, not in the sandbox.",
        "A passing receipt does not by itself show where the command ran or how it was isolated.",
    ):
        assert sentence in flat, f"the README states, verbatim: {sentence}"
    claims = [
        c for c in re.split(r"(?<=[.!?])\s+", flat)
        if re.search(r"receipt", c, re.I) and re.search(r"isolat|sandboxed", c, re.I)
        and re.search(r"\b(proves?|shows?|confirms?|guarantees?|establish(es)?|demonstrates?)\b", c, re.I)
        and not re.search(r"\b(not|never|cannot|no)\b", c, re.I)
    ]
    assert not claims, f"no sentence may say a receipt shows isolation: {claims}"
    assert said("`project", "sandbox"), "why `project` stays sandboxed"
    assert "is not protected from the agent" not in adapter, "the sentence saying the checkpoint is not protected"
    assert "the two `excludedCommands`" not in adapter
    lib = (h.LCB_ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8")
    assert "refs/worktree/lcb-project/base" in lib

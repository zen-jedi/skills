"""P13.U7 unit tests: the locked link closure and the `locked_test_link_unresolved` violation.

The closure itself (`scope_rules.locked_link_closure`) is tested directly on synthetic commits, and
the unresolved reasons are tested end to end through the public CLI: CI (`guard --mode ci`), local
`guard` (cli mode) and a stop-hook mode report `locked_test_link_unresolved`; the pretool path never
does (P13.U7 owner decision 2: pretool hooks deny direct writes only).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from lib.scope_rules import locked_link_closure

REPO_ROOT = Path(__file__).resolve().parents[2]
LCB = REPO_ROOT / "scripts" / "lcb.py"
LINK = "tests/test_locked.py"
TWO_TESTS = "def test_a():\n    assert True\n\n\ndef test_b():\n    assert True\n"
TRIVIAL = "def test_trivial():\n    assert True\n"

REASONS = {
    "dangling": ("../suite/missing.py", {"suite/present.py": TWO_TESTS}),
    "outside_repo": ("../../outside.py", {"suite/present.py": TWO_TESTS}),
    "loop": ("other.py", {"tests/other.py": "", "tests/other2.py": ""}),
    "too_many_links": ("next.py", {}),
    "submodule": ("../vendor/sub", {}),
}


def _env(repo: Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "LCB_REQUIRE_SCOPE", "PYTEST_ADDOPTS"):
        env.pop(key, None)
    env.update(HOME=str(repo.parent / "home"), GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
    (repo.parent / "home").mkdir(exist_ok=True)
    return env


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args], env=_env(repo), capture_output=True, text=True, check=True
    )
    return res.stdout.strip()


def _write(repo: Path, rel: str, text: str) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text, encoding="utf-8")


def _commit(repo: Path, msg: str = "change") -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _link_repo(tmp_path: Path, link_text: str, files: dict[str, str]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, val)
    for rel, text in files.items():
        _write(repo, rel, text)
    _write(repo, "src/app.py", "def f():\n    return 1\n")
    policy = {
        "schema_version": "1.0",
        "verify_commands": [[sys.executable, "-m", "pytest"]],
        "ci_commands": [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]],
        "protected_paths": [],
        "locked_tests": [LINK],
        "approvers": [],
    }
    _write(repo, ".lcb-policy.json", json.dumps(policy, indent=2) + "\n")
    (repo / "tests").mkdir(exist_ok=True)
    os.symlink(link_text, repo / LINK)
    return repo.resolve(), _commit(repo, "base")


def _loop_repo(tmp_path: Path) -> tuple[Path, str]:
    repo, _ = _link_repo(tmp_path, "other.py", {"tests/other.py": ""})
    # tests/other.py -> test_locked.py: the chain loops back to the locked link.
    os.remove(repo / "tests" / "other.py")
    os.symlink("test_locked.py", repo / "tests" / "other.py")
    return repo, _commit(repo, "loop")


def _chain_repo(tmp_path: Path, n: int) -> tuple[Path, str]:
    """`tests/test_locked.py -> h1.py -> ... -> h<n>.py -> ../suite/target.py` (n links after the locked one)."""
    repo, _ = _link_repo(tmp_path, "h1.py", {"suite/target.py": TWO_TESTS})
    for i in range(1, n):
        os.symlink(f"h{i + 1}.py", repo / "tests" / f"h{i}.py")
    os.symlink("../suite/target.py", repo / "tests" / f"h{n}.py")
    return repo, _commit(repo, "chain")


def _submodule_repo(tmp_path: Path) -> tuple[Path, str]:
    """`tests/test_locked.py -> ../vendor/sub`, where `vendor/sub` is a gitlink (mode 160000)."""
    repo, _ = _link_repo(tmp_path, "../vendor/sub", {})
    os.remove(repo / LINK)
    os.symlink("../vendor/sub", repo / LINK)
    _write(repo, ".gitmodules", '[submodule "vendor/sub"]\n\tpath = vendor/sub\n\turl = https://example.com/sub.git\n')
    _git(repo, "add", "-A")
    # `git add` refuses a gitlink whose directory is empty, so the entry is planted in the index directly.
    _git(repo, "update-index", "--add", "--cacheinfo",
         "160000,1234567890123456789012345678901234567890,vendor/sub")
    _git(repo, "commit", "-q", "-m", "submodule")
    return repo, _git(repo, "rev-parse", "HEAD")


def _scope(repo: Path, base: str, *, pinned: bool = True, locked: list[str] | None = None) -> None:
    scope = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**", "suite/**", "tests/**"],
        "locked_test_paths": [LINK] if locked is None else locked,
        "locked_tests_base_ref": base if pinned else None,
        "max_nontest_files": 10,
        "lane": "wave",
        "base_ref": base,
        "verification_cmd": None,
        "created_at": "2026-12-14T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": 1,
    }
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope, indent=2) + "\n", encoding="utf-8")


def _run(repo: Path, *args: str, stdin: str | None = None) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(LCB), "--repo", str(repo), *args],
        env=_env(repo), capture_output=True, text=True, check=False, input=stdin,
    )
    return proc.returncode, json.loads(proc.stdout)


def _unresolved(out: dict) -> list[dict]:
    return [v for v in out["violations"] if v["code"] == "locked_test_link_unresolved"]


def _reason_repo(tmp_path: Path, reason: str) -> tuple[Path, str]:
    if reason == "loop":
        return _loop_repo(tmp_path)
    if reason == "too_many_links":
        return _chain_repo(tmp_path, 40)
    if reason == "submodule":
        return _submodule_repo(tmp_path)
    text, files = REASONS[reason]
    return _link_repo(tmp_path, text, files)


# --- the closure itself ---------------------------------------------------------------------------------


def test_closure_maps_target_and_intermediate_links(tmp_path: Path) -> None:
    repo, _ = _link_repo(tmp_path, "hop.py", {"suite/target.py": TWO_TESTS})
    os.remove(repo / LINK)
    os.symlink("hop.py", repo / LINK)
    os.symlink("../suite/target.py", repo / "tests" / "hop.py")
    sha = _commit(repo, "chain")
    closure, unresolved = locked_link_closure(repo, sha, [LINK])
    assert unresolved == {}, unresolved
    assert closure == {"tests/hop.py": LINK, "suite/target.py": LINK}, closure


def test_closure_covers_every_path_below_a_directory_target(tmp_path: Path) -> None:
    repo, _ = _link_repo(tmp_path, "../shared", {"shared/deep/nested.py": TWO_TESTS})
    closure, unresolved = locked_link_closure(repo, "HEAD", ["tests/test_locked.py"])
    assert unresolved == {}, unresolved
    assert closure == {"shared": LINK}, closure


def test_closure_is_empty_for_unborn_base_and_unlocked_links(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, val)
    assert locked_link_closure(repo, None, [LINK]) == ({}, {})
    _write(repo, "suite/target.py", TWO_TESTS)
    (repo / "tests").mkdir()
    os.symlink("../suite/target.py", repo / LINK)
    _commit(repo, "base")
    assert locked_link_closure(repo, "HEAD", ["tests/unlocked.py"]) == ({}, {})


@pytest.mark.parametrize("reason", ["dangling", "outside_repo", "loop", "too_many_links", "submodule"])
def test_closure_reasons(tmp_path: Path, reason: str) -> None:
    repo, sha = _reason_repo(tmp_path, reason)
    closure, unresolved = locked_link_closure(repo, sha, [LINK])
    assert unresolved == {LINK: reason}, unresolved


# --- the violation, through the CLI ----------------------------------------------------------------------


@pytest.mark.parametrize("reason", ["dangling", "outside_repo", "loop", "too_many_links", "submodule"])
def test_ci_reports_locked_test_link_unresolved(tmp_path: Path, reason: str) -> None:
    repo, base = _reason_repo(tmp_path, reason)
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    _commit(repo, "change")
    rc, out = _run(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 3, out
    hits = _unresolved(out)
    assert [(h["path"], h["details"]["reason"]) for h in hits] == [(LINK, reason)], out


def test_local_guard_cli_reports_locked_test_link_unresolved(tmp_path: Path) -> None:
    repo, base = _reason_repo(tmp_path, "dangling")
    _scope(repo, base)
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    rc, out = _run(repo, "guard")
    assert rc == 3, out
    hits = _unresolved(out)
    assert [(h["path"], h["details"]["reason"]) for h in hits] == [(LINK, "dangling")], out


def test_stop_hook_reports_locked_test_link_unresolved(tmp_path: Path) -> None:
    repo, base = _reason_repo(tmp_path, "dangling")
    _scope(repo, base)
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    rc, out = _run(
        repo, "guard", "--mode", "hook-stop", stdin=json.dumps({"cwd": str(repo), "continuationActive": False})
    )
    assert rc == 0, out
    assert out["decision"] == "continue", out
    assert LINK in out["reason"], out


def test_pretool_never_reports_locked_test_link_unresolved(tmp_path: Path) -> None:
    repo, base = _reason_repo(tmp_path, "dangling")
    _scope(repo, base)
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    for tool, args in (("edit_file", {"Path": "src/app.py"}), ("write_file", {"Path": "suite/missing.py"})):
        rc, out = _run(
            repo,
            "guard",
            "--mode",
            "hook-pretool",
            stdin=json.dumps({"cwd": str(repo), "toolCall": {"name": tool, "args": args}}),
        )
        assert rc == 0, out
        assert "locked_test_link_unresolved" not in json.dumps(out), out
        assert out["decision"] in ("allow", "continue", "deny"), out


def test_codex_patch_denies_a_descendant_of_a_locked_directory(tmp_path: Path) -> None:
    repo, base = _link_repo(tmp_path, "../suite", {"suite/cases.py": TWO_TESTS})
    _scope(repo, base, pinned=False)
    event = {
        "cwd": str(repo), "tool_name": "apply_patch",
        "tool_input": {"patch": "*** Begin Patch\n*** Delete File: suite/cases.py\n*** End Patch\n"},
    }
    rc, result = _run(repo, "guard", "--mode", "hook-codex-pretool", stdin=json.dumps(event))
    assert rc == 0 and result["decision"] == "block"
    assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert f"reached through the locked symlink '{LINK}'" in result["reason"]
    assert "suite/cases.py" in result["reason"]


@pytest.mark.parametrize("reason", REASONS)
def test_pretool_omits_the_entire_unresolved_chain(tmp_path: Path, reason: str) -> None:
    from lib.scope_rules import pretool_closure

    repo, base = _reason_repo(tmp_path, reason)
    assert pretool_closure(repo, {"base_ref": base, "locked_test_paths": [LINK]}) == {}


def test_no_pretool_tree_or_base_lookup_without_locked_patterns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import scope_rules

    monkeypatch.setattr(scope_rules, "resolve_audit_base", lambda *_: pytest.fail("unexpected base lookup"))
    assert scope_rules.pretool_closure(tmp_path, None) == {}
    assert scope_rules.pretool_closure(tmp_path, {"locked_test_paths": []}) == {}


def test_pretool_multiedit_reads_the_locked_tree_once_per_invocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from argparse import Namespace

    from lib import git_ops, guard, sandbox, scope_rules

    monkeypatch.setattr(sandbox, "_hint_root", None)
    monkeypatch.setattr(git_ops, "_CHECKED_GIT_DIRS", {})
    repo, base = _chain_repo(tmp_path, 3)
    _scope(repo, base)
    event = {"cwd": str(repo), "tool": "multiedit",
             "args": {"edits": [{"filePath": "src/app.py"}, {"filePath": "suite/target.py"}]}}
    monkeypatch.setattr(guard, "_read_hook_stdin", lambda: (event, None))
    args = Namespace(mode="hook-opencode-pretool", repo=str(repo), scope=guard.SCOPE_REL, base_ref=None)
    calls: list[list[str]] = []
    run_git = scope_rules.run_git

    def spy(root, argv, *rest, **kwargs):
        calls.append(argv)
        return run_git(root, argv, *rest, **kwargs)

    monkeypatch.setattr(scope_rules, "run_git", spy)
    event["tool"] = "read"
    assert guard._handle_hook_opencode_pretool(args) == 0
    assert json.loads(capsys.readouterr().out)["decision"] == "allow"
    assert not any("ls-tree" in argv for argv in calls)
    event["tool"] = "multiedit"
    for _ in range(2):
        calls.clear()
        assert guard._handle_hook_opencode_pretool(args) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["decision"] == "deny" and LINK in result["reason"]
        assert "suite/target.py" in result["reason"] and "Next:" in result["reason"]
        assert sum("ls-tree" in argv for argv in calls) == 1
        assert calls.count(["cat-file", "--batch"]) == 1


# --- review round 1 --------------------------------------------------------------------------------------


def _ci_repo_with_policy(tmp_path: Path, locked: list[str], protected: list[str]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, val)
    _write(repo, "src/app.py", "def f():\n    return 1\n")
    _write(repo, "suite/cases.py", TWO_TESTS)
    policy = {
        "schema_version": "1.0",
        "verify_commands": [[sys.executable, "-m", "pytest"]],
        "ci_commands": [[sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]],
        "protected_paths": protected,
        "locked_tests": locked,
        "approvers": [],
    }
    _write(repo, ".lcb-policy.json", json.dumps(policy, indent=2) + "\n")
    (repo / "tests").mkdir(exist_ok=True)
    os.symlink("../suite/cases.py", repo / LINK)
    return repo.resolve(), _commit(repo, "base")


def test_ci_reports_both_when_a_closure_path_is_also_protected(tmp_path: Path) -> None:
    """A protected closure path gets protected_path_modified AND locked_test_modified via the link."""
    repo, base = _ci_repo_with_policy(tmp_path, [LINK], ["suite/**"])
    _write(repo, "suite/cases.py", TRIVIAL)
    _commit(repo, "change")
    rc, out = _run(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 3, out
    codes = [(v["code"], v.get("path")) for v in out["violations"]]
    assert ("protected_path_modified", "suite/cases.py") in codes, out
    hit = next(v for v in out["violations"] if v.get("via") == LINK)
    assert hit["code"] == "locked_test_modified" and hit["path"] == "suite/cases.py", out


def test_ci_approval_does_not_waive_a_closure_violation(tmp_path: Path) -> None:
    """`locked_test_modified` via a link is not approvable, so a signed approval cannot clear it."""
    from lib.approval import CI_APPROVABLE_CODES

    repo, base = _ci_repo_with_policy(tmp_path, [LINK], ["suite/**"])
    _write(repo, "suite/cases.py", TRIVIAL)
    _commit(repo, "change")
    rc, out = _run(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 3, out
    hit = next(v for v in out["violations"] if v.get("via") == LINK)
    assert hit["code"] == "locked_test_modified"
    assert "locked_test_modified" not in CI_APPROVABLE_CODES  # an approval can never waive it
    assert "approval" not in hit, hit  # the via violation itself is not tagged as approved


def test_no_cat_file_without_a_locked_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Unlocked symlinks only: no `cat-file` runs at all, and the closure is empty (byte-identical)."""
    import lib.scope_rules as scope_rules

    repo, sha = _link_repo(tmp_path, "../suite/target.py", {"suite/target.py": TWO_TESTS})
    # The repo has one symlink (tests/test_locked.py) but nothing locks it.
    called: list[list[str]] = []
    real_run_git = scope_rules.run_git

    def spy(root, args, *rest, **kw):
        called.append(list(args))
        return real_run_git(root, args, *rest, **kw)

    monkeypatch.setattr(scope_rules, "run_git", spy)
    closure, unresolved = locked_link_closure(repo, sha, ["tests/unlocked.py"])
    assert (closure, unresolved) == ({}, {})
    assert not any("cat-file" in args for args in called), called


def test_link_texts_are_read_in_one_batched_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A locked chain reads its link texts through ONE `cat-file --batch`, not one call per link."""
    import lib.scope_rules as scope_rules

    repo, _ = _link_repo(tmp_path, "hop.py", {"suite/target.py": TWO_TESTS})
    os.symlink("../suite/target.py", repo / "tests" / "hop.py")
    sha = _commit(repo, "chain")
    calls: list[list[str]] = []
    real_run_git = scope_rules.run_git

    def spy(root, args, *rest, **kw):
        calls.append(list(args))
        return real_run_git(root, args, *rest, **kw)

    monkeypatch.setattr(scope_rules, "run_git", spy)
    closure, unresolved = locked_link_closure(repo, sha, [LINK])
    assert unresolved == {} and closure.get("suite/target.py") == LINK, closure
    assert sum(1 for args in calls if "cat-file" in args) == 1, calls


def test_absolute_link_text_at_an_intermediate_hop_is_outside_repo(tmp_path: Path) -> None:
    """`tests/test_locked.py -> hop.py`, `hop.py -> /abs.py`: any absolute hop leaves the repository."""
    repo, _ = _link_repo(tmp_path, "hop.py", {"suite/target.py": TWO_TESTS})
    os.symlink("/abs.py", repo / "tests" / "hop.py")
    sha = _commit(repo, "abs hop")
    closure, unresolved = locked_link_closure(repo, sha, [LINK])
    assert unresolved == {LINK: "outside_repo"}, unresolved


@pytest.mark.parametrize(("hops", "ok"), [(39, True), (40, False)], ids=["40_links", "41_links"])
def test_the_40_link_cap_matches_linux(tmp_path: Path, hops: int, ok: bool) -> None:
    """Linux (MAXSYMLINKS = 40) resolves a chain of 40 links and fails with ELOOP on the 41st."""
    repo, sha = _chain_repo(tmp_path, hops)
    closure, unresolved = locked_link_closure(repo, sha, [LINK])
    if ok:
        assert unresolved == {}, unresolved
        assert closure.get("suite/target.py") == LINK, closure
    else:
        assert unresolved == {LINK: "too_many_links"}, unresolved


def test_a_repeated_link_is_not_a_loop(tmp_path: Path) -> None:
    """The same link met twice with different remaining paths resolves, as the OS does (no ELOOP).

    `tests/test_locked.py -> d/x.py`, `tests/d -> ../suite`, `suite/x.py -> ../tests/d/t.py`: the walk
    crosses `tests/d` (to reach `suite/x.py`), then `tests/d` AGAIN (from `x.py`'s text) with a
    different remaining path — the OS resolves it, so it is not a loop.
    """
    repo, _ = _link_repo(tmp_path, "d/x.py", {"suite/t.py": TWO_TESTS})
    os.symlink("../suite", repo / "tests" / "d")
    os.symlink("../tests/d/t.py", repo / "suite" / "x.py")
    sha = _commit(repo, "repeated directory link")
    closure, unresolved = locked_link_closure(repo, sha, [LINK])
    assert unresolved == {}, unresolved
    assert closure.get("suite/t.py") == LINK, closure


def test_a_true_cycle_is_a_loop(tmp_path: Path) -> None:
    """Two links pointing at each other with the same remaining path: a true cycle."""
    repo, _ = _link_repo(tmp_path, "a.py", {})
    os.symlink("b.py", repo / "tests" / "a.py")
    os.symlink("a.py", repo / "tests" / "b.py")
    sha = _commit(repo, "cycle")
    closure, unresolved = locked_link_closure(repo, sha, [LINK])
    assert unresolved == {LINK: "loop"}, unresolved


def test_local_guard_uses_the_scope_base_not_the_override(tmp_path: Path) -> None:
    """A `--base-ref` override must not move the base the closure is read from.

    The scope has no `locked_tests_base_ref`, so the closure's base is the scope's own `base_ref`;
    a `--base-ref` override naming a later commit must not shrink the closure to empty. The edit is
    uncommitted, so `locked_scope_changed` comes from the working tree alone — the override cannot
    move it — and only the closure base decides whether the `via` violation is reported.
    """
    repo, base = _link_repo(tmp_path, "../src/a.py", {"src/a.py": TWO_TESTS, "src/b.py": TWO_TESTS})
    _scope(repo, base, pinned=False)
    # Commit C retargets the locked link to src/b.py; the closure must still be read at the scope
    # base, where the link points to src/a.py, so an edit of src/a.py is reached through it.
    os.remove(repo / LINK)
    os.symlink("../src/b.py", repo / LINK)
    head = _commit(repo, "retarget the link in C")
    os.remove(repo / LINK)
    os.symlink("../src/a.py", repo / LINK)  # restore the working tree to the scope base's link
    _write(repo, "src/a.py", TRIVIAL)  # an uncommitted edit of the target the scope base reaches
    rc, out = _run(repo, "guard", "--base-ref", head, "--no-require-verify")
    assert rc == 3, out
    hits = [v for v in out["violations"] if v.get("via") == LINK]
    assert hits and hits[0]["path"] == "src/a.py", out


# --- review round 2 --------------------------------------------------------------------------------------


def test_a_locked_link_whose_path_contains_a_newline(tmp_path: Path) -> None:
    """Requests go by blob SHA, so a `\n` in a link's path cannot desynchronise the batch replies."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, val)
    _write(repo, "suite/target.py", TWO_TESTS)
    (repo / "tests").mkdir()
    os.symlink("../suite/target.py", repo / "tests" / "odd\nname.py")
    os.symlink("missing.py", repo / "tests" / "decoy.py")  # a second link that must not steal a reply
    sha = _commit(repo, "weird names")
    closure, unresolved = locked_link_closure(repo, sha, ["tests/odd\nname.py"])
    assert unresolved == {}, unresolved
    assert closure.get("suite/target.py") == "tests/odd\nname.py", closure


def test_a_malformed_cat_file_reply_raises_git_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A short or malformed `cat-file --batch` reply fails closed as `git_error`, not `dangling`."""
    import lib.scope_rules as scope_rules
    from lib.git_ops import LcbError

    repo, sha = _link_repo(tmp_path, "../suite/target.py", {"suite/target.py": TWO_TESTS})
    real_run_git = scope_rules.run_git

    for bad in (b"not-a-header\n", b"1234 blob\nshort"):  # malformed header; truncated body

        def spy(root, args, *rest, reply=bad, **kw):
            if "cat-file" in args:

                class Fake:  # a minimal CompletedProcess stand-in
                    returncode = 0
                    stdout = reply
                    stderr = b""

                return Fake()
            return real_run_git(root, args, *rest, **kw)

        monkeypatch.setattr(scope_rules, "run_git", spy)
        with pytest.raises(LcbError) as exc:
            locked_link_closure(repo, sha, [LINK])
        assert exc.value.code == "git_error", exc.value
    monkeypatch.setattr(scope_rules, "run_git", real_run_git)


def test_a_range_base_ref_still_reports_via(tmp_path: Path) -> None:
    """A scope whose base_ref is a range keeps its antecedent as the closure's base."""
    repo, base = _link_repo(tmp_path, "../suite/cases.py", {"suite/cases.py": TWO_TESTS})
    _write(repo, "suite/cases.py", TRIVIAL)
    head = _commit(repo, "cut the target")
    _scope(repo, f"{base}..{head}", pinned=False)
    rc, out = _run(repo, "guard", "--no-require-verify")
    assert rc == 3, out
    hits = [v for v in out["violations"] if v.get("via") == LINK]
    assert hits and hits[0]["path"] == "suite/cases.py", out


def test_locked_patterns_without_a_locked_symlink_make_no_cat_file_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Locked patterns that match no symlink: the batch is skipped entirely (no `cat-file`)."""
    import lib.scope_rules as scope_rules

    repo, sha = _link_repo(tmp_path, "../suite/target.py", {"suite/target.py": TWO_TESTS})
    called: list[list[str]] = []
    real_run_git = scope_rules.run_git

    def spy(root, args, *rest, **kw):
        called.append(list(args))
        return real_run_git(root, args, *rest, **kw)

    monkeypatch.setattr(scope_rules, "run_git", spy)
    # The pattern is locked but names a regular file, not the repo's one symlink.
    closure, unresolved = locked_link_closure(repo, sha, ["suite/target.py"])
    assert (closure, unresolved) == ({}, {})
    assert not any("cat-file" in args for args in called), called


# --- review round 3 --------------------------------------------------------------------------------------


def _no_lock_repo(tmp_path: Path, base_ref: str) -> Path:
    """A scope with NO locked tests and the given base_ref; the guard runs with a --base-ref override."""
    repo, _ = _link_repo(tmp_path, "../suite/target.py", {"suite/target.py": TWO_TESTS})
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    _commit(repo, "change")
    _scope(repo, base_ref, pinned=False, locked=[])
    return repo


def test_no_locked_tests_and_a_multi_root_head_base_do_not_exit_2(tmp_path: Path) -> None:
    """A literal `HEAD` scope base in a multi-root history: no locked tests, so no base resolution."""
    repo = _no_lock_repo(tmp_path, "HEAD")
    # A second root commit: an orphan branch, then merged in with unrelated histories.
    _git(repo, "checkout", "-q", "--orphan", "orphan")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "orphan root")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--allow-unrelated-histories", "--no-ff", "-m", "two roots", "orphan")
    rc, out = _run(repo, "guard", "--base-ref", "HEAD", "--no-require-verify")
    assert rc != 2, out  # origin/main: no invalid_base_ref, whatever else it reports


def test_no_locked_tests_and_an_unresolvable_range_side_do_not_exit_2(tmp_path: Path) -> None:
    """A scope base_ref range with an unresolvable side: no locked tests, so no base resolution."""
    repo = _no_lock_repo(tmp_path, "no-such-ref..HEAD")
    rc, out = _run(repo, "guard", "--base-ref", "HEAD", "--no-require-verify")
    assert rc != 2, out


def test_a_truncated_cat_file_body_raises_git_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A `<sha> blob 99` header whose body is short fails closed as `git_error`, not `dangling`."""
    import lib.scope_rules as scope_rules
    from lib.git_ops import LcbError

    repo, sha = _link_repo(tmp_path, "../suite/target.py", {"suite/target.py": TWO_TESTS})
    real_run_git = scope_rules.run_git
    reply = b"0123456789abcdef0123456789abcdef01234567 blob 99\nshort"

    def spy(root, args, *rest, **kw):
        if "cat-file" in args:

            class Fake:  # a minimal CompletedProcess stand-in
                returncode = 0
                stdout = reply
                stderr = b""

            return Fake()
        return real_run_git(root, args, *rest, **kw)

    monkeypatch.setattr(scope_rules, "run_git", spy)
    with pytest.raises(LcbError) as exc:
        locked_link_closure(repo, sha, [LINK])
    assert exc.value.code == "git_error", exc.value


# --- review round 4 --------------------------------------------------------------------------------------


def test_no_locked_tests_and_an_unresolvable_scope_base_do_not_exit_2(tmp_path: Path) -> None:
    """No `locked_tests_base_ref`, a scope `base_ref` that no longer resolves, no locked tests:
    `guard --base-ref HEAD` keeps origin/main's behaviour (the override carries the audit, not exit 2).
    """
    repo, base = _link_repo(tmp_path, "../suite/target.py", {"suite/target.py": TWO_TESTS})
    _write(repo, "src/app.py", "def f():\n    return 2\n")
    _commit(repo, "change")
    _scope(repo, "gone-branch", pinned=False, locked=[])
    rc, out = _run(repo, "guard", "--base-ref", "HEAD", "--no-require-verify")
    assert rc != 2, out  # origin/main: the override resolves, so no invalid_base_ref


# --- review round 6 --------------------------------------------------------------------------------------


def _locked_no_symlink_repo(tmp_path: Path, base_ref: str) -> Path:
    """A scope locking a regular test file (no symlink anywhere) with the given, unresolvable `base_ref`."""
    repo, _ = _link_repo(tmp_path, "../suite/target.py", {"suite/target.py": TWO_TESTS})
    os.remove(repo / LINK)
    _write(repo, LINK, TWO_TESTS)  # a regular committed test file, no symlink in the repository
    _commit(repo, "regular locked test")
    _scope(repo, base_ref, pinned=False, locked=[LINK])
    return repo


@pytest.mark.parametrize("base_ref", ["deleted-branch", "HEAD..no-such-ref"])
def test_an_unresolvable_scope_base_with_locked_tests_falls_back(tmp_path: Path, base_ref: str) -> None:
    """A scope base that no longer resolves falls back to the audit base, not exit 2 (origin/main)."""
    repo = _locked_no_symlink_repo(tmp_path, base_ref)
    rc, out = _run(repo, "guard", "--base-ref", "HEAD", "--no-require-verify")
    assert rc != 2, out  # origin/main: no invalid_base_ref from the closure's base read
    assert not [v for v in out.get("violations", []) if v.get("code") == "invalid_base_ref"], out


@pytest.mark.parametrize("base_ref", ["deleted-branch", "HEAD..no-such-ref"])
def test_an_unresolvable_scope_base_still_reports_a_locked_edit(
    tmp_path: Path, base_ref: str
) -> None:
    """With the fallback base, an uncommitted edit of the locked file is still `locked_test_modified`."""
    repo = _locked_no_symlink_repo(tmp_path, base_ref)
    _write(repo, LINK, TRIVIAL)  # an uncommitted edit of the locked test itself
    rc, out = _run(repo, "guard", "--base-ref", "HEAD", "--no-require-verify")
    assert rc == 3, out
    codes = {v.get("code") for v in out["violations"]}
    assert "locked_test_modified" in codes, out
    assert not [v for v in out["violations"] if v.get("via")], out  # no symlink, so no via anywhere

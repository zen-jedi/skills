"""P13.U15 (FOLLOWUPS lines 327 and 328): every place a scope path is matched honours `literal_paths`.

Two gaps stayed open after P13.U9. (1) `shell_guard._symlink_own_path_denial` matches a `find -delete`
traversal's symlink own path against `allowed_paths` with raw `_matches_glob`, so it unlinks a committed
symlink whose path is a class sibling of a `literal_paths` entry (e.g. `app/users/d/page.tsx` beside the
literal `app/users/[id]/page.tsx`) even though the scope admits only the literal path. (2)
`triage._resolve_targets` marks a target literal only when it is an existing tracked file, so a planned
bracket target (the file does not exist yet, so it is not in `repo_files`) is stored as a non-literal glob
that admits a tracked class sibling. A planned bracket target with no tracked class match keeps today's
frozen `missing_target` refusal (exit 2) byte-identical — the phase-11 acceptance pins it.

Behavioral: the public `lcb.py triage`, `guard` and `guard --mode hook-zcode-pretool` CLI as subprocesses
on synthetic repos built with `p13_helpers`. Where a test needs a `literal_paths` scope without triage's
own writing rules, it writes `.lcb/scope.json` directly (the same hand-built-scope style as the P13.U7
unit tests), because `--allowed-paths` values are never literal (P11.U2).

Planted negative controls (RED on `8f3a687`): the find-delete over the class-sibling symlink is denied;
a planned bracket target lands in `literal_paths`; its tracked class sibling is out of scope. Positive
regression controls (pass before and after): the literal target's own directory traversal stays allowed;
an unrelated symlink keeps today's denial; a symlink at an admitted path stays unlink-able; a planned
bracket target without a class match keeps `missing_target`; a plain planned target writes no
`literal_paths` key; the planned-target safety refusals are unchanged.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from p13_helpers import LCB, clean_env, git, lcb, new_repo, write

PY = sys.executable
VERIFY = "true"
BRACKET_PAGE = "app/users/[id]/page.tsx"
PLANNED_BRACKET = "app/users/newdir/[id]/page.tsx"
SIBLING_PAGE = "app/users/newdir/i/page.tsx"


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return new_repo(tmp_path / "repo", files)


def _scope(repo: Path) -> dict:
    return json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))


def _write_scope(repo: Path, allowed: list[str], literal: list[str] | None = None) -> None:
    """A hand-built scope, as the P13.U7 unit tests build theirs: `--allowed-paths` is never literal."""
    scope = {
        "schema_version": "1.0",
        "allowed_paths": allowed,
        "locked_test_paths": [],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": git(repo, "rev-parse", "HEAD"),
        "verification_cmd": VERIFY,
        "created_at": "2026-12-15T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": 1,
    }
    if literal is not None:
        scope["literal_paths"] = literal
    (repo / ".lcb").mkdir(exist_ok=True)
    (repo / ".lcb" / "scope.json").write_text(json.dumps(scope, indent=2) + "\n", encoding="utf-8")


def _pretool_bash(repo: Path, command: str) -> tuple[str, str]:
    """(permission decision, reason) for a Bash tool call running `command`."""
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        cwd=repo, env=clean_env(repo.parent / ".p13-home"),
        input=json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}}),
        capture_output=True, text=True, timeout=240, check=False,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    hook = out.get("hookSpecificOutput", {})
    return hook.get("permissionDecision", "missing"), str(hook.get("permissionDecisionReason", ""))


def _pretool_write(repo: Path, rel: str) -> str:
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        cwd=repo, env=clean_env(repo.parent / ".p13-home"),
        input=json.dumps({"cwd": str(repo), "tool_name": "Write",
                          "tool_input": {"file_path": rel, "content": "x"}}),
        capture_output=True, text=True, timeout=240, check=False,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return out.get("hookSpecificOutput", {}).get("permissionDecision", "missing")


# --- RED: the find-delete over a class-sibling symlink is denied ----------------------------------------


def test_find_delete_refuses_a_symlink_at_a_literal_entry_s_class_sibling(tmp_path: Path) -> None:
    """FOLLOWUPS line 327: the scope admits only `app/users/[id]/page.tsx` (a literal entry), and a
    committed symlink sits at the class-sibling path `app/users/d/page.tsx`, pointing at the allowed
    file itself so the write check's resolution passes; only the link's own path can deny, and today
    `_matches_glob` reads the literal entry as its class, so the unlink is allowed."""
    repo = _repo(tmp_path, {
        ".gitignore": ".lcb/\n",
        BRACKET_PAGE: "1\n",
        "src/a.py": "x = 1\n",
    })
    (repo / "app" / "users" / "d").mkdir(parents=True)
    (repo / "app" / "users" / "d" / "page.tsx").symlink_to("../[id]/page.tsx")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a symlink at the class-sibling path")
    _write_scope(repo, allowed=[BRACKET_PAGE], literal=[BRACKET_PAGE])
    decision, reason = _pretool_bash(repo, "find app/users/d -delete")
    assert decision == "deny", reason
    assert "Blocked write outside allowed_paths: 'app/users/d/page.tsx'" in reason, reason


def test_find_delete_over_the_literal_target_itself_stays_allowed(tmp_path: Path) -> None:
    """Control: the literal entry admits its own path, so a traversal whose only unlinkable entry is
    the literal file itself stays allowed."""
    repo = _repo(tmp_path, {
        ".gitignore": ".lcb/\n",
        BRACKET_PAGE: "1\n",
        "src/a.py": "x = 1\n",
    })
    _write_scope(repo, allowed=[BRACKET_PAGE], literal=[BRACKET_PAGE])
    decision, reason = _pretool_bash(repo, f"find '{'app/users/[id]'}' -delete")
    assert decision == "allow", reason


def test_find_delete_of_a_symlink_at_an_admitted_path_stays_allowed(tmp_path: Path) -> None:
    """Control: a symlink whose own path the scope admits (here: the literal entry's own path, so
    `allowed_by_scope` admits it exactly as `_matches_glob` would) stays unlink-able — the conversion
    cannot be a blanket denial of every symlink unlink."""
    repo = _repo(tmp_path, {
        ".gitignore": ".lcb/\n",
        "src/app.py": "x = 1\n",
    })
    (repo / "app" / "users").mkdir(parents=True)
    (repo / "app" / "users" / "[id]").mkdir()
    (repo / "app" / "users" / "[id]" / "page.tsx").symlink_to("../../../../src/app.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a symlink at the admitted literal path")
    _write_scope(repo, allowed=[BRACKET_PAGE], literal=[BRACKET_PAGE])
    decision, reason = _pretool_bash(repo, f"find '{'app/users/[id]'}' -delete")
    assert decision == "allow", reason


def test_find_delete_of_an_unrelated_symlink_keeps_today_s_decision(tmp_path: Path) -> None:
    """Control: with no `literal_paths` in the scope the matcher is exactly today's `_matches_glob`,
    so a symlink whose own path is outside `allowed_paths` is denied as today (the P13.U9 reading)."""
    repo = _repo(tmp_path, {
        ".gitignore": ".lcb/\n",
        "src/app.py": "x = 1\n",
    })
    notes = repo / "notes"
    notes.mkdir()
    (notes / "link").symlink_to("../src/app.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a symlink outside the scope")
    _write_scope(repo, allowed=["src/**"])
    decision, reason = _pretool_bash(repo, "find notes -delete")
    assert decision == "deny", reason
    assert "Blocked write outside allowed_paths: 'notes/link'" in reason, reason


# --- RED: a planned bracket target is stored literal ----------------------------------------------------


def _planned_repo(tmp_path: Path, *, sibling: bool) -> Path:
    """A repo whose `app/users/newdir/[id]/` parent directory really exists (the planned-target
    branch requires `resolved.parent.is_dir()`), holding a tracked class sibling or none."""
    files = {
        ".gitignore": ".lcb/\n",
        "src/a.py": "x = 1\n",
    }
    if sibling:
        files[SIBLING_PAGE] = "1\n"
    repo = _repo(tmp_path, files)
    # The planned target's parent directory must exist on disk: `app/users/newdir/[id]/page.tsx`
    # names a file under the bracket-named directory, and the planned-target branch checks
    # `resolved.parent.is_dir()` before admitting it.
    (repo / "app" / "users" / "newdir" / "[id]").mkdir(parents=True, exist_ok=True)
    return repo


def test_a_planned_bracket_target_is_stored_literal(tmp_path: Path) -> None:
    """FOLLOWUPS line 328: the planned target's text holds `[`, so today `_resolve_targets` takes the
    glob branch, matches the tracked class sibling and stores the entry without `literal_paths`."""
    repo = _planned_repo(tmp_path, sibling=True)
    lcb(repo, "triage", "--targets", PLANNED_BRACKET, "--verification-cmd", VERIFY, rc=0)
    scope = _scope(repo)
    assert PLANNED_BRACKET in scope["allowed_paths"], scope
    assert scope.get("literal_paths") == [PLANNED_BRACKET], scope


def test_a_planned_bracket_target_no_longer_admits_its_class_sibling(tmp_path: Path) -> None:
    """The attack of FOLLOWUPS line 328: the scope is stored as a glob class, so the tracked sibling
    `app/users/newdir/i/page.tsx` is in scope and writable although the developer named only the
    bracket path. After P13.U15 the sibling is `out_of_scope` and the pretool hook denies it."""
    repo = _planned_repo(tmp_path, sibling=True)
    lcb(repo, "triage", "--targets", PLANNED_BRACKET, "--verification-cmd", VERIFY, rc=0)
    write(repo, SIBLING_PAGE, "changed\n")
    rc, guard = lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc == 3, guard
    assert ("out_of_scope", SIBLING_PAGE) in [
        (v["code"], v.get("path")) for v in guard.get("violations", [])
    ], guard
    assert _pretool_write(repo, SIBLING_PAGE) == "deny"


def test_a_planned_bracket_target_without_a_class_match_keeps_missing_target(tmp_path: Path) -> None:
    """Control (frozen): a bracket target whose class matches no tracked file keeps today's refusal
    byte-identical — exit 2, `missing_target`, the same message. Phase-11's acceptance pins this
    (`test_planted_missing_bracket_target_stays_missing_target`), so P13.U15 may not widen it."""
    repo = _planned_repo(tmp_path, sibling=False)
    rc, out = lcb(repo, "triage", "--targets", PLANNED_BRACKET, "--verification-cmd", VERIFY)
    assert rc == 2, out
    assert out.get("code") == "missing_target", out
    assert out.get("error") == f"Target glob matched no repository files: {PLANNED_BRACKET}", out


# --- Controls: everything else keeps today's decisions --------------------------------------------------


def test_a_plain_planned_target_writes_no_literal_paths_key(tmp_path: Path) -> None:
    """Control: a planned target without glob characters is byte-identical to today (P13.U9's rule:
    no metacharacter, no `literal_paths` key at all)."""
    repo = _planned_repo(tmp_path, sibling=False)
    rc, out = lcb(repo, "triage", "--targets", "app/users/newdir/store.ts",
                  "--verification-cmd", VERIFY, rc=0)
    assert out["planned_targets"] == ["app/users/newdir/store.ts"], out
    scope = _scope(repo)
    assert "literal_paths" not in scope, scope
    assert "app/users/newdir/store.ts" in scope["allowed_paths"], scope


def test_a_planned_target_s_safety_refusals_are_unchanged(tmp_path: Path) -> None:
    """Control: the planned-target safety rules P13.U4-era triage froze are untouched."""
    repo = _planned_repo(tmp_path, sibling=False)
    rc, out = lcb(repo, "triage", "--targets", "app/users/missing_dir/store.ts",
                  "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (2, "missing_target"), out
    rc, out = lcb(repo, "triage", "--targets", "../escape.ts", "--verification-cmd", VERIFY)
    assert rc == 3 and out.get("code") == "path_escapes_repo", out


def test_an_untracked_bracket_file_in_an_ignored_dir_keeps_missing_target(tmp_path: Path) -> None:
    """Control (owner decision 2): the existing-file branch's test stays `repo_files`, so an untracked
    bracket file in an ignored directory keeps today's glob-branch refusal."""
    repo = _repo(tmp_path, {
        ".gitignore": ".lcb/\nignored/\n",
        "src/a.py": "x = 1\n",
    })
    target = repo / "ignored" / "app" / "users" / "[id]" / "page.tsx"
    target.parent.mkdir(parents=True)
    target.write_text("1\n", encoding="utf-8")
    rc, out = lcb(repo, "triage", "--targets", "ignored/app/users/[id]/page.tsx",
                  "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (2, "missing_target"), out

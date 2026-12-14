"""P13.U9 (draft): a file path triage writes into `allowed_paths` admits that file only.

Closes FOLLOWUPS line 252 (P11.U2): `triage --targets app/users/[id]/page.tsx` writes the bracket string into
`scope.allowed_paths` (pinned by the frozen `tests/acceptance/phase11/test_u2_globs_tests_fanin_ground.py`),
and `_matches_glob` reads it as literal-or-class, so the scope also admits `app/users/i/page.tsx`. P13.U9 keeps
the raw string in `allowed_paths` (the frozen pin) and adds the scope field `literal_paths`: an
`allowed_paths` entry also listed there matches only its own text (and paths below it, like any glob-free
pattern). Patterns a human passes with `--allowed-paths`, glob targets, and `protected_paths` /
`locked_tests` keep the P11.U2 literal-or-class reading.

Behavioral: the public `lcb.py triage`, `guard` and `guard --mode hook-zcode-pretool` CLI as subprocesses.

Planted negative controls (RED on the pre-P13.U9 code): a class sibling of a bracket target (`[id]` -> `i`, `d`)
and a `?` sibling of a `?` target are refused by `guard` and denied by the pretool hook; the scope records
`literal_paths`; a re-triage that turns the literal entry back into a `--allowed-paths` glob is
`scope_widening_blocked`. Positive regression controls (pass before and after): the target itself is
admitted; the raw string stays in `allowed_paths`; an explicit `--allowed-paths` bracket glob still
admits its class siblings; a target with no glob characters writes no `literal_paths` key; an identical
re-triage passes.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from p13_helpers import LCB, clean_env, lcb, new_repo, write

PY = sys.executable
VERIFY = f"{PY} -c pass"
BRACKET_PAGE = "app/users/[id]/page.tsx"
QMARK = "src/what?.ts"
FILES = {
    ".gitignore": ".lcb/\n",
    BRACKET_PAGE: "export default function Page() { return 1 }\n",
    "app/users/i/page.tsx": "export default function I() { return 1 }\n",
    "app/users/d/page.tsx": "export default function D() { return 1 }\n",
    QMARK: "export const q = 1\n",
    "src/whatX.ts": "export const x = 1\n",
    "src/a.py": "x = 1\n",
}


def _repo(tmp_path: Path) -> Path:
    return new_repo(tmp_path / "repo", FILES)


def _scope(repo: Path) -> dict:
    return json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))


def _violations(out: dict) -> list[tuple[str, str | None]]:
    return [(v["code"], v.get("path")) for v in out.get("violations", [])]


def _pretool_write(repo: Path, rel: str) -> str:
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x"}})
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        cwd=repo, env=clean_env(repo.parent / ".p13-home"), input=payload,
        capture_output=True, text=True, timeout=240, check=False,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return out.get("hookSpecificOutput", {}).get("permissionDecision", "missing")


def _triage_target(repo: Path, target: str) -> dict:
    _, out = lcb(repo, "triage", "--targets", target, "--verification-cmd", VERIFY, rc=0)
    scope = _scope(repo)
    assert scope["lane"] in ("direct", "plan", "wave"), scope
    assert target in scope["allowed_paths"], scope  # the frozen P11.U2 pin still holds
    return out


@pytest.mark.parametrize(
    ("target", "siblings"),
    [(BRACKET_PAGE, ["app/users/i/page.tsx", "app/users/d/page.tsx"]), (QMARK, ["src/whatX.ts"])],
    ids=["bracket_class", "question_mark"],
)
def test_a_literal_target_admits_only_itself(tmp_path: Path, target: str, siblings: list[str]) -> None:
    repo = _repo(tmp_path)
    _triage_target(repo, target)
    for rel in siblings:
        write(repo, rel, "export const changed = 2\n")
    rc, guard = lcb(repo, "guard", "--mode", "cli")
    assert rc == 3, guard
    for rel in siblings:
        assert ("out_of_scope", rel) in _violations(guard), guard
        assert _pretool_write(repo, rel) == "deny"
    assert ("out_of_scope", target) not in _violations(guard), guard


@pytest.mark.parametrize("dry_run", [False, True], ids=["write", "dry_run"])
def test_scope_records_literal_paths(tmp_path: Path, dry_run: bool) -> None:
    repo = _repo(tmp_path)
    args = ["--dry-run"] if dry_run else []
    _, out = lcb(repo, "triage", "--targets", BRACKET_PAGE, QMARK, "src/a.py", "--verification-cmd", VERIFY,
                 *args, rc=0)
    assert out["scope"]["literal_paths"] == sorted([BRACKET_PAGE, QMARK]), out["scope"]
    assert {BRACKET_PAGE, QMARK, "src/a.py"} <= set(out["scope"]["allowed_paths"]), out["scope"]
    if not dry_run:
        assert _scope(repo)["literal_paths"] == out["scope"]["literal_paths"], _scope(repo)


@pytest.mark.parametrize("target", [BRACKET_PAGE, QMARK], ids=["bracket_class", "question_mark"])
def test_the_literal_target_itself_stays_writable(tmp_path: Path, target: str) -> None:
    """Positive regression control."""
    repo = _repo(tmp_path)
    _triage_target(repo, target)
    write(repo, target, "export const changed = 2\n")
    _rc, guard = lcb(repo, "guard", "--mode", "cli")
    assert ("out_of_scope", target) not in _violations(guard), guard
    assert guard["nontest_files"] == [target], guard
    assert _pretool_write(repo, target) == "allow"


def test_an_explicit_allowed_paths_bracket_glob_keeps_class_semantics(tmp_path: Path) -> None:
    """Positive regression control: a human-written `--allowed-paths` glob means what P11.U2 says."""
    repo = _repo(tmp_path)
    lcb(repo, "triage", "--targets", "src/a.py", "--allowed-paths", BRACKET_PAGE, "--verification-cmd", VERIFY,
        rc=0)
    assert "literal_paths" not in _scope(repo), _scope(repo)
    write(repo, "app/users/i/page.tsx", "export const changed = 2\n")
    _rc, guard = lcb(repo, "guard", "--mode", "cli")
    assert ("out_of_scope", "app/users/i/page.tsx") not in _violations(guard), guard


def test_a_plain_target_writes_no_literal_paths_key(tmp_path: Path) -> None:
    """Positive regression control: scopes without glob characters in their file paths are unchanged."""
    repo = _repo(tmp_path)
    lcb(repo, "triage", "--targets", "src/a.py", "--verification-cmd", VERIFY, rc=0)
    assert "literal_paths" not in _scope(repo), _scope(repo)


def test_retriage_cannot_turn_a_literal_entry_into_a_glob(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _triage_target(repo, BRACKET_PAGE)
    before = (repo / ".lcb" / "scope.json").read_bytes()
    rc, out = lcb(repo, "triage", "--targets", BRACKET_PAGE, "--allowed-paths", BRACKET_PAGE,
                  "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (3, "scope_widening_blocked"), out
    assert BRACKET_PAGE in out["details"]["widening"], out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before


def test_identical_retriage_of_a_literal_target_passes(tmp_path: Path) -> None:
    """Positive regression control."""
    repo = _repo(tmp_path)
    _triage_target(repo, BRACKET_PAGE)
    _triage_target(repo, BRACKET_PAGE)

"""Explicit literal targets, resolution and compatibility with ordinary triage."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from p13_helpers import LCB, clean_env, git, lcb, new_repo, write

PY = sys.executable
VERIFY = f"{PY} -c pass"
BRACKET_PAGE = "app/users/[id]/page.tsx"
SIBLING = "app/users/i/page.tsx"
FILES = {
    ".gitignore": ".lcb/\nignored/\n",
    "app/users/i/page.tsx": "export default function I() { return 1 }\n",
    "app/i/page.tsx": "export default function I2() { return 1 }\n",
    "src/a.py": "x = 1\n",
}


def _repo(tmp_path: Path) -> Path:
    return new_repo(tmp_path / "repo", FILES)


def _clean(repo: Path) -> None:
    assert git(repo, "status", "--porcelain") == "", git(repo, "status", "--porcelain")


def _scope(repo: Path) -> dict:
    return json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))


def _pretool_write(repo: Path, rel: str) -> str:
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x"}})
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        cwd=repo, env=clean_env(repo.parent / ".p13-home"), input=payload,
        capture_output=True, text=True, timeout=240, check=False,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return out.get("hookSpecificOutput", {}).get("permissionDecision", "missing")


def test_a_declared_planned_bracket_target_is_stored_literal(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app/users/[id]").mkdir(parents=True, exist_ok=True)
    _clean(repo)
    _rc, out = lcb(repo, "triage", "--literal-targets", BRACKET_PAGE, "--verification-cmd", VERIFY, rc=0)
    scope = _scope(repo)
    assert scope["literal_paths"] == [BRACKET_PAGE], scope
    assert scope["allowed_paths"] == [BRACKET_PAGE], scope
    assert out["targets"] == [BRACKET_PAGE], out
    assert out["planned_targets"] == [BRACKET_PAGE], out


def test_a_declared_planned_bracket_target_no_longer_admits_its_class_sibling(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app/users/[id]").mkdir(parents=True, exist_ok=True)
    _clean(repo)
    lcb(repo, "triage", "--literal-targets", BRACKET_PAGE, "--verification-cmd", VERIFY, rc=0)
    assert _pretool_write(repo, SIBLING) == "deny"
    assert _pretool_write(repo, BRACKET_PAGE) == "allow"


def test_a_declared_target_under_a_symlinked_bracket_directory_is_stored_resolved(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "real/id").mkdir(parents=True, exist_ok=True)
    (repo / "app").mkdir(parents=True, exist_ok=True)
    (repo / "app/[id]").symlink_to(repo / "real/id", target_is_directory=True)
    git(repo, "add", "app/[id]")
    git(repo, "commit", "-q", "-m", "bracket symlink")
    _clean(repo)
    lcb(repo, "triage", "--literal-targets", "app/[id]/page.tsx", "--verification-cmd", VERIFY, rc=0)
    scope = _scope(repo)
    assert scope["literal_paths"] == ["real/id/page.tsx"], scope
    assert "real/id/page.tsx" in scope["allowed_paths"], scope
    assert _pretool_write(repo, "app/[id]/page.tsx") == "allow"  # resolved to real/id/page.tsx
    assert _pretool_write(repo, "app/i/page.tsx") == "deny"  # the tracked class sibling of the spelling


def test_a_declared_target_whose_parent_resolves_outside_the_repository_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    (repo / "app").mkdir(parents=True, exist_ok=True)
    (repo / "app/[id]").symlink_to(outside, target_is_directory=True)
    git(repo, "add", "app/[id]")
    git(repo, "commit", "-q", "-m", "bracket symlink out")
    _clean(repo)
    rc, out = lcb(repo, "triage", "--literal-targets", "app/[id]/page.tsx", "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (3, "path_escapes_repo"), out


def test_a_declared_target_with_a_missing_parent_is_stored_resolved(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "real/id").mkdir(parents=True, exist_ok=True)
    (repo / "app").mkdir(parents=True, exist_ok=True)
    (repo / "app/[id]").symlink_to(repo / "real/id", target_is_directory=True)
    git(repo, "add", "app/[id]")
    git(repo, "commit", "-q", "-m", "bracket symlink")
    _clean(repo)
    _rc, out = lcb(repo, "triage", "--literal-targets", "app/[id]/new/page.tsx",
                   "--verification-cmd", VERIFY, rc=0)
    scope = _scope(repo)
    assert scope["literal_paths"] == ["real/id/new/page.tsx"], scope
    assert "real/id/new/page.tsx" in scope["allowed_paths"], scope
    assert scope["targets"] == ["real/id/new/page.tsx"], scope
    assert out["planned_targets"] == ["real/id/new/page.tsx"], out


def test_a_declared_directory_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app/users/[id]").mkdir(parents=True, exist_ok=True)
    _clean(repo)
    rc, out = lcb(repo, "triage", "--literal-targets", "app/users/[id]", "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (2, "invalid_target"), out


def test_a_declared_trailing_slash_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app/users/[id]").mkdir(parents=True, exist_ok=True)
    _clean(repo)
    rc, out = lcb(repo, "triage", "--literal-targets", BRACKET_PAGE + "/", "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (2, "invalid_target"), out


def test_a_declared_value_with_a_wildcard_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _clean(repo)
    rc, out = lcb(repo, "triage", "--literal-targets", "app/users/*.tsx", "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (2, "invalid_target"), out
    rc, out = lcb(repo, "triage", "--literal-targets", "src/what?.ts", "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (2, "invalid_target"), out


def test_an_existing_declared_target_that_is_not_tracked_is_stored_literal(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    write(repo, "ignored/app/users/[id]/page.tsx", "export default function Page() { return 1 }\n")
    _clean(repo)
    lcb(repo, "triage", "--literal-targets", "ignored/app/users/[id]/page.tsx",
        "--verification-cmd", VERIFY, rc=0)
    scope = _scope(repo)
    assert scope["literal_paths"] == ["ignored/app/users/[id]/page.tsx"], scope
    assert "ignored/app/users/[id]/page.tsx" in scope["allowed_paths"], scope


def test_a_declared_target_re_requested_as_a_targets_glob_is_widening(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app/users/[id]").mkdir(parents=True, exist_ok=True)
    _clean(repo)
    lcb(repo, "triage", "--literal-targets", BRACKET_PAGE, "--verification-cmd", VERIFY, rc=0)
    before = (repo / ".lcb" / "scope.json").read_bytes()
    rc, out = lcb(repo, "triage", "--targets", BRACKET_PAGE, "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (3, "scope_widening_blocked"), out
    assert BRACKET_PAGE in out["details"]["widening"], out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before


def test_literal_targets_is_refused_with_allowed_paths_and_when_duplicated(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app/users/[id]").mkdir(parents=True, exist_ok=True)
    _clean(repo)
    rc, out = lcb(repo, "triage", "--literal-targets", BRACKET_PAGE, "--allowed-paths", "src/**",
                  "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (2, "invalid_target"), out
    rc, out = lcb(repo, "triage", "--targets", BRACKET_PAGE, "--literal-targets", BRACKET_PAGE,
                  "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (2, "invalid_target"), out


def test_neither_targets_nor_literal_targets_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _clean(repo)
    rc, out = lcb(repo, "triage", "--verification-cmd", VERIFY)
    assert rc == 2, out
    assert "--targets" in out.get("error", ""), out
    assert "--literal-targets" in out.get("error", ""), out


def test_targets_answers_are_unchanged(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app/users/[id]").mkdir(parents=True, exist_ok=True)
    _clean(repo)
    _rc, out = lcb(repo, "triage", "--targets", BRACKET_PAGE, "--verification-cmd", VERIFY, rc=0)
    assert out["targets"] == [SIBLING], out
    assert "literal_paths" not in out["scope"], out["scope"]


def test_a_targets_bracket_target_without_a_class_match_keeps_missing_target(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app/users/[id]").mkdir(parents=True, exist_ok=True)
    _clean(repo)
    rc, out = lcb(repo, "triage", "--targets", "app/users/[id]/missing.tsx", "--verification-cmd", VERIFY)
    assert (rc, out.get("code")) == (2, "missing_target"), out


def test_p13_u9_behaviour_is_unchanged(tmp_path: Path) -> None:
    repo = new_repo(tmp_path / "repo", {**FILES, BRACKET_PAGE: "export default function Page() { return 1 }\n"})
    _clean(repo)
    _rc, out = lcb(repo, "triage", "--targets", BRACKET_PAGE, "--verification-cmd", VERIFY, rc=0)
    assert out["targets"] == [BRACKET_PAGE], out
    assert out["scope"]["literal_paths"] == [BRACKET_PAGE], out["scope"]


def test_an_explicit_allowed_paths_bracket_glob_keeps_class_semantics(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _clean(repo)
    lcb(repo, "triage", "--targets", "src/a.py", "--allowed-paths", BRACKET_PAGE, "--verification-cmd", VERIFY,
        rc=0)
    assert "literal_paths" not in _scope(repo), _scope(repo)
    write(repo, SIBLING, "export const changed = 2\n")
    assert _pretool_write(repo, SIBLING) == "allow"


def test_final_link_uses_the_actual_file_even_for_duplicate_aliases(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "app/[x]").symlink_to("../src/a.py")
    git(repo, "add", "app/[x]")
    git(repo, "commit", "-qm", "link")
    lcb(repo, "triage", "--literal-targets", "app/[x]", "src/a.py", "--verification-cmd", VERIFY, rc=0)
    scope = _scope(repo)
    assert scope["targets"] == scope["literal_paths"] == ["src/a.py"]
    assert _pretool_write(repo, "app/[x]") == "allow"
    before = (repo / ".lcb/scope.json").read_bytes()
    for ordinary in ("src/a.py", "src", "src/*.py"):
        rc, out = lcb(repo, "triage", "--targets", ordinary, "--literal-targets", "app/[x]",
                      "--verification-cmd", VERIFY)
        assert (rc, out.get("code")) == (2, "invalid_target"), out
    assert (repo / ".lcb/scope.json").read_bytes() == before


def test_literal_resolution_checks_the_whole_path(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "out").symlink_to(tmp_path / "outside")
    (repo / "state").symlink_to(".lcb/scope.json")
    (repo / "inside").symlink_to(".lcb", target_is_directory=True)
    git(repo, "add", "out", "state", "inside")
    git(repo, "commit", "-qm", "links")
    for raw, rc, code in [
        ("out", 3, "path_escapes_repo"), ("state", 3, "invalid_target"),
        ("inside/next", 3, "invalid_target"), (".lcb/f", 3, "invalid_target"),
        ("app/..", 2, "invalid_target"), ("app/.", 2, "invalid_target"),
        ("app/[z-a].ts", 2, "invalid_target"), ("app/?.ts", 2, "invalid_target"),
        (str(repo / "src/a.py"), 3, "path_escapes_repo"),
    ]:
        _, result = lcb(repo, "triage", "--literal-targets", raw, "--verification-cmd", VERIFY, rc=rc)
        assert result["code"] == code, (raw, result)
        assert not (repo / ".lcb/scope.json").exists()


def test_disjoint_ordinary_and_declared_targets_compose(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _, out = lcb(repo, "triage", "--targets", "src/a.py", "--literal-targets", BRACKET_PAGE,
                 "--verification-cmd", VERIFY, "--dry-run", rc=0)
    assert set(out["targets"]) == {BRACKET_PAGE, "src/a.py"}
    assert out["scope"]["literal_paths"] == [BRACKET_PAGE]
    assert out["planned_targets"] == [BRACKET_PAGE]
    assert not (repo / ".lcb/scope.json").exists()

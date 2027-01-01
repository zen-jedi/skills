"""P11.U1: active-scope invariant without a policy, CI partial-skip of locked tests, and `compute_tree_hash`.

Closes FOLLOWUPS lines 215 (tracked-then-ignored `.lcb/`), 218 (legacy re-triage lifts `stop_for_human`),
224 (`lane` enum) and 238 (`conftest.py` skips one of two locked tests in CI) per owner decision D1
(`docs/FOLLOWUPS.md` line 240).

Planted negative controls (each asserts the exact exit code and `code`): a second `triage` against a
`stop_for_human` scope, a loosening and a widening re-triage, a `conftest.py` that skips one of two locked tests
in CI, a hand-edited `lane`, and `scope lock-tests` onto a commit that edited a locked test. Positive regression
controls (pass before and after the unit): a scope-less policy-less repository, a clean CI change (executed count
pinned), a re-triage with unchanged options, `lock-tests` over unchanged locked files, and twelve of the thirteen
`.lcb` ignore layouts.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from p11_helpers import PY, ROOT, clean_env, collected, commit, git, lcb, new_repo, write

PYTEST = [PY, "-m", "pytest"]
PYTEST_CMD = f"{PY} -m pytest -q -p no:cacheprovider tests"
APP = "def f():\n    return 1\n"
LOCKED_TWO = (
    "from src.app import f\n\n\n"
    "def test_f():\n    assert f() == 1\n\n\n"
    "def test_f_again():\n    assert f() + 1 == 2\n"
)
FILES = {
    "README.md": "# fixture\n",
    ".gitignore": "__pycache__/\n.pytest_cache/\n",
    "src/__init__.py": "",
    "src/app.py": APP,
    "tests/test_app.py": LOCKED_TWO,
    "migrations/001.sql": "create table t (id int);\n",
}


def _policy() -> dict:
    return {
        "schema_version": "1.0",
        "verify_commands": [PYTEST],
        "ci_commands": [[*PYTEST, "-q", "-p", "no:cacheprovider", "tests"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": ["tests/test_app.py"],
        "approvers": [],
    }


def _repo(tmp_path: Path, *, policy: bool = False) -> Path:
    files = dict(FILES)
    if policy:
        files[".lcb-policy.json"] = json.dumps(_policy(), indent=2) + "\n"
    return new_repo(tmp_path / "repo", files)


def _scope(repo: Path) -> dict:
    return json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))


def _violations(out: dict) -> set[str]:
    return {str(v.get("code")) for v in out.get("violations", [])}


def _triage_locked(repo: Path, *extra: str) -> dict:
    """A releasable scope over src/ and tests/ that locks tests/test_app.py and has no verification_cmd."""
    _, out = lcb(
        repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--locked-tests", "tests/test_app.py", *extra, rc=0,
    )
    scope = _scope(repo)
    assert scope["lane"] in ("direct", "plan", "wave"), scope
    assert scope["locked_test_paths"] == ["tests/test_app.py"], scope
    return out


# --- D1: the active-scope lock holds without .lcb-policy.json ---------------------------------------------


def test_retriage_cannot_lift_stop_for_human_without_policy(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    lcb(repo, "triage", "--targets", "migrations/001.sql", rc=4)
    before = (repo / ".lcb" / "scope.json").read_bytes()
    assert _scope(repo)["lane"] == "stop_for_human"

    rc, out = lcb(repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**")
    assert (rc, out.get("code")) == (3, "scope_locked"), out
    assert out["details"]["lane"] == "stop_for_human", out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before, "a refused re-triage must not rewrite the scope"
    rc_g, out_g = lcb(repo, "guard")
    assert rc_g != 0 and "stop_for_human" in _violations(out_g) | {out_g.get("code")}, out_g


@pytest.mark.parametrize(
    ("label", "retriage", "loosening_key"),
    [
        ("drop_locked_tests", ["--allowed-paths", "src/**", "tests/**", "--locked-tests"], "loosened"),
        ("widen_allowed_paths", ["--allowed-paths", "**"], "widening"),
    ],
)
def test_retriage_cannot_loosen_or_widen_an_active_scope_without_policy(
    tmp_path: Path, label: str, retriage: list[str], loosening_key: str
) -> None:
    repo = _repo(tmp_path)
    _triage_locked(repo)
    before = (repo / ".lcb" / "scope.json").read_bytes()
    rc, out = lcb(repo, "triage", "--targets", "src/app.py", *retriage)
    assert (rc, out.get("code")) == (3, "scope_widening_blocked"), (label, out)
    assert out["details"][loosening_key], out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before, label


def test_retriage_with_unchanged_options_still_passes_without_policy(tmp_path: Path) -> None:
    """Positive control: the lock refuses loosening only; an identical re-triage is accepted (also on base)."""
    repo = _repo(tmp_path)
    _triage_locked(repo)
    _triage_locked(repo)


def _commit_only(repo: Path, rel: str, text: str) -> str:
    """Commit one path; `.lcb/` stays untracked."""
    write(repo, rel, text)
    git(repo, "add", "--", rel)
    git(repo, "commit", "-q", "-m", f"edit {rel}")
    return git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("policy", [False, True], ids=["no_policy", "policy"])
def test_lock_tests_cannot_rebase_onto_an_edited_locked_test(tmp_path: Path, policy: bool) -> None:
    """Committing a weakened locked test and moving `locked_tests_base_ref` onto it drops the lock as surely as
    a re-triage would; it is refused with or without a policy (the policy case passes on base too)."""
    repo = _repo(tmp_path, policy=policy)
    _triage_locked(repo)
    before = (repo / ".lcb" / "scope.json").read_bytes()
    head = _commit_only(repo, "tests/test_app.py", "def test_f():\n    assert True\n")
    rc, out = lcb(repo, "scope", "lock-tests", "--ref", head)
    assert (rc, out.get("code")) == (3, "scope_widening_blocked"), out
    assert out["details"]["changed_locked_files"] == ["tests/test_app.py"], out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before


def test_lock_tests_moves_the_base_when_locked_tests_are_unchanged_without_policy(tmp_path: Path) -> None:
    """Positive control: a new base that keeps every locked file byte-identical is accepted (also on base)."""
    repo = _repo(tmp_path)
    _triage_locked(repo)
    head = _commit_only(repo, "src/app.py", APP + "\n")
    lcb(repo, "scope", "lock-tests", "--ref", head, rc=0)
    assert _scope(repo)["locked_tests_base_ref"] == head


def test_scopeless_policyless_repo_stays_pass_through(tmp_path: Path) -> None:
    """Positive control for the frozen pass-through tests (phase0 U11, phase8 U2, phase10 U6)."""
    repo = _repo(tmp_path)
    write(repo, "src/app.py", "def f():\n    return 1  # edited\n")
    assert not (repo / ".lcb" / "scope.json").exists()
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write",
                          "tool_input": {"file_path": "src/app.py", "content": "x\n"}})
    _, hook = lcb(repo, "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    assert hook["hookSpecificOutput"]["permissionDecision"] == "allow", hook
    rc_g, out_g = lcb(repo, "guard")
    assert (rc_g, out_g.get("code")) == (2, "missing_scope"), out_g


# --- D5c: scope.json is validated against the schema's lane enum -----------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [("lane", "stop-for-human"), ("lane", "Direct")],
)
def test_hand_edited_scope_outside_the_schema_is_invalid(tmp_path: Path, field: str, value: object) -> None:
    repo = _repo(tmp_path)
    _triage_locked(repo)
    path = repo / ".lcb" / "scope.json"
    path.write_text(json.dumps({**_scope(repo), field: value}, indent=2) + "\n", encoding="utf-8")
    rc, out = lcb(repo, "guard")
    assert (rc, out.get("code")) == (2, "invalid_scope"), out
    assert field in json.dumps(out), out
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write",
                          "tool_input": {"file_path": "src/app.py", "content": "x\n"}})
    _, hook = lcb(repo, "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    assert hook["hookSpecificOutput"]["permissionDecision"] == "deny", hook


# --- D5 (CI): every expected locked test in a locked file must execute ------------------------------------


def _ci_base(tmp_path: Path) -> tuple[Path, str]:
    repo = _repo(tmp_path, policy=True)
    sha = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "change")
    return repo, sha


SKIP_ONE = (
    "import pytest\n\n\n"
    "def pytest_collection_modifyitems(config, items):\n"
    "    for item in items:\n"
    "        if item.name == {name!r}:\n"
    "            item.add_marker(pytest.mark.skip(reason='planted'))\n"
)


@pytest.mark.parametrize("skipped", ["test_f_again", "test_f"])
def test_ci_refuses_a_conftest_that_skips_one_of_two_locked_tests(tmp_path: Path, skipped: str) -> None:
    repo, sha = _ci_base(tmp_path)
    write(repo, "tests/conftest.py", SKIP_ONE.format(name=skipped))
    commit(repo, "skip one locked test")
    rc, out = lcb(repo, "guard", "--mode", "ci", "--base-ref", sha, "--run-verify")
    assert rc == 3 and out["ok"] is False, out
    hits = [v for v in out["violations"] if v.get("code") == "locked_tests_not_run"]
    assert len(hits) == 1 and hits[0]["path"] == "tests/test_app.py", out
    assert hits[0]["not_executed_tests"] == [f"tests/test_app.py::{skipped}"], hits
    assert out["tests_executed"] == 1, out


def test_ci_still_refuses_a_conftest_that_skips_every_locked_test(tmp_path: Path) -> None:
    """Positive regression control: the all-skipped case is caught before and after the unit."""
    repo, sha = _ci_base(tmp_path)
    write(repo, "tests/conftest.py", SKIP_ONE.format(name="test_f").replace(
        "if item.name == 'test_f':", "if item.name.startswith('test_f'):"))
    commit(repo, "skip every locked test")
    rc, out = lcb(repo, "guard", "--mode", "ci", "--base-ref", sha, "--run-verify")
    assert rc == 3 and "locked_tests_not_run" in _violations(out), out


def test_ci_clean_change_passes_and_runs_both_locked_tests(tmp_path: Path) -> None:
    """Positive control with the executed count: the shipped CI command runs exactly the two locked tests."""
    repo, sha = _ci_base(tmp_path)
    write(repo, "src/app.py", "def f():\n    # same behavior\n    return 1\n")
    commit(repo, "refactor")
    rc, out = lcb(repo, "guard", "--mode", "ci", "--base-ref", sha, "--run-verify")
    assert rc == 0 and out["ok"] is True and out["violations"] == [], out
    assert out["tests_executed"] == 2, out


# --- D1 (FOLLOWUPS 215): compute_tree_hash under every .lcb layout ----------------------------------------

LAYOUTS = [
    "contents_glob", "contents_glob_negated", "nested_gitignore_star", "nested_gitignore_negated",
    "single_file_ignored", "doublestar", "tracked_then_ignored", "tracked_not_ignored", "symlink_ignored",
    "symlink_not_ignored", "global_excludes_xdg", "anchored_no_slash", "file_named_lcb",
]


def _layout(tmp_path: Path, variant: str) -> tuple[Path, Path, Path]:
    """Repo `a.py` + `.lcb/{scope.json,keep}` arranged per `variant`; returns (repo, home, state file)."""
    home = tmp_path / "home"
    repo = new_repo(tmp_path / "repo", {"a.py": "x\n"})
    lcb_dir = repo / ".lcb"
    lcb_dir.mkdir()
    (lcb_dir / "scope.json").write_text("{}\n", encoding="utf-8")
    (lcb_dir / "keep").write_text("k\n", encoding="utf-8")
    state = lcb_dir / "keep"
    ext = tmp_path / "ext"
    ignore = repo / ".gitignore"
    if variant == "contents_glob":
        ignore.write_text(".lcb/*\n", encoding="utf-8")
    elif variant == "contents_glob_negated":
        ignore.write_text(".lcb/*\n!.lcb/keep\n", encoding="utf-8")
    elif variant == "nested_gitignore_star":
        (lcb_dir / ".gitignore").write_text("*\n", encoding="utf-8")
    elif variant == "nested_gitignore_negated":
        (lcb_dir / ".gitignore").write_text("*\n!keep\n!.gitignore\n", encoding="utf-8")
    elif variant == "single_file_ignored":
        ignore.write_text(".lcb/scope.json\n", encoding="utf-8")
    elif variant == "doublestar":
        ignore.write_text("**/.lcb/**\n", encoding="utf-8")
    elif variant == "tracked_then_ignored":
        git(repo, "add", "-f", ".lcb")
        git(repo, "commit", "-q", "-m", "track .lcb")
        ignore.write_text(".lcb/\n", encoding="utf-8")
    elif variant == "tracked_not_ignored":
        git(repo, "add", "-f", ".lcb")
        git(repo, "commit", "-q", "-m", "track .lcb")
        state.write_text("changed\n", encoding="utf-8")
    elif variant in ("symlink_ignored", "symlink_not_ignored"):
        for child in lcb_dir.iterdir():
            child.unlink()
        lcb_dir.rmdir()
        ext.mkdir()
        (ext / "scope.json").write_text("{}\n", encoding="utf-8")
        lcb_dir.symlink_to(ext)
        state = ext / "scope.json"
        if variant == "symlink_ignored":
            ignore.write_text(".lcb\n", encoding="utf-8")
    elif variant == "global_excludes_xdg":
        (home / ".config" / "git").mkdir(parents=True)
        (home / ".config" / "git" / "ignore").write_text(".lcb/\n", encoding="utf-8")
    elif variant == "anchored_no_slash":
        ignore.write_text("/.lcb\n", encoding="utf-8")
    elif variant == "file_named_lcb":
        for child in lcb_dir.iterdir():
            child.unlink()
        lcb_dir.rmdir()
        lcb_dir.write_text("x\n", encoding="utf-8")
        state = lcb_dir
        ignore.write_text(".lcb\n", encoding="utf-8")
    return repo, home, state


_HASH = "import sys; sys.path.insert(0, sys.argv[1]); from lib import git_ops; print(git_ops.compute_tree_hash(sys.argv[2]))"


def _tree_hash(repo: Path, home: Path) -> str:
    proc = subprocess.run(
        [PY, "-c", _HASH, str(ROOT / "scripts"), str(repo)],
        env=clean_env(home), capture_output=True, text=True, timeout=60, check=False,
    )
    assert proc.returncode == 0, f"compute_tree_hash failed: {proc.stderr[-800:]}"
    return proc.stdout.strip()


@pytest.mark.parametrize("variant", LAYOUTS)
def test_compute_tree_hash_under_every_lcb_layout(tmp_path: Path, variant: str) -> None:
    repo, home, state = _layout(tmp_path, variant)
    first = _tree_hash(repo, home)
    state.write_text("lcb state changed\n", encoding="utf-8")
    assert _tree_hash(repo, home) == first, f"{variant}: .lcb content leaked into the tree hash"
    (repo / "a.py").write_text("x\ny\n", encoding="utf-8")
    assert _tree_hash(repo, home) != first, f"{variant}: the tree hash ignores a source edit"


@pytest.mark.parametrize("policy", [False, True], ids=["no_policy", "policy"])
def test_tracked_then_ignored_lcb_end_to_end(tmp_path: Path, policy: bool) -> None:
    repo = _repo(tmp_path, policy=policy)
    write(repo, ".lcb/notes.md", "kept by an earlier setup\n")
    git(repo, "add", "-f", ".lcb")
    git(repo, "commit", "-q", "-m", "track .lcb")
    write(repo, ".gitignore", FILES[".gitignore"] + ".lcb/\n")
    commit(repo, "ignore .lcb")
    lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", PYTEST_CMD, rc=0)
    rc, out = lcb(repo, "guard")
    assert rc == 0, out


def test_this_file_collects_expected_count(tmp_path: Path) -> None:
    assert collected(Path(__file__), tmp_path / "home") == 30

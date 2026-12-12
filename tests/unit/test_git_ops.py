"""Unit tests for bootstrap layout, schemas, git_ops primitives, and lcb.py CLI."""

from __future__ import annotations

import ast
import io
import json
import os
import sys
from pathlib import Path

import pytest
from lcb_worktree import lcb_worktree

import lcb
from conftest import REPO_ROOT, SCHEMAS_DIR, SCRIPTS_DIR, git_run
from lib.git_ops import (
    EXIT_CLI_ERROR,
    EXIT_INTERNAL,
    EXIT_MISSING_BINARY,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    ExitCode,
    LcbError,
    compute_tree_hash,
    diag,
    head_sha,
    is_test_path,
    json_emit,
    realpath_in_repo,
    repo_root,
    resolve_git_index,
    run_git,
)


def test_repo_root_and_head_sha(temp_repo: Path, unborn_repo: Path, tmp_path: Path) -> None:
    assert repo_root(temp_repo) == temp_repo
    assert repo_root(temp_repo / "src") == temp_repo
    assert repo_root(temp_repo / "src" / "app.py") == temp_repo

    sha = head_sha(temp_repo)
    assert sha is not None and len(sha) == 40
    assert head_sha(unborn_repo) is None

    non_repo = tmp_path / "plain-dir"
    non_repo.mkdir()
    with pytest.raises(LcbError) as exc_info:
        repo_root(non_repo)
    assert exc_info.value.exit_code == EXIT_CLI_ERROR

    with pytest.raises(LcbError) as missing_exc:
        repo_root(tmp_path / "does-not-exist")
    assert missing_exc.value.exit_code == EXIT_CLI_ERROR


def test_resolve_git_index_normal_unborn_and_worktree(
    temp_repo: Path,
    unborn_repo: Path,
    temp_worktree: Path,
) -> None:
    # Unborn repo with nothing staged has no index on disk yet.
    assert resolve_git_index(unborn_repo) is None

    # After staging a file in an unborn repo, index exists and resolves.
    (unborn_repo / "hello.txt").write_text("hi\n", encoding="utf-8")
    git_run(unborn_repo, "add", "hello.txt")
    unborn_idx = resolve_git_index(unborn_repo)
    assert unborn_idx == (unborn_repo / ".git" / "index").resolve()
    assert unborn_idx is not None and unborn_idx.exists()

    # Normal committed repo index.
    main_idx = resolve_git_index(temp_repo)
    assert main_idx == (temp_repo / ".git" / "index").resolve()
    assert main_idx is not None and main_idx.exists()

    # Worktree has `.git` as a file and stores its index under main `.git/worktrees/<wt>/index`.
    assert (temp_worktree / ".git").is_file()
    wt_idx = resolve_git_index(temp_worktree)
    assert wt_idx is not None and wt_idx.exists()
    assert wt_idx != main_idx
    assert wt_idx.parent.name == temp_worktree.name


def test_compute_tree_hash_excludes_lcb_and_preserves_real_index(temp_repo: Path) -> None:
    real_idx = resolve_git_index(temp_repo)
    assert real_idx is not None
    idx_bytes_before = real_idx.read_bytes()

    base_hash = compute_tree_hash(temp_repo)
    assert len(base_hash) == 40
    assert real_idx.read_bytes() == idx_bytes_before

    # Adding `.lcb/` files (even when `.lcb/` is NOT in `.gitignore`) must not change hash.
    lcb_dir = temp_repo / ".lcb"
    lcb_dir.mkdir()
    (lcb_dir / "scope.json").write_text('{"lane":"direct"}\n', encoding="utf-8")
    (lcb_dir / "verify_receipt.json").write_text('{"passed":true}\n', encoding="utf-8")

    assert compute_tree_hash(temp_repo, exclude_lcb=True) == base_hash
    assert compute_tree_hash(temp_repo, exclude_lcb=False) != base_hash
    assert real_idx.read_bytes() == idx_bytes_before

    # Untracked source file changes tree hash without polluting real index.
    (temp_repo / "src" / "new_mod.py").write_text("x = 1\n", encoding="utf-8")
    modified_hash = compute_tree_hash(temp_repo, exclude_lcb=True)
    assert modified_hash != base_hash
    assert real_idx.read_bytes() == idx_bytes_before
    assert "new_mod.py" in git_run(temp_repo, "ls-files", "--others", "--exclude-standard").stdout

    # 1-byte edit to a tracked file invalidates the tree hash.
    (temp_repo / "src" / "app.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    edited_hash = compute_tree_hash(temp_repo, exclude_lcb=True)
    assert edited_hash != modified_hash


@pytest.mark.parametrize("where", [".gitignore", ".git/info/exclude"])
def test_compute_tree_hash_with_gitignored_lcb(temp_repo: Path, where: str) -> None:
    ignore_file = temp_repo / where
    ignore_file.parent.mkdir(parents=True, exist_ok=True)
    existing = ignore_file.read_text(encoding="utf-8") if ignore_file.exists() else ""
    ignore_file.write_text(existing + "\n.lcb/\n", encoding="utf-8")
    base_hash = compute_tree_hash(temp_repo)

    (temp_repo / ".lcb").mkdir()
    (temp_repo / ".lcb" / "scope.json").write_text('{"lane":"direct"}\n', encoding="utf-8")
    assert compute_tree_hash(temp_repo, exclude_lcb=True) == base_hash

    (temp_repo / "src" / "app.py").write_text("def run():\n    return 3\n", encoding="utf-8")
    assert compute_tree_hash(temp_repo, exclude_lcb=True) != base_hash


def test_compute_tree_hash_unborn_and_worktree(unborn_repo: Path, temp_worktree: Path) -> None:
    # Empty unborn repo returns Git's empty tree OID without creating `.git/index`.
    empty_oid = compute_tree_hash(unborn_repo)
    assert empty_oid == "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    assert resolve_git_index(unborn_repo) is None

    (unborn_repo / "first.py").write_text("print('ok')\n", encoding="utf-8")
    (unborn_repo / ".lcb").mkdir()
    (unborn_repo / ".lcb" / "scope.json").write_text("{}", encoding="utf-8")
    unborn_with_file = compute_tree_hash(unborn_repo, exclude_lcb=True)
    assert unborn_with_file != empty_oid
    assert resolve_git_index(unborn_repo) is None

    # Worktree computation works without touching worktree real index.
    wt_idx = resolve_git_index(temp_worktree)
    assert wt_idx is not None
    wt_bytes = wt_idx.read_bytes()
    h1 = compute_tree_hash(temp_worktree)
    (temp_worktree / ".lcb").mkdir()
    (temp_worktree / ".lcb" / "scratch.txt").write_text("ignored\n", encoding="utf-8")
    assert compute_tree_hash(temp_worktree) == h1
    (temp_worktree / "wt_file.py").write_text("val = 42\n", encoding="utf-8")
    assert compute_tree_hash(temp_worktree) != h1
    assert wt_idx.read_bytes() == wt_bytes


def test_run_git_ignores_ambient_git_dir(temp_repo: Path, unborn_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_DIR", str(unborn_repo / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(unborn_repo))
    res = run_git(temp_repo, ["rev-parse", "--show-toplevel"], check=True)
    assert Path(res.stdout.strip()).resolve() == temp_repo

    with pytest.raises(LcbError) as exc_info:
        run_git(temp_repo, ["rev-parse", "--verify", "refs/heads/nonexistent"], check=True)
    assert exc_info.value.exit_code == EXIT_INTERNAL


@pytest.mark.parametrize(
    ("relpath", "expected"),
    [
        ("tests/unit/test_git_ops.py", True),
        ("packages/core/tests/helper.ts", True),
        ("packages/ui/__tests__/button.tsx", True),
        ("src/widget.spec.ts", True),
        ("src/widget.test.jsx", True),
        ("scripts/test_helper.py", True),
        ("pkg/foo_test.go", True),
        ("pkg/foo_test.py", True),
        ("./tests/conftest.py", True),
        ("src/app.py", False),
        ("packages/core/src/test_helper.ts", False),
        ("src/commands/test/run.ts", False),
        ("scripts/lib/git_ops.py", False),
        ("README.md", False),
        (".", False),
        ("", False),
    ],
)
def test_is_test_path(relpath: str, expected: bool) -> None:
    assert is_test_path(relpath) is expected


@pytest.mark.parametrize(
    ("relpath", "expected"),
    [
        ("test/helper.js", True),
        ("spec/models/user_spec.rb", True),
        ("src/test/java/com/acme/FooTest.java", True),
        ("services/api/src/test/kotlin/ApiTest.kt", True),
        ("lib/src/spec/parser.ts", True),
        ("packages/ui/src/components/__mocks__/api.ts", True),
        ("src/types/a.type-test.ts", True),
        # P11.U2 negative controls: `test`/`spec` below a test root, or not a directory, stay source files.
        ("src/commands/test/run.ts", False),
        ("src/main/java/com/acme/test/Foo.java", False),
        ("packages/api/test-utils/x.ts", False),
        ("app/spec/schema.ts", False),
        ("src/testing/run.ts", False),
        ("src/test", False),
        ("test.ts", False),
        ("spec", False),
        ("Test/helper.js", False),
        ("src/__mocks__", False),
        ("src/a.type-test", False),
    ],
)
def test_is_test_path_polyglot_test_roots(relpath: str, expected: bool) -> None:
    assert is_test_path(relpath) is expected


def test_realpath_in_repo_and_symlink_escape_guard(temp_repo: Path, tmp_path: Path) -> None:
    inside = realpath_in_repo(temp_repo, "src/app.py")
    assert inside == (temp_repo / "src" / "app.py").resolve()
    assert realpath_in_repo(temp_repo, "") == temp_repo

    # Symlink pointing inside repo is allowed.
    internal_link = temp_repo / "app_link.py"
    internal_link.symlink_to(temp_repo / "src" / "app.py")
    assert realpath_in_repo(temp_repo, "app_link.py") == inside

    # Path traversal outside repo is rejected with EXIT_POLICY_FAIL (3).
    with pytest.raises(LcbError) as traversal_exc:
        realpath_in_repo(temp_repo, "../outside.txt")
    assert traversal_exc.value.exit_code == EXIT_POLICY_FAIL

    # Symlink pointing outside repo is rejected.
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("secret\n", encoding="utf-8")
    escape_link = temp_repo / "escape_link.txt"
    escape_link.symlink_to(outside_file)
    with pytest.raises(LcbError) as symlink_exc:
        realpath_in_repo(temp_repo, "escape_link.txt")
    assert symlink_exc.value.exit_code == EXIT_POLICY_FAIL

    # Broken symlink pointing outside repo is rejected.
    broken_escape = temp_repo / "broken_escape.txt"
    broken_escape.symlink_to(tmp_path / "missing_outside.txt")
    with pytest.raises(LcbError) as broken_exc:
        realpath_in_repo(temp_repo, "broken_escape.txt")
    assert broken_exc.value.exit_code == EXIT_POLICY_FAIL


def test_json_emit_and_diag(capsys: pytest.CaptureFixture[str]) -> None:
    buf = io.StringIO()
    json_emit({"ok": True, "count": 2}, pretty=False, stream=buf)
    compact = buf.getvalue()
    assert compact == '{"ok":true,"count":2}\n'
    assert len(compact.splitlines()) == 1

    pretty_buf = io.StringIO()
    json_emit({"ok": True, "count": 2}, pretty=True, stream=pretty_buf)
    assert "\n  " in pretty_buf.getvalue()

    diag("diagnostic message")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "diagnostic message" in captured.err


def test_json_emit_escapes_non_ascii_on_a_stream_that_cannot_carry_it() -> None:
    """A strict-ASCII stdout (PYTHONIOENCODING=ascii:strict) must not crash mid-emit (CU-06/L174): the
    same JSON is emitted with \\uXXXX escapes instead."""
    payload = {"ok": True, "note": "checkpoint café ☕"}
    for pretty in (False, True):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="ascii", errors="strict")
        json_emit(payload, pretty=pretty, stream=stream)
        stream.flush()
        text = raw.getvalue().decode("ascii")  # pure ASCII, one JSON document, nothing half-written
        assert json.loads(text) == payload
        assert "café" not in text and "\\u00e9" in text


def test_json_emit_keeps_raw_characters_on_a_utf8_stream() -> None:
    """The default (ensure_ascii=False) semantics are unchanged: a UTF-8 stream still carries the raw
    characters, not their escapes."""
    payload = {"ok": True, "note": "checkpoint café ☕"}
    for pretty in (False, True):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="utf-8")
        json_emit(payload, pretty=pretty, stream=stream)
        stream.flush()
        assert "café ☕" in raw.getvalue().decode("utf-8")


def test_the_cli_does_not_crash_on_a_strict_ascii_stdout(tmp_path: Path, run_lcb) -> None:
    """A refusal naming a non-ASCII path exits with its own code under PYTHONIOENCODING=ascii:strict
    instead of dying mid-emit (the recorded live failure: `run status` on a checkpoint with an emoji)."""
    missing = tmp_path / "résumé"
    res = run_lcb("--repo", str(missing), "scope", "show", env={"PYTHONIOENCODING": "ascii:strict"})
    assert res.returncode == EXIT_CLI_ERROR, (res.returncode, res.stdout, res.stderr)
    out = json.loads(res.stdout)  # one JSON document of pure ASCII
    assert out["code"] == "invalid_repo_path" and out["ok"] is False, out
    assert "\\u00e9" in res.stdout and "résumé" not in res.stdout


def test_exit_code_constants() -> None:
    assert (EXIT_OK, EXIT_INTERNAL, EXIT_CLI_ERROR, EXIT_POLICY_FAIL, EXIT_STOP_FOR_HUMAN, EXIT_MISSING_BINARY) == (
        0,
        1,
        2,
        3,
        4,
        5,
    )
    assert int(ExitCode.STOP_FOR_HUMAN) == 4
    err = LcbError("bad config", EXIT_CLI_ERROR, code="bad_config")
    assert err.to_dict() == {
        "ok": False,
        "error": "bad config",
        "code": "bad_config",
        "exit_code": 2,
    }


def test_lcb_help_and_exit_codes(run_lcb, temp_repo: Path) -> None:
    help_res = run_lcb("--help")
    assert help_res.returncode == 0
    for cmd in ("triage", "scope", "verify", "guard", "ground", "worktree", "validate", "pack"):
        assert cmd in help_res.stdout
        sub_help = run_lcb(cmd, "--help")
        assert sub_help.returncode == 0

    # No subcommand -> exit 2 JSON on stdout, nothing on stderr.
    no_sub = run_lcb()
    assert no_sub.returncode == EXIT_CLI_ERROR
    assert no_sub.stderr == ""
    payload = json.loads(no_sub.stdout)
    assert payload["ok"] is False
    assert payload["exit_code"] == EXIT_CLI_ERROR
    assert len(no_sub.stdout.splitlines()) == 1

    # Unknown subcommand -> exit 2 JSON, respecting --pretty.
    bad_sub = run_lcb("--pretty", "does-not-exist")
    assert bad_sub.returncode == EXIT_CLI_ERROR
    assert "\n  " in bad_sub.stdout
    assert json.loads(bad_sub.stdout)["code"] == "cli_error"

    # Missing required option on nested subcommand -> exit 2 JSON.
    bad_wt = run_lcb("worktree", "land-check")
    assert bad_wt.returncode == EXIT_CLI_ERROR
    assert json.loads(bad_wt.stdout)["exit_code"] == EXIT_CLI_ERROR

    # Parent subcommands without action -> exit 2 JSON.
    for parent_cmd in ("worktree", "scope"):
        parent_res = run_lcb(parent_cmd)
        assert parent_res.returncode == EXIT_CLI_ERROR
        assert json.loads(parent_res.stdout)["code"] == "missing_subcommand"

    # Implemented `guard` without `.lcb/scope.json` fails closed with exit 2 (`missing_scope`).
    guard_res = run_lcb("--repo", str(temp_repo), "guard")
    assert guard_res.returncode == EXIT_CLI_ERROR
    assert json.loads(guard_res.stdout)["code"] == "missing_scope"


def test_global_repo_and_pretty_before_and_after_subcommand(temp_repo: Path) -> None:
    parser = lcb.build_parser()

    ns_before = parser.parse_args(["--repo", str(temp_repo), "--pretty", "guard"])
    assert ns_before.repo == str(temp_repo)
    assert ns_before.pretty is True

    ns_after = parser.parse_args(["guard", "--repo", str(temp_repo), "--pretty"])
    assert ns_after.repo == str(temp_repo)
    assert ns_after.pretty is True

    # Nested subcommand positions: before, between, and after.
    for argv in (
        ["--repo", str(temp_repo), "worktree", "status"],
        ["worktree", "--repo", str(temp_repo), "status"],
        ["worktree", "status", "--repo", str(temp_repo)],
    ):
        ns = parser.parse_args(argv)
        assert ns.repo == str(temp_repo)

    # `--repo` after `--` belongs to the wrapped verify command, not lcb.py.
    ns_verify = parser.parse_args(["verify", "--repo", str(temp_repo), "--", "pytest", "--repo", "/other"])
    assert ns_verify.repo == str(temp_repo)
    assert ns_verify.cmd == ["--", "pytest", "--repo", "/other"]


def test_scripts_stdlib_only_and_manifest_schemas() -> None:
    py_files = [SCRIPTS_DIR / "lcb.py", *sorted((SCRIPTS_DIR / "lib").glob("*.py"))]
    stdlib = sys.stdlib_module_names
    local_modules = {"lib"}

    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in stdlib or top in local_modules, f"Non-stdlib import {alias.name} in {path}"
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module is not None:
                    top = node.module.split(".")[0]
                    assert top in stdlib or top in local_modules, f"Non-stdlib import {node.module} in {path}"

    plugin = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
    assert plugin == {
        "name": "lcb",
        "version": "0.1.0",
        "description": "Autonomous, harness-independent large-codebase CLI sensors and skills.",
    }
    assert "$schema" not in plugin
    assert not (REPO_ROOT / "AGENTS.md").exists()
    assert not (REPO_ROOT / "GEMINI.md").exists()
    assert not (REPO_ROOT / "hooks.json").exists()

    expected_schemas = {
        "scope.schema.json",
        "verify_receipt.schema.json",
        "triage_result.schema.json",
        "guard_result.schema.json",
        "ground_result.schema.json",
        "pack_manifest.schema.json",
        "policy.schema.json",
        "goldfish_bundle.schema.json",
        "run.schema.json",
        "review_finding.schema.json",
        "release_receipt.schema.json",
        "project_spec.schema.json",
        "project_spec-v2.1.schema.json",
        "alignment_review.schema.json",
        "prove_receipt.schema.json",
        "conformance_record.schema.json",
        "adjudication.schema.json",
    }
    assert {p.name for p in SCHEMAS_DIR.glob("*.json")} == expected_schemas
    for schema_path in SCHEMAS_DIR.glob("*.json"):
        data = json.loads(schema_path.read_text(encoding="utf-8"))
        assert data["$schema"] == "https://json-schema.org/draft/2020-12/schema"


def test_git_comes_from_system_directories_not_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P1.U7: a fake `git` earlier on PATH is never run; a missing system git is `missing_binary`."""
    from lib import git_ops

    repo = tmp_path / "r"
    git_run(tmp_path, "init", "-q", str(repo))
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    marker = tmp_path / "fake-ran"
    (fake_dir / "git").write_text(f"#!/bin/sh\ntouch {marker}\nexit 128\n", encoding="utf-8")
    (fake_dir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_dir}{os.pathsep}{os.environ['PATH']}")
    assert git_ops.repo_root(repo) == repo.resolve()
    assert not marker.exists()
    monkeypatch.setattr(git_ops, "SYSTEM_BIN_PATH", str(fake_dir / "nothing-here"))
    with pytest.raises(LcbError) as exc:
        git_ops.run_git(repo, ["status"])
    assert (exc.value.code, exc.value.exit_code) == ("missing_binary", EXIT_MISSING_BINARY)


@pytest.fixture
def temp_worktree(temp_repo: Path, clean_home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Overrides the shared fixture with a worktree lcb accepts (P1.U3, see `lcb_worktree`)."""
    return lcb_worktree(monkeypatch, clean_home, temp_repo, "feature")

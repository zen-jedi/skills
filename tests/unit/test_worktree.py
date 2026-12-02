"""Unit tests for `lcb.py worktree` (create, status, land-check, and safe remove)."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import git_run, init_git_repo
from lib.git_ops import EXIT_CLI_ERROR, EXIT_OK, EXIT_POLICY_FAIL, compute_tree_hash


def test_worktree_create_positional_and_flag_and_status(run_lcb, tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "wt-repo", files={"README.md": "# hello\n", "app.py": "x = 1\n"})

    # Positional slug
    c1 = run_lcb("--repo", str(repo), "worktree", "create", "alpha")
    assert c1.returncode == EXIT_OK, c1.stdout + c1.stderr
    d1 = json.loads(c1.stdout)
    assert d1["ok"] is True
    assert d1["branch"] == "lcb/alpha"
    wt1 = Path(d1["path"])
    assert wt1 == (repo.parent / ".lcb-worktrees" / f"{repo.name}-alpha").resolve()
    assert wt1.is_dir()

    # Flag --name + explicit --path
    custom_wt = tmp_path / "custom-beta"
    c2 = run_lcb("--repo", str(repo), "worktree", "create", "--name", "beta", "--path", str(custom_wt))
    assert c2.returncode == EXIT_OK, c2.stdout + c2.stderr
    d2 = json.loads(c2.stdout)
    assert d2["branch"] == "lcb/beta"
    assert Path(d2["path"]) == custom_wt.resolve()

    # Duplicate branch or path -> exit 3
    dup_branch = run_lcb("--repo", str(repo), "worktree", "create", "alpha", "--path", str(tmp_path / "other"))
    assert dup_branch.returncode == EXIT_POLICY_FAIL
    assert json.loads(dup_branch.stdout)["code"] == "branch_exists"

    dup_path = run_lcb("--repo", str(repo), "worktree", "create", "gamma", "--path", str(custom_wt))
    assert dup_path.returncode == EXIT_POLICY_FAIL
    assert json.loads(dup_path.stdout)["code"] == "worktree_exists"

    # Conflicting positional and --name -> exit 2
    conflict = run_lcb("--repo", str(repo), "worktree", "create", "one", "--name", "two")
    assert conflict.returncode == EXIT_CLI_ERROR

    # Make one commit in wt1 and add ignored .lcb/ artifacts to verify dirty_count & ahead/behind
    (wt1 / "app.py").write_text("x = 2\n", encoding="utf-8")
    git_run(wt1, "add", "app.py")
    git_run(wt1, "commit", "-m", "feat: update app")
    (wt1 / ".lcb").mkdir()
    (wt1 / ".lcb" / "scope.json").write_text('{"lane":"wave"}\n', encoding="utf-8")

    # A worktree outside `.lcb-worktrees/` has a git dir lcb can only learn from its agent-writable .git file:
    # status fails closed while it exists (P1.U3), and works again once it is gone.
    st = run_lcb("--repo", str(repo), "worktree", "status")
    assert st.returncode == EXIT_POLICY_FAIL and json.loads(st.stdout)["code"] == "foreign_git_dir", st.stdout
    git_run(repo, "worktree", "remove", str(custom_wt))

    st = run_lcb("--repo", str(repo), "worktree", "status")
    assert st.returncode == EXIT_OK, st.stdout
    wt_list = json.loads(st.stdout)["worktrees"]
    assert len(wt_list) == 2

    main_entry = next(item for item in wt_list if item["is_main"])
    assert Path(main_entry["path"]) == repo
    alpha_entry = next(item for item in wt_list if item["branch"] == "lcb/alpha")
    assert alpha_entry["is_main"] is False
    assert alpha_entry["dirty_count"] == 0
    assert alpha_entry["ahead"] == 1
    assert alpha_entry["behind"] == 0

    # Filtered status
    st_one = run_lcb("--repo", str(repo), "worktree", "status", "--path", str(wt1))
    assert st_one.returncode == EXIT_OK
    assert len(json.loads(st_one.stdout)["worktrees"]) == 1


def test_worktree_land_check_and_safe_remove(run_lcb, tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "land-repo", files={"README.md": "# test\n", "src/mod.py": "v = 1\n"})

    # Create worktree via CLI
    c_res = run_lcb("--repo", str(repo), "worktree", "create", "refactor")
    assert c_res.returncode == EXIT_OK
    wt = Path(json.loads(c_res.stdout)["path"])

    # Cannot remove main worktree
    rm_main = run_lcb("--repo", str(repo), "worktree", "remove", "--path", str(repo))
    assert rm_main.returncode == EXIT_POLICY_FAIL
    assert json.loads(rm_main.stdout)["reasons"] == ["cannot_remove_main_worktree"]
    assert repo.is_dir()

    # Dirty worktree -> land-check & remove refuse (exit 3), keeping .lcb/ intact
    (wt / ".lcb").mkdir()
    (wt / ".lcb" / "notes.txt").write_text("keep until safe\n", encoding="utf-8")
    (wt / "src" / "mod.py").write_text("v = 2\n", encoding="utf-8")

    lc_dirty = run_lcb("--repo", str(repo), "worktree", "land-check", "--path", str(wt))
    assert lc_dirty.returncode == EXIT_POLICY_FAIL
    lc_dirty_data = json.loads(lc_dirty.stdout)
    assert lc_dirty_data["dirty_count"] == 1
    assert "dirty_worktree" in lc_dirty_data["reasons"]

    rm_dirty = run_lcb("--repo", str(repo), "worktree", "remove", "--path", str(wt))
    assert rm_dirty.returncode == EXIT_POLICY_FAIL
    assert wt.is_dir()
    assert (wt / ".lcb" / "notes.txt").is_file()

    # Commit in worktree -> unmerged -> land-check & remove refuse (exit 3)
    git_run(wt, "add", "src/mod.py")
    git_run(wt, "commit", "-m", "feat: v2")

    lc_unmerged = run_lcb("--repo", str(repo), "worktree", "land-check", "--path", str(wt), "--into", "main")
    assert lc_unmerged.returncode == EXIT_POLICY_FAIL
    lc_unmerged_data = json.loads(lc_unmerged.stdout)
    assert lc_unmerged_data["dirty_count"] == 0
    assert lc_unmerged_data["merged"] is False
    assert "unmerged_commits" in lc_unmerged_data["reasons"]

    rm_unmerged = run_lcb("--repo", str(repo), "worktree", "remove", "--path", str(wt))
    assert rm_unmerged.returncode == EXIT_POLICY_FAIL
    assert wt.is_dir()
    assert (wt / ".lcb" / "notes.txt").is_file()

    # Fast-forward merge into main, then add .lcb/scope.json without receipt -> still unverified (exit 3)
    git_run(repo, "merge", "--ff-only", "lcb/refactor")
    (wt / ".lcb" / "scope.json").write_text(
        json.dumps({
            "schema_version": "1.0",
            "allowed_paths": ["src/**"],
            "locked_test_paths": [],
            "max_nontest_files": 10,
            "lane": "direct",
            "base_ref": git_run(repo, "rev-parse", "HEAD").stdout.strip(),
            "verification_cmd": "pytest -q",
            "created_at": "2026-11-28T00:00:00Z",
            "stop_criteria_triggered": [],
            "wave_id": 1,
        }),
        encoding="utf-8",
    )

    lc_no_receipt = run_lcb("--repo", str(repo), "worktree", "land-check", "--path", str(wt))
    assert lc_no_receipt.returncode == EXIT_POLICY_FAIL
    assert json.loads(lc_no_receipt.stdout)["verify_fresh"] is False

    # Write stale receipt (wrong tree hash) -> still exit 3
    (wt / ".lcb" / "verify_receipt.json").write_text(
        json.dumps({
            "schema_version": "1.0",
            "cmd": ["pytest", "-q"],
            "exit_code": 0,
            "passed": True,
            "tree_hash": "0" * 40,
            "pre_tree_hash": "0" * 40,
            "head_sha": git_run(wt, "rev-parse", "HEAD").stdout.strip(),
            "cwd": str(wt),
            "started_at": "2026-11-28T00:00:00Z",
            "finished_at": "2026-11-28T00:00:01Z",
            "duration_ms": 10,
        }),
        encoding="utf-8",
    )
    lc_stale = run_lcb("--repo", str(repo), "worktree", "land-check", "--path", str(wt))
    assert lc_stale.returncode == EXIT_POLICY_FAIL
    assert "stale_verify_receipt" in json.loads(lc_stale.stdout)["reasons"]

    # Write fresh receipt matching compute_tree_hash(wt, exclude_lcb=True) -> land-check passes & remove cleans .lcb/
    wt_tree = compute_tree_hash(wt, exclude_lcb=True)
    (wt / ".lcb" / "verify_receipt.json").write_text(
        json.dumps({
            "schema_version": "1.0",
            "cmd": ["pytest", "-q"],
            "exit_code": 0,
            "passed": True,
            "tree_hash": wt_tree,
            "pre_tree_hash": wt_tree,
            "head_sha": git_run(wt, "rev-parse", "HEAD").stdout.strip(),
            "cwd": str(wt),
            "started_at": "2026-11-28T00:00:00Z",
            "finished_at": "2026-11-28T00:00:01Z",
            "duration_ms": 10,
        }),
        encoding="utf-8",
    )

    lc_pass = run_lcb("--repo", str(repo), "worktree", "land-check", "--path", str(wt))
    assert lc_pass.returncode == EXIT_OK, lc_pass.stdout
    assert json.loads(lc_pass.stdout)["ok"] is True

    rm_pass = run_lcb("--repo", str(repo), "worktree", "remove", "--path", str(wt))
    assert rm_pass.returncode == EXIT_OK, rm_pass.stdout
    rm_data = json.loads(rm_pass.stdout)
    assert rm_data["removed"] is True
    assert rm_data["lcb_cleaned"] is True
    assert not wt.exists()

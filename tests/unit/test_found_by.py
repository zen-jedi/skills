"""Count `Found-by` trailers on real Git history: merged branches, bad values and ranges."""

import re
import subprocess
import sys

from ci import found_by

from conftest import REPO_ROOT, git_run, init_git_repo

SCRIPT = REPO_ROOT / "scripts/ci/found_by.py"


def commit(repo, subject, *trailers):
    message = subject + ("\n\n" + "\n".join(trailers) if trailers else "")
    git_run(repo, "commit", "--allow-empty", "-m", message)
    return git_run(repo, "rev-parse", "HEAD").stdout.strip()


def report(repo, *args):
    run = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--rev", "main", *args],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 0, (run.stdout, run.stderr)
    return run.stdout


def history(tmp_path):
    """Four units: the seed, a direct fix, a merged branch of six commits and a late direct fix."""
    repo = init_git_repo(tmp_path / "repo")
    direct = commit(repo, "fix: direct", "Found-by: tests")
    git_run(repo, "switch", "-c", "wave")
    commit(repo, "fix(guard): first", "Found-by: review")
    missing = commit(repo, "fix(guard)!: second")
    commit(repo, "feat: not a fix", "Found-by: review")
    commit(repo, "docs: fix a typo")
    commit(repo, 'Revert "feat: not a fix"', "Found-By: Review", "Co-Authored-By: A <a@example.com>")
    unknown = commit(repo, "hotfix: third", "Found-by: reviewer")
    twice = commit(repo, "revert(scope): fourth", "Found-by: ci", "Found-by: tests")
    git_run(repo, "switch", "main")
    git_run(repo, "merge", "--no-ff", "-m", "Merge pull request #1 from x/wave", "wave")
    commit(repo, "fix: late", "Found-by: author")
    return repo, direct, missing, unknown, twice


def test_fix_commits_inside_merged_branches_are_counted_by_value(tmp_path):
    repo, _, missing, unknown, twice = history(tmp_path)
    out = report(repo, "--list")
    assert "range: main, 4 units on the first-parent chain" in out
    assert "fix commits: 7\n" in out
    assert "with Found-by: 4 (57.1%)" in out
    counts = dict(re.findall(r"^  (\w+) +(\d+) \(", out, re.MULTILINE))
    assert counts == {value: "0" for value in found_by.VALUES} | {"tests": "1", "review": "2", "author": "1"}
    assert "invalid value: 2 (28.6%)" in out and "no trailer: 1 (14.3%)" in out
    listed = [line.split(" ", 2) for line in out.splitlines() if re.match(r"[0-9a-f]{12} ", line)]
    assert listed == [
        [missing[:12], "missing", "fix(guard)!: second"],
        [unknown[:12], "invalid", "hotfix: third"],
        [twice[:12], "invalid", "revert(scope): fourth"],
    ]


def test_since_and_first_select_the_fixes_that_reached_the_branch_later(tmp_path):
    repo, direct, *_ = history(tmp_path)
    later = report(repo, "--since", direct)
    assert f"range: {direct}..main, 2 units on the first-parent chain" in later
    assert "fix commits: 6\n" in later and "with Found-by: 3 (50.0%)" in later
    first_two = report(repo, "--since", direct, "--first", "2")
    assert "fix commits: 2\n" in first_two and "with Found-by: 1 (50.0%)" in first_two
    assert "no trailer: 1 (50.0%)" in first_two


def test_a_range_without_fix_commits_reports_zero(tmp_path):
    repo = init_git_repo(tmp_path / "repo")
    out = report(repo)
    assert "fix commits: 0\n" in out and "with Found-by: 0 (0.0%)" in out


def test_an_unknown_revision_fails_with_the_git_reason(tmp_path):
    repo = init_git_repo(tmp_path / "repo")
    run = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--rev", "no-such-branch"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 1 and run.stdout == "" and "git log failed" in run.stderr


def test_the_reference_lists_the_values_the_script_counts():
    text = (REPO_ROOT / "docs/found-by.md").read_text(encoding="utf-8")
    assert re.findall(r"^\| `([a-z]+)` \|", text, re.MULTILINE) == list(found_by.VALUES)

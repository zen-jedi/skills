"""A review may only use evidence from the requested clean checkout."""

import json

import pytest

from conftest import git_run, init_git_repo


@pytest.fixture
def review_repo(tmp_path):
    repo = init_git_repo(
        tmp_path / "release",
        files={
            "rate.py": "def cost(): return 8\n",
            "tests/test_rate.py": "import pytest\ndef test_rate(): pytest.skip('external')\n",
        },
    )
    return repo, git_run(repo, "rev-parse", "HEAD").stdout.strip()


def test_pinned_ground_returns_the_checked_revision_without_writing_index(review_repo, run_lcb):
    repo, sha = review_repo
    index = repo / ".git/index"
    before = index.read_bytes()
    result = run_lcb("ground", "--assumptions", "--citations", "rate.py:1", "--review-sha", sha, cwd=repo)
    assert result.returncode == 0, result.stdout
    data = json.loads(result.stdout)
    assert data["review_sha"] == sha
    assert data["citations"][0]["exists"]
    assert data["assumption_footprint"]["counts"]["skip"] == 1
    assert index.read_bytes() == before


@pytest.mark.parametrize("change", ["staged", "worktree", "untracked", "other_commit"])
def test_wrong_snapshot_supplies_no_review_evidence(review_repo, run_lcb, change):
    repo, sha = review_repo
    if change == "untracked":
        (repo / "tests/test_extra.py").write_text("def test_more(): pass\n")
        git_run(repo, "config", "status.showUntrackedFiles", "no")
    else:
        (repo / "tests/test_rate.py").write_text("def test_rate(): pass\n")
        if change == "staged":
            git_run(repo, "add", "tests/test_rate.py")
        if change == "other_commit":
            git_run(repo, "commit", "-qam", "next release")
    index = repo / ".git/index"
    before = index.read_bytes()
    for args in (["--assumptions"], ["--citations", "rate.py:1"]):
        result = run_lcb("ground", *args, "--review-sha", sha, cwd=repo)
        assert result.returncode == 3, result.stdout
        data = json.loads(result.stdout)
        assert data["code"] == "review_snapshot_mismatch"
        assert not {"assumption_footprint", "citations", "review_sha"}.intersection(data)
    assert index.read_bytes() == before
    # Ordinary work-in-progress scans keep their previous contract.
    local = run_lcb("ground", "--assumptions", cwd=repo)
    assert local.returncode == 0
    assert "review_sha" not in json.loads(local.stdout)


@pytest.mark.parametrize("bad", ["HEAD", "abcd", ""])
def test_review_requires_a_pinned_object_id(review_repo, run_lcb, bad):
    repo, _ = review_repo
    result = run_lcb("ground", "--assumptions", "--review-sha", bad, cwd=repo)
    assert result.returncode == 2
    assert json.loads(result.stdout)["code"] == "invalid_review_sha"


def test_change_during_scan_discards_results(review_repo, monkeypatch, capsys):
    from argparse import Namespace

    from lib import assumptions, ground
    from lib.git_ops import LcbError

    repo, sha = review_repo
    scan = assumptions.scan_assumptions

    def concurrent_edit(root, paths):
        result = scan(root, paths)
        (repo / "rate.py").write_text("def cost(): return 9\n")
        return result

    monkeypatch.setattr(assumptions, "scan_assumptions", concurrent_edit)
    with pytest.raises(LcbError) as failure:
        ground.handle_ground(Namespace(repo=str(repo), review_sha=sha, assumptions=[]))
    assert failure.value.code == "review_snapshot_mismatch"
    assert not capsys.readouterr().out


@pytest.mark.parametrize("case", ["ignored_citation", "ignored_test", "assume_unchanged"])
def test_git_clean_alone_does_not_make_local_files_review_evidence(review_repo, run_lcb, case):
    repo, sha = review_repo
    if case == "assume_unchanged":
        git_run(repo, "update-index", "--assume-unchanged", "rate.py")
        (repo / "rate.py").write_text("def cost(): return 99\n")
        args = ["--citations", "rate.py:1"]
    else:
        (repo / ".git/info/exclude").write_text("/test_local.py\n")
        (repo / "test_local.py").write_text("import pytest\ndef test_local(): pytest.skip('private')\n")
        args = ["--citations", "test_local.py:1"] if case == "ignored_citation" else ["--assumptions", "test_local.py"]
    assert not git_run(repo, "status", "--porcelain").stdout
    result = run_lcb("ground", *args, "--review-sha", sha, cwd=repo)
    data = json.loads(result.stdout)
    assert (result.returncode, data["code"]) == (3, "review_snapshot_mismatch")
    assert not {"assumption_footprint", "citations", "review_sha"}.intersection(data)
    assert run_lcb("ground", *args, cwd=repo).returncode == 0


def test_missing_line_keeps_a_pinned_negative_result(review_repo, run_lcb):
    repo, sha = review_repo
    result = run_lcb("ground", "--review-sha", sha.upper(), "--citations", "rate.py:99", cwd=repo)
    data = json.loads(result.stdout)
    assert (result.returncode, data["review_sha"]) == (3, sha)
    assert data["citations"][0]["exists"] is False


def test_directory_citation_requires_tracked_contents(review_repo, run_lcb):
    repo, sha = review_repo
    (repo / "empty").mkdir()
    for path, expected in (("tests", 0), ("empty", 3)):
        result = run_lcb("ground", "--review-sha", sha, "--citations", path, cwd=repo)
        assert result.returncode == expected, result.stdout
        assert ("review_sha" in json.loads(result.stdout)) == (expected == 0)

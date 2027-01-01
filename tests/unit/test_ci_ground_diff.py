"""Exercise the shipped drift gate on real Git snapshots, including a bad control."""

import json
import subprocess
import sys

import yaml

from conftest import REPO_ROOT, git_run, init_git_repo

CHECK = REPO_ROOT / "scripts/ci/check_ground_diff.py"


def test_ci_uses_the_ground_diff_gate():
    ci = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())
    step = next(step for step in ci["jobs"]["check"]["steps"] if step.get("name") == "Ground docs and links")
    assert 'python scripts/ci/check_ground_diff.py --diff "$RANGE" --check-links' in step["run"]
    assert "ground --check-links --diff HEAD..HEAD --docs README.md CLAUDE.md SUPPORT.md" in step["run"]
    assert not step.get("continue-on-error")


def test_broken_links_fail_the_gate_and_missing_mentions_do_not(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={"docs/FOLLOWUPS.md": "Log", "pkg/x.py": "def ok(): pass"})
    (repo / "docs/FOLLOWUPS.md").write_text("[pkg/x.py:missing] `pkg/gone.json` [bad](missing.md)\n")
    run = subprocess.run(
        [sys.executable, str(CHECK), "--diff", "HEAD", "--check-links"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 3, (run.stdout, run.stderr)
    report = json.loads(run.stdout)
    assert report["bad_drift"] == []
    assert [(x["source_file"], x["reason"]) for x in report["bad_links"]] == [("docs/FOLLOWUPS.md", "missing_target")]


def test_removed_test_helper_does_not_match_a_word_but_removed_code_does(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={
        "README.md": "Use `run` and `price`.\n", "tests/test_x.py": "def run(): pass\n", "pkg/x.py": "def price(): pass\n",
    })

    def check():
        git_run(repo, "add", "-A")
        call = subprocess.run(
            [sys.executable, str(CHECK), "--diff", "HEAD", "--docs", "README.md", "--check-links"],
            cwd=repo, capture_output=True, text=True, timeout=60,
        )
        return call.returncode, [m["mention"] for m in json.loads(call.stdout)["bad_drift"]]

    (repo / "tests/test_x.py").write_text("def other(): pass\n")
    assert check() == (0, [])
    (repo / "pkg/x.py").write_text("def cost(): pass\n")
    assert check() == (3, ["price"])

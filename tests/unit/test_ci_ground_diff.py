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


def test_existing_mentions_cannot_pay_for_a_different_missing_path(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={
        "README.md": "`pkg/old.json`\n`pkg/old.json`\n`pkg/other.json`\n", "pkg/file.json": "{}",
    })
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()

    def check(expected):
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-m", "doc change")
        run = subprocess.run(
            [sys.executable, str(CHECK), "--diff", base + "..HEAD", "--check-links"],
            cwd=repo, capture_output=True, text=True, timeout=60,
        )
        assert run.returncode == expected, (run.stdout, run.stderr)
        result = json.loads(run.stdout)
        assert result["ok"] == (expected == 0)
        return result

    readme = repo / "README.md"
    readme.write_text("Moved down\n`pkg/old.json`\n`pkg/other.json`\n")
    assert check(0)["inherited_missing"] == 2
    readme.write_text("`pkg/new.json`\n`pkg/other.json`\n`pkg/other.json`\n")
    (repo / "pkg/README.md").write_text("`pkg/old.json`\n")
    bad = check(3)
    assert bad["inherited_missing"] == 1
    assert {(m["doc"], m["mention"]) for m in bad["bad_drift"]} == {
        ("README.md", "pkg/new.json"), ("README.md", "pkg/other.json"), ("pkg/README.md", "pkg/old.json"),
    }
    readme.write_text("[bad](missing.md) [pkg/missing.py:name]\n")
    assert check(3)["bad_links"][0]["reason"] == "missing_target"
    readme.write_text("`pkg/file.json`\n")
    (repo / "pkg/README.md").unlink()
    assert check(0)["inherited_missing"] == 0


def test_followups_cannot_hide_broken_symbols_or_links(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={"docs/FOLLOWUPS.md": "Log", "pkg/x.py": "def ok(): pass"})
    (repo / "docs/FOLLOWUPS.md").write_text("[pkg/x.py:missing] [bad](missing.md)\n")
    run = subprocess.run(
        [sys.executable, str(CHECK), "--diff", "HEAD", "--check-links"],
        cwd=repo, capture_output=True, text=True, timeout=60,
    )
    assert run.returncode == 3, (run.stdout, run.stderr)
    report = json.loads(run.stdout)
    assert {item["reason"] for item in report["bad_drift"]} == {"symbol_not_found", "missing_target"}
    assert report["bad_links"][0]["source_file"] == "docs/FOLLOWUPS.md"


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

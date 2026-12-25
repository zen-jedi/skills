"""Bounded displays keep the original evidence and decision, including nonzero outcomes."""

import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import SCRIPTS_DIR, git_run, init_git_repo

sys.path.insert(0, str(SCRIPTS_DIR))

import lcb  # noqa: E402
from lib import review_output, triage  # noqa: E402


def _check(stdout, dest, expected, rc):
    saved = dest.read_bytes()
    assert saved == expected
    assert len(stdout.encode()) <= 50_000
    summary = json.loads(stdout)
    assert summary["ok"] is (rc == 0)
    assert summary["exit_code"] == rc
    assert summary["full_json"] == {
        "path": str(dest), "bytes": len(saved), "sha256": hashlib.sha256(saved).hexdigest(),
    }
    return summary, json.loads(saved)


@pytest.mark.parametrize("failed", [False, True])
def test_assumptions_with_review_pin_and_other_ground_checks(tmp_path, run_lcb, failed):
    repo = init_git_repo(tmp_path / "repo", files={
        "test_é.py": "import pytest\n" + "pytest.skip('later')\n" * 12,
        "broken.py": "def (\n", "README.md": "# Heading\n",
    })
    sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    args = ["ground", "--assumptions", "test_é.py", "broken.py", "README.md", "--review-sha", sha,
            "--diff", "HEAD", "--check-links", "--citations", "missing.py" if failed else "README.md"]
    if failed:
        args.append("--pretty")
    dest = tmp_path / "отчёт.json"
    normal = run_lcb(*args, cwd=repo)
    result = run_lcb(*args, "--compact", str(dest), cwd=repo)
    rc = 3 if failed else 0
    assert normal.returncode == result.returncode == rc, result.stdout
    brief, full = _check(result.stdout, dest, normal.stdout.encode(), rc)
    assert brief["format"] == "ground-summary-v1" and brief["review_sha"] == sha
    footprint = brief["assumption_footprint"]
    assert footprint["scanned_files"] == 1 and footprint["not_scanned"] == 2
    assert footprint["not_scanned_reasons"] == {"not_python": 1, "syntax_error": 1}
    assert footprint["counts"] == full["assumption_footprint"]["counts"]
    assert footprint["total"] == footprint["counts"]["skip"] == 12
    assert footprint["examples"] == {"items": full["assumption_footprint"]["occurrences"][:5], "omitted": 7}
    assert "occurrences" not in footprint and brief["diff_drift"]["base_sha"] == sha
    assert brief["tsc_checked"] is False and brief["tsc_ok"] is None
    assert brief["counts"]["citations"] == 1
    assert brief["error_kinds"] == ({"citation": 1} if failed else {})
    assert brief["errors"]["items"] == full["errors"]
    assert git_run(repo, "status", "--porcelain").stdout == ""


@pytest.mark.parametrize("stop", [None, "pre_pmf", "missing_oracle"])
def test_triage_fixed_clock_preserves_exact_json_and_stop(tmp_path, temp_repo, clean_home, monkeypatch, capsys, stop):
    monkeypatch.setenv("HOME", str(clean_home))
    monkeypatch.setattr(triage, "_utc_now_iso", lambda: "2026-01-02T03:04:05Z")
    args = ["--repo", str(temp_repo), "triage", "--targets", "src/app.py", "--dry-run", "--max-nontest-files", "11"]
    if stop != "missing_oracle":
        args += ["--verification-cmd", "python -m pytest"]
    if stop == "pre_pmf":
        args += ["--pre-pmf", "--pretty"]
    dest = tmp_path / "triage.json"
    rc = 4 if stop else 0
    assert lcb.main(args) == rc
    normal = capsys.readouterr().out
    assert lcb.main([*args, "--compact", str(dest)]) == rc
    brief, full = _check(capsys.readouterr().out, dest, normal.encode(), rc)
    assert brief["format"] == "triage-summary-v1" and brief["dry_run"] is True
    for key in ("base_ref", "lane", "plan_required", "door_kind", "stop_criteria_triggered"):
        assert brief[key] == full[key]
    assert brief["created_at"] == full["scope"]["created_at"] == "2026-01-02T03:04:05Z"
    assert brief["scope_path"] is None and "scope" not in brief and "discovered_tests" not in brief
    assert brief["counts"]["allowed_paths"] == len(full["scope"]["allowed_paths"])
    assert brief["counts"]["discovered_tests"] == len(full["discovered_tests"])
    assert brief["warnings"]["items"] == full["warnings"] and full["warnings"]
    assert brief["targets"]["items"] == full["targets"]
    assert brief["approved"] is False
    if stop:
        assert brief["lane"] == "stop_for_human" and stop in brief["stop_criteria_triggered"]
        assert brief["approval_request"] == full["approval_request"]
        assert brief["next_steps"]["items"] == full["next_steps"]
    else:
        assert "approval_request" not in brief
        assert brief["next_steps"]["omitted"] == len(full["next_steps"]) - 1
    assert not (temp_repo / ".lcb").exists() and not (temp_repo / ".git/lcb").exists()


@pytest.mark.parametrize("args", [("ground", "--check-links"), ("triage", "--targets", "src/app.py")])
def test_invalid_compact_mode_rejected_before_any_write(temp_repo, tmp_path, run_lcb, args):
    dest = tmp_path / "report.json"
    result = run_lcb(*args, "--compact", str(dest), cwd=temp_repo)
    assert result.returncode == 2 and json.loads(result.stdout)["code"] == "cli_error"
    assert not dest.exists() and not (temp_repo / ".lcb").exists() and not (temp_repo / ".git/lcb").exists()


@pytest.mark.parametrize("args", [("ground", "--assumptions"), ("triage", "--targets", "src/app.py", "--dry-run")])
def test_output_is_new_external_file_only(temp_repo, tmp_path, run_lcb, args):
    old = tmp_path / "old"
    old.write_bytes(b"original")
    for dest in (old, temp_repo / "report.json"):
        proc = run_lcb(*args, "--compact", str(dest), cwd=temp_repo)
        assert proc.returncode == 2 and json.loads(proc.stdout)["code"] == "invalid_snapshot_output"
    assert old.read_bytes() == b"original" and not (temp_repo / "report.json").exists()
    assert not (temp_repo / ".lcb").exists()


def test_review_pin_failure_never_publishes(temp_repo, tmp_path, run_lcb):
    sha = git_run(temp_repo, "rev-parse", "HEAD").stdout.strip()
    (temp_repo / "src/app.py").write_text("# dirty\n")
    dest = tmp_path / "report.json"
    result = run_lcb("ground", "--assumptions", "--review-sha", sha, "--compact", str(dest), cwd=temp_repo)
    assert result.returncode != 0 and json.loads(result.stdout)["code"] == "review_snapshot_mismatch"
    assert not dest.exists()


def test_unbounded_error_and_diagnostic_lists_are_summarized(temp_repo, tmp_path, capsys):
    huge = "\x01😃" * 5000
    report = dict(
        ok=False, errors=[{"kind": "docs", "patterns": [huge]}] * 10,
        assumption_footprint=dict(counts={"skip": 1}, total=1, scanned_files=[huge], not_scanned=[],
                                  occurrences=[{"category": "skip", "path": huge}]),
        citations=[], links=[], diff_drift=None, tsc_checked=True, tsc_ok=False,
        tsc_projects=[huge], tsc_diagnostics=[huge] * 10,
    )
    dest = tmp_path / "report.json"
    args = lcb.build_parser().parse_args(["ground", "--assumptions", "--compact", str(dest), "--pretty"])
    review_output.emit_report(temp_repo, args, report, review_output.ground_summary)
    brief, full = _check(capsys.readouterr().out, dest, (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode(), 3)
    assert full == report and brief["errors"] == {"items": [], "omitted": 10}
    assert brief["error_kinds"] == {"docs": 10} and brief["counts"]["tsc_diagnostics"] == 10
    assert brief["tsc_checked"] is True and brief["tsc_ok"] is False
    assert brief["assumption_footprint"]["examples"]["omitted"] == 1


def test_compact_embedded_cli_leaves_no_python_caches(temp_repo, tmp_path, clean_home):
    tools = temp_repo / "tools"
    shutil.copytree(SCRIPTS_DIR, tools, ignore=shutil.ignore_patterns("__pycache__"))
    env = dict(os.environ, HOME=str(clean_home))
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    dest = tmp_path / "ground.json"
    proc = subprocess.run(
        [sys.executable, str(tools / "lcb.py"), "ground", "--assumptions", "src/app.py", f"--compact={dest}"],
        cwd=temp_repo, env=env, capture_output=True,
    )
    assert proc.returncode == 0 and dest.exists(), proc.stdout
    assert not list(tools.rglob("__pycache__"))


def test_triage_dry_run_loads_only_its_command_tree(tmp_path, temp_repo, clean_home):
    dest = tmp_path / "triage.json"
    probe = """
import sys
import lcb
rc = lcb.main(sys.argv[1:])
unrelated = {"lib.guard", "lib.goldfish", "lib.pack", "lib.review", "lib.project_commands"}
assert not unrelated.intersection(sys.modules), sorted(unrelated.intersection(sys.modules))
raise SystemExit(rc)
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", probe, "--repo", str(temp_repo), "triage",
         "--targets", "src/app.py", "--dry-run", "--pretty", "--compact", str(dest),
         "--verification-cmd", "python -m pytest"],
        cwd=SCRIPTS_DIR, env={**os.environ, "HOME": str(clean_home)}, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["full_json"]["bytes"] == dest.stat().st_size
    assert json.loads(dest.read_bytes())["dry_run"] is True


@pytest.mark.parametrize("argv", [
    ["triage", "--help"],
    ["--pretty", "--repo=.", "triage", "--help"],
    ["--repo", "triage", "--pretty", "triage", "--help"],
    ["--help", "triage"],
    ["--repo", "triage", "guard", "--help"],
    ["--repo=triage", "review", "--help"],
    ["verify", "--help", "--", "triage"],
])
def test_triage_dispatch_preserves_help_even_when_triage_is_an_argument(argv, capsys):
    with pytest.raises(SystemExit) as full:
        lcb.build_parser().parse_args(argv)
    expected = capsys.readouterr()
    with pytest.raises(SystemExit) as selected:
        lcb.main(argv)
    assert selected.value.code == full.value.code == 0
    assert capsys.readouterr() == expected

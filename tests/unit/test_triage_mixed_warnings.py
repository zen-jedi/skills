"""Explanations are display-only. A stop still binds the same scope and approval."""

import json

from conftest import git_run
from lib.approval import scope_request_id

MIXED = "mixed_tidy_and_fix"


def triage(repo, run_lcb, *, mixed=False, dirty=False):
    result = run_lcb(
        "--repo",
        str(repo),
        "triage",
        "--targets",
        "src/app.py",
        "--verification-cmd",
        "pytest",
        "--states-count",
        "4",
        "--dry-run",
        "--intent",
        "mixed" if mixed else "fix",
    )
    data = json.loads(result.stdout)
    stop = mixed or dirty
    assert result.returncode == data["exit_code"] == (4 if stop else 0)
    assert data["stop_criteria_triggered"].count(MIXED) == int(stop)
    assert data["scope"]["stop_criteria_triggered"] == data["stop_criteria_triggered"]
    assert data["lane"] == data["scope"]["lane"] == ("stop_for_human" if stop else "direct")
    if stop:
        assert data["approval_request"]["id"] == scope_request_id(data["scope"])
    notices = [w for w in data["warnings"] if MIXED in w]
    assert len(notices) == int(mixed) + int(dirty)
    assert sum("--intent mixed" in w for w in notices) == int(mixed)
    assert sum("dirty" in w for w in notices) == int(dirty)
    return data, next((w for w in notices if "dirty" in w), "")


def decision(data):
    return {k: v for k, v in data["scope"].items() if k != "created_at"}, data.get("approval_request")


def test_clean_explicit_dirty_both_and_restored(temp_repo, run_lcb):
    (temp_repo / ".lcb").mkdir()
    (temp_repo / ".lcb/notes").write_text("private")
    clean, _ = triage(temp_repo, run_lcb)
    explicit, _ = triage(temp_repo, run_lcb, mixed=True)
    for name in ("z.log", "a.log"):
        (temp_repo / name).write_text("NEVER_PRINT_CONTENTS")
    dirty, warning = triage(temp_repo, run_lcb, dirty=True)
    both, second = triage(temp_repo, run_lcb, mixed=True, dirty=True)
    assert warning == second and "2 dirty paths" in warning
    assert warning.index('"a.log"') < warning.index('"z.log"')
    assert "NEVER_PRINT_CONTENTS" not in warning and "notes" not in warning
    # As before, adding the logs changes the hotspot percentile in this small fixture.
    assert explicit["stop_criteria_triggered"] == ["non_hotspot", MIXED]
    assert dirty["stop_criteria_triggered"] == [MIXED]
    assert decision(dirty) == decision(both)
    assert explicit["approval_request"]["id"] != dirty["approval_request"]["id"]
    for name in ("z.log", "a.log"):
        (temp_repo / name).unlink()
    restored, _ = triage(temp_repo, run_lcb)
    assert decision(clean) == decision(restored)


def test_rename_keeps_both_names_and_escapes_terminal_controls(temp_repo, run_lcb):
    name = ' weird"\\line\n\u202e\x1b[31m '
    git_run(temp_repo, "mv", "README.md", name)
    _, warning = triage(temp_repo, run_lcb, dirty=True)
    assert "2 dirty paths" in warning and '"README.md"' in warning and json.dumps(name) in warning
    assert warning.isascii() and warning.isprintable()


def test_path_sample_and_each_rendered_name_are_bounded(temp_repo, run_lcb):
    for i in range(12):
        (temp_repo / (f"{i:02d}_" + "漢" * 72)).write_text("private")
    _, warning = triage(temp_repo, run_lcb, dirty=True)
    assert "12 dirty paths" in warning and "7 more" in warning
    assert all(f'"{i:02d}_' in warning for i in range(5))
    assert '"05_' not in warning and "..." in warning and len(warning) < 750

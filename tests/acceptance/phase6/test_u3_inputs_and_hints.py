"""P6.U3: commands that leave the sandbox read their inputs safely and name themselves. See docs/specs/phase-6.md.

The `journal_denied` namespace cases skip, with a reason, only where `unshare -rm` cannot run.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path

import p6_helpers as h
import pytest

from lib import sandbox

LIMIT = 1 << 20


def _run_lcb(cwd: Path, *argv: str, timeout: float = 20) -> subprocess.CompletedProcess[str] | None:
    """lcb with bubblewrap hidden (as `p6_helpers.project_cli`); None when it did not finish (it blocked)."""
    bins = cwd / "git-only-bin"
    bins.mkdir(exist_ok=True)
    if not (bins / "git").exists():
        (bins / "git").symlink_to("/usr/bin/git" if os.path.exists("/usr/bin/git") else "/bin/git")
    (cwd / "home").mkdir(exist_ok=True)
    driver = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import lcb; from lib import git_ops; "
              "git_ops.SYSTEM_BIN_PATH = sys.argv.pop(1); sys.exit(lcb.main(sys.argv[1:]))")
    try:
        return subprocess.run([h.PY, "-B", "-c", driver, str(h.LCB.parent), str(bins), *argv], cwd=cwd,
                              env=h.clean_env(cwd / "home"), capture_output=True, text=True, timeout=timeout,
                              check=False)
    except subprocess.TimeoutExpired:
        return None


def _argument_files(tmp_path: Path, valid: bytes, padded: bytes, marker: str) -> dict[str, Path]:
    """Every kind of argument file lcb must refuse, each holding `marker` where it holds anything."""
    d = tmp_path / "inputs"
    d.mkdir()
    real = d / "real.json"
    real.write_bytes(valid)
    twin = d / "twin.json"
    twin.write_bytes(valid)
    cases = {
        "oversized": d / "big.json",
        "symlink": d / "link.json",
        "fifo": d / "plan.fifo",
        "device": Path(os.devnull),
        "directory": d / "plan.d",
        "hard link": d / "hardlink.json",
        "not UTF-8": d / "latin.json",
        "not JSON": d / "secret.txt",
    }
    cases["oversized"].write_bytes(padded + b" ")
    assert cases["oversized"].stat().st_size == LIMIT + 1
    cases["symlink"].symlink_to(real)
    os.mkfifo(cases["fifo"])
    cases["directory"].mkdir()
    os.link(twin, cases["hard link"])
    cases["not UTF-8"].write_bytes(marker.encode() + b"\xfe\n")
    cases["not JSON"].write_text(f"{marker}\n", encoding="utf-8")
    return cases


def _assert_refused(proc: subprocess.CompletedProcess[str] | None, name: str, path: Path, code: str,
                    marker: str) -> None:
    assert proc is not None, f"{name}: lcb blocked on the file"
    assert proc.returncode == 2, (name, proc.stdout, proc.stderr)
    out = json.loads(proc.stdout)
    assert out["code"] == code, (name, out)
    assert str(path) in out["error"], f"{name}: the error does not name the path: {out['error']}"
    assert marker not in proc.stdout + proc.stderr, f"{name}: the error echoes the file"
    assert "0xfe" not in proc.stdout + proc.stderr and "\\xfe" not in proc.stdout, f"{name}: a byte is echoed"
    assert "Traceback" not in proc.stderr, (name, proc.stderr)


# Argument files: `project ... --brief`.


@pytest.mark.parametrize("command", ["init", "check", "accept", "build"])
def test_project_reads_only_a_regular_brief_of_at_most_1_mib(tmp_path: Path, command: str) -> None:
    project = None if command == "init" else h.make_project(tmp_path)[0]
    marker = f"SECRET-{uuid.uuid4().hex}"
    valid = json.dumps({"profile": "records-cli-v1", "goal": f"{marker} records"}).encode()
    padded = valid[:-2] + b" " * (LIMIT - len(valid)) + valid[-2:]
    cases = _argument_files(tmp_path, valid, padded, marker)

    for i, (name, path) in enumerate(cases.items()):
        target = tmp_path / f"new-{i}" if project is None else project
        tail = ["--server", "http://127.0.0.1:9", "--wait-seconds", "1"] if command == "build" else []
        proc = _run_lcb(tmp_path, "--repo", str(target), "project", command, "--brief", str(path), *tail)
        _assert_refused(proc, name, path, "invalid_project_brief", marker)
        if project is None:
            assert not target.exists(), f"{name}: the project directory is not created"
        else:
            assert h.git(project, "for-each-ref", "refs/worktree/lcb-runs").stdout == "", name


def test_brief_validation_errors_keep_naming_the_conflicting_requirement(tmp_path: Path) -> None:
    brief = tmp_path / "owner.json"
    brief.write_text(json.dumps({"profile": "records-cli-v1",
                                 "mandatory": [{"id": "duplicate_id", "value": "Overwrite the first value."}]}),
                     encoding="utf-8")
    rc, out = h.project_cli(tmp_path / "new", "init", "--brief", str(brief))
    assert rc == 4 and out["code"] == "conflicting_requirement", out
    assert "duplicate_id" in out["error"] and "Overwrite" in out["error"], out


# Hints.


def test_backticked_project_and_review_commands_get_the_full_prefix(tmp_path: Path, monkeypatch) -> None:
    repo = h.make_repo(tmp_path)
    monkeypatch.setattr(sandbox, "_hint_root", repo)
    p = h.prefix(repo)
    text = sandbox.name_lcb_commands(
        "Next: `project build --id x`, then `project check --ref HEAD` and `review check`; or `lcb.py project accept`.")
    assert text == (f"Next: `{p} project build --id x`, then `{p} project check --ref HEAD` and `{p} review check`; "
                    f"or `{p} project accept`.")


# `journal_denied`: the sandbox's deny, not a lost race.


_BUILD_DRIVER = """
import sys
sys.path.insert(0, sys.argv.pop(1))
import lcb
from lib import build
build.baseline = lambda root, sha, spec: {"sha": sha, "public": {}, "first_failure": "persist_sorted",
                                          "reason": "behavior_mismatch"}
sys.exit(lcb.main(sys.argv[1:]))
"""


def test_a_sandboxed_project_build_is_journal_denied_and_says_it_runs_from_a_host_shell(tmp_path: Path) -> None:
    """Its red baseline needs bubblewrap, which the namespace does not nest; it is stubbed: only the journal write
    matters here."""
    h.needs_namespaces(tmp_path)
    project, _sha = h.make_project(tmp_path)
    rc, out = h.profile(project)
    assert rc == 0, out
    proc = h.in_sandbox(h.denied_paths(project, out), h.PY, "-B", "-c", _BUILD_DRIVER, str(h.LCB.parent),
                        "--repo", str(project), "project", "build", "--server", "http://127.0.0.1:9",
                        "--wait-seconds", "120", cwd=project, env=h.clean_env(tmp_path / "home"))
    res = h.parse(proc)
    assert proc.returncode == 3 and res.get("code") == "journal_denied", res
    assert "host shell" in res["error"] and f"{h.prefix(project)} " in res["error"], res["error"]
    assert h.git(project, "for-each-ref", "refs/worktree/lcb-runs").stdout == ""


def test_a_journal_directory_lcb_cannot_write_is_journal_denied(tmp_path: Path) -> None:
    """EACCES, as on a host where the directory is not writable (the test runs as a user without CAP_DAC_OVERRIDE)."""
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    h.start_run(repo, tmp_path)
    runs = h.git_dir(repo) / "refs" / "worktree" / "lcb-runs"
    before = h.rev(repo, h.JOURNAL)
    runs.chmod(0o555)
    try:
        probe = runs / "probe"
        with pytest.raises(PermissionError):
            probe.touch()  # the precondition: this user cannot write there
        rc, res = h.journal(repo, "claim")
    finally:
        runs.chmod(0o755)
    assert rc == 3 and res.get("code") == "journal_denied", res
    assert "outside the sandbox" in res["error"], res["error"]
    assert h.rev(repo, h.JOURNAL) == before

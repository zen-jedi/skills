"""P13.U17 (FOLLOWUPS line ~338): the interpreter probe runs without the crash-hook variables.

`interpreter_check._check_probe` starts the probed `python3` with the caller's environment, so
`LCB_CRASH_AT` and `LCB_TEST_HOOKS` (lcb's test-only crash hook, `git_ops.CRASH_HOOK_ENV`) reach a
process that is not lcb's own: only an interpreter reading those names could notice, but the frozen
debt-w11 contract states once, above `git_ops.CRASH_HOOK_ENV`, which children see the two variables
and by which route, and the probe is listed there as "the caller's environment, a known gap".
P13.U17 closes that gap: the probe runs with the caller's environment minus `git_ops.CRASH_HOOK_ENV`,
through `git_ops.without_crash_hook`, exactly like the commands lcb runs for the human. Every other
variable, `PYTHONPATH` included, still reaches the probe unchanged.

Behavioral: `lcb.py sandbox-profile --harness claude` as a subprocess on a benign synthetic
repository with a committed policy, where the `python3` the profile finds is a stand-in shell script
that records the environment it was started with, then runs the real interpreter with the fixed probe
literal. The caller sets `LCB_CRASH_AT` and `LCB_TEST_HOOKS` (and `PYTHONPATH`) for the lcb process
only. Planted (red before P13.U17): the stand-in's recorded environment still holds both variables.
Controls (green before and after): `PYTHONPATH` and an unrelated variable still reach the stand-in;
the profile is printed as today; the module stays within its raised line cap (150, the combined spelling).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from p13_helpers import LCB, PY, clean_env, new_repo

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[PY, "-m", "pytest"]],
    "ci_commands": [[PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}
FILES = {
    "README.md": "# fixture\n",
    ".gitignore": "__pycache__/\n.venv/\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "migrations/001.sql": "create table t (id int);\n",
    ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
}
_PY_VARS = ("PYTHONHOME", "PYTHONUSERBASE", "PYTHONNOUSERSITE", "PYTHONSTARTUP", "PYTHONSAFEPATH")
# The probe literal the stand-in prints: a benign interpreter whose prefixes and site dirs are all
# outside the repository (`/usr`, `/root/.local`), so the profile is accepted.
_PROBE_LITERAL = "['/usr', '/usr', ['/usr/lib/site-packages'], '/root/.local']"


def _repo(tmp_path: Path) -> Path:
    return new_repo(tmp_path / "repo", FILES)


def _stand_in(bin_dir: Path, record: Path) -> Path:
    """A `python3` stand-in that records its start-up environment, then prints the probe literal.

    The real probe code is a Python literal printed by the interpreter; the stand-in prints a fixed
    benign one, so `check` accepts it and the test observes exactly the environment the probe child
    got. The record is `key=value` lines, sorted, so a test can assert on single keys.
    """
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "python3"
    stub.write_text(
        "#!/bin/sh\n"
        f'env | LC_ALL=C sort > "{record}"\n'
        f"cat <<'EOF'\n{_PROBE_LITERAL}\nEOF\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    return stub


def _profile(repo: Path, bin_dir: Path, record: Path, **extra: str) -> tuple[int, dict[str, Any]]:
    """Run `sandbox-profile --harness claude` with `bin_dir` first on `PATH` and `extra` in the env."""
    env = clean_env(repo.parent / ".d17-home")
    for key in _PY_VARS:
        env.pop(key, None)
    env["PATH"] = f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin"
    env.update(extra)
    proc = subprocess.run([PY, str(LCB), "--repo", str(repo), "sandbox-profile", "--harness", "claude"],
                          cwd=repo, env=env, capture_output=True, text=True, timeout=120, check=False)
    try:
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
    except ValueError as exc:
        raise AssertionError(f"non-JSON stdout (rc={proc.returncode}): {proc.stdout!r} {proc.stderr!r}") from exc


def _recorded(record: Path) -> dict[str, str]:
    assert record.exists(), "lcb never started the stand-in"
    out: dict[str, str] = {}
    for line in record.read_text(encoding="utf-8", errors="replace").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            out[key] = value
    return out


def _both_crash_vars(**extra: str) -> dict[str, str]:
    return {"LCB_CRASH_AT": "verify-before-receipt", "LCB_TEST_HOOKS": "1", **extra}


# --- RED: the probe child sees neither crash-hook variable -----------------------------------------------


def test_the_probe_child_sees_neither_crash_hook_variable(tmp_path: Path) -> None:
    """The planted item of FOLLOWUPS line ~338: the caller sets both `LCB_CRASH_AT` and
    `LCB_TEST_HOOKS`; the probed `python3` must not inherit either (only lcb reads them, and the
    debt-w11 contract routes every other non-lcb child through `without_crash_hook`)."""
    repo = _repo(tmp_path)
    record = tmp_path / "probe-env"
    _stand_in(tmp_path / "safe-bin", record)
    rc, out = _profile(repo, tmp_path / "safe-bin", record, **_both_crash_vars())
    assert rc == 0, out
    seen = _recorded(record)
    assert "LCB_CRASH_AT" not in seen, "the probe child inherited LCB_CRASH_AT"
    assert "LCB_TEST_HOOKS" not in seen, "the probe child inherited LCB_TEST_HOOKS"


# --- Controls (pass today, must keep passing) -------------------------------------------------------------


def test_every_other_variable_still_reaches_the_probe(tmp_path: Path) -> None:
    """The probe still runs with the caller's environment in every other respect: `PYTHONPATH`
    (whose entries the check itself has already judged safe) and an unrelated variable reach the
    child unchanged, with the two crash-hook variables set in the caller, so no site-packages or
    `.pth` behaviour the check reasoned about can differ between the check's view and the child's.
    The crash-hook half is test 1's (this control must pass before the unit too)."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    record = tmp_path / "probe-env"
    _stand_in(tmp_path / "safe-bin", record)
    rc, out = _profile(repo, tmp_path / "safe-bin", record,
                       PYTHONPATH=str(outside), P13_U17_MARKER="still-there", **_both_crash_vars())
    assert rc == 0, out
    seen = _recorded(record)
    assert seen.get("PYTHONPATH") == str(outside), seen
    assert seen.get("P13_U17_MARKER") == "still-there", seen


def test_the_profile_is_printed_as_today(tmp_path: Path) -> None:
    """The refusal shape and the accepted profile are unchanged: with the two variables set in the
    caller, the run still prints today's accepted profile (exit 0, `ok: true`, `excludedCommands`
    non-empty) — the environment change only removes two names the interpreter never reads, so no
    refusal source can fire differently."""
    repo = _repo(tmp_path)
    record = tmp_path / "probe-env"
    _stand_in(tmp_path / "safe-bin", record)
    rc, out = _profile(repo, tmp_path / "safe-bin", record, **_both_crash_vars())
    assert rc == 0, out
    assert out.get("ok") is True, out
    assert out.get("settings", {}).get("sandbox", {}).get("excludedCommands"), out


def test_interpreter_check_stays_within_its_line_cap() -> None:
    """The frozen cap, raised by this unit's amendment: 145 lines for P13.U17 alone (the
    `without_crash_hook` call and its import are about three lines on the 139-line module), 150 for
    the combined spelling when P13.U13 (about six lines) lands too — the amendment's replacement
    text carries both, and this test pins the combined 150 so it holds in either freeze order. Green
    before the unit (the module is 139 lines) and after."""
    module = Path(__file__).resolve().parents[3] / "scripts" / "lib" / "interpreter_check.py"
    lines = module.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 150, f"scripts/lib/interpreter_check.py is {len(lines)} lines, over the 150-line cap"

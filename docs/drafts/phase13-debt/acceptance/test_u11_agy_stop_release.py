"""P13.U11 (FOLLOWUPS line 260): the Antigravity `Stop` fallback releases a repeated stop.

`adapters/antigravity/hooks.json` `Stop` prints `{"decision": "continue", ...}` naming `LCB_ROOT` whenever no guard
answers (no `LCB_ROOT` and no `./scripts/lcb.py`, a set `LCB_ROOT` without `scripts/lcb.py`, or a guard that printed
nothing). It never reads the payload, so a repeated stop (`continuationActive: true`) is sent back to work again and
again in an unconfigured workspace. After P13.U11 that fallback arm reads whatever of the payload is still on stdin and,
when it carries `"continuationActive": true`, prints `{"decision": "allow"}`: the same reply lcb's own
`guard --mode hook-stop` gives a repeated stop. A first stop still gets the unchanged `continue` (P11.U4).

Behavioral: the packed `--target antigravity` bundle's `Stop` command (staged unchanged from
`adapters/antigravity/hooks.json`) run the way a host shell runs it (`sh -c`, cwd = the workspace, payload on stdin),
in a foreign repository without `scripts/`. Planted (red before P13.U11): a repeated stop with no `LCB_ROOT`, with a
`LCB_ROOT` that holds no `scripts/lcb.py`, with `python3` missing from `PATH`, and with a guard that exits before
reading stdin; the payload spelled with and without whitespace. Controls (green before and after): a first stop and
non-boolean `continuationActive` values still `continue` naming `LCB_ROOT`; a guard that consumed stdin and printed
nothing still `continue`s; a configured `LCB_ROOT` answers a repeated stop through lcb itself; the `PreToolUse`
fallback still denies a repeated-looking payload; the packed command equals the adapter's.

Freeze gate: Human check 3 (live `agy`) must first record that Antigravity's `Stop` payload carries
`continuationActive` (and its value on a repeat); see `docs/drafts/phase13-debt/unit-u11.md`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from p13_helpers import ROOT, clean_env, lcb, new_repo

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["python3", "-m", "pytest", "-q"]],
    "ci_commands": [["python3", "-m", "pytest", "-q"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}
FOREIGN_FILES = {
    "README.md": "# foreign project\n",
    "src/app.py": "def run():\n    return 1\n",
    "migrations/001.sql": "select 1;\n",
    ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
}
SH = shutil.which("sh") or "/bin/sh"
RELEASE = {"decision": "allow"}


@pytest.fixture(scope="module")
def ag_bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("d8_ag")
    rc, out = lcb(ROOT, "pack", "--target", "antigravity", "--format", "dir", "--output", base / "bundle",
                  home=base / "home")
    assert rc == 0, out
    assert (base / "bundle" / "hooks.json").is_file() and (base / "bundle" / "scripts" / "lcb.py").is_file()
    return base / "bundle"


def _command(hooks_file: Path, event: str) -> str:
    data = json.loads(hooks_file.read_text(encoding="utf-8"))["lcb-guard"][event]
    hooks = data[0]["hooks"] if "hooks" in data[0] else data
    commands = [h["command"] for h in hooks if h.get("type") == "command"]
    assert len(commands) == 1, commands
    return commands[0]


def _run(command: str, cwd: Path, stdin: str, home: Path, *, path: str | None = None, **extra: str) -> dict[str, Any]:
    env = clean_env(home, **extra)
    if path is not None:
        env["PATH"] = path
    proc = subprocess.run([SH, "-c", command], cwd=cwd, input=stdin, env=env, capture_output=True, text=True,
                          timeout=120, check=False)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    lines = proc.stdout.splitlines()
    assert len(lines) == 1, f"one JSON line expected: {proc.stdout!r} (stderr {proc.stderr!r})"
    return json.loads(lines[0])


def _payload(repo: Path, active: object = True) -> str:
    return json.dumps({"cwd": str(repo), "continuationActive": active})


def _no_python_path(tmp_path: Path) -> str:
    """A PATH with the POSIX tools a shell chain may use, but no `python3`."""
    bindir = tmp_path / "nopython"
    bindir.mkdir()
    for tool in ("cat", "tr", "grep", "sed", "head", "printf"):
        found = shutil.which(tool)
        if found:
            (bindir / tool).symlink_to(found)
    assert not (bindir / "python3").exists()
    return str(bindir)


def _fake_root(tmp_path: Path, body: str) -> Path:
    root = tmp_path / "fake-lcb"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "lcb.py").write_text(body, encoding="utf-8")
    return root


def _first_stop_reply(out: dict[str, Any]) -> None:
    assert out["decision"] == "continue", out
    assert "LCB_ROOT" in out["reason"] and "Next:" in out["reason"], out


# --- planted: a repeated stop is released by the fallback --------------------------------------------------------


@pytest.mark.parametrize("setup", ["unset", "empty_dir", "python_missing", "guard_exits_before_reading"])
def test_the_fallback_releases_a_repeated_stop(ag_bundle: Path, tmp_path: Path, setup: str) -> None:
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    assert not (foreign / "scripts").exists()
    stop = _command(ag_bundle / "hooks.json", "Stop")
    extra: dict[str, str] = {}
    path = None
    if setup == "empty_dir":
        (tmp_path / "not-a-bundle").mkdir()
        extra["LCB_ROOT"] = str((tmp_path / "not-a-bundle").resolve())
    elif setup == "python_missing":
        extra["LCB_ROOT"] = str(ag_bundle)
        path = _no_python_path(tmp_path)
    elif setup == "guard_exits_before_reading":
        extra["LCB_ROOT"] = str(_fake_root(tmp_path, "raise SystemExit(1)\n"))
    home = tmp_path / "home"
    first = _run(stop, foreign, json.dumps({"cwd": str(foreign)}), home, path=path, **extra)
    _first_stop_reply(first)
    again = _run(stop, foreign, _payload(foreign), home, path=path, **extra)
    assert again == RELEASE, again


@pytest.mark.parametrize("spelling", [
    '{{"continuationActive":true,"cwd":"{cwd}"}}',
    '{{"cwd": "{cwd}", "continuationActive": true}}',
    '{{\n  "cwd": "{cwd}",\n  "continuationActive" :\ttrue\n}}\n',
], ids=["compact", "spaced", "multiline"])
def test_the_release_reads_the_payload_whatever_its_whitespace(ag_bundle: Path, tmp_path: Path, spelling: str) -> None:
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    stop = _command(ag_bundle / "hooks.json", "Stop")
    out = _run(stop, foreign, spelling.format(cwd=foreign), tmp_path / "home")
    assert out == RELEASE, out


# --- controls: green before and after P13.U11 --------------------------------------------------------------------------


@pytest.mark.parametrize("active", [None, False, "true", 1, "absent"], ids=["null", "false", "string", "one", "absent"])
def test_a_first_stop_still_continues_naming_lcb_root(ag_bundle: Path, tmp_path: Path, active: object) -> None:
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    stop = _command(ag_bundle / "hooks.json", "Stop")
    payload = json.dumps({"cwd": str(foreign)}) if active == "absent" else _payload(foreign, active)
    _first_stop_reply(_run(stop, foreign, payload, tmp_path / "home"))


def test_a_guard_that_consumed_the_payload_and_printed_nothing_still_continues(ag_bundle: Path, tmp_path: Path) -> None:
    """The payload is gone, so the fallback cannot tell a repeated stop: it fails closed as in P11.U4."""
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    stop = _command(ag_bundle / "hooks.json", "Stop")
    root = _fake_root(tmp_path, "import sys\nsys.stdin.read()\nraise SystemExit(1)\n")
    _first_stop_reply(_run(stop, foreign, _payload(foreign), tmp_path / "home", LCB_ROOT=str(root)))


def test_a_configured_lcb_root_answers_a_repeated_stop_itself(ag_bundle: Path, tmp_path: Path) -> None:
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    home = tmp_path / "home"
    lcb(foreign, "triage", "--targets", "src/app.py", "--verification-cmd", "python3 -m pytest -q",
        "--allowed-paths", "src/**", rc=0, home=home)
    (foreign / "README.md").write_text("# edited outside the scope\n", encoding="utf-8")
    stop = _command(ag_bundle / "hooks.json", "Stop")
    blocked = _run(stop, foreign, _payload(foreign, False), home, LCB_ROOT=str(ag_bundle))
    assert blocked["decision"] == "continue" and "README.md" in blocked["reason"], blocked
    assert _run(stop, foreign, _payload(foreign), home, LCB_ROOT=str(ag_bundle)) == RELEASE


def test_the_pretool_fallback_still_denies(ag_bundle: Path, tmp_path: Path) -> None:
    foreign = new_repo(tmp_path / "foreign", FOREIGN_FILES)
    pre = _command(ag_bundle / "hooks.json", "PreToolUse")
    call = {"cwd": str(foreign), "continuationActive": True,
            "toolCall": {"name": "write_file", "args": {"path": str(foreign / "src" / "app.py")}}}
    out = _run(pre, foreign, json.dumps(call), tmp_path / "home")
    assert out["decision"] == "deny" and "LCB_ROOT" in out["reason"], out


def test_the_packed_stop_command_is_the_adapters(ag_bundle: Path) -> None:
    adapter = ROOT / "adapters" / "antigravity" / "hooks.json"
    assert _command(ag_bundle / "hooks.json", "Stop") == _command(adapter, "Stop")
    assert os.path.getsize(ag_bundle / "hooks.json") == os.path.getsize(adapter)

"""Focused tests for the shipped Codex hooks.json route (`lcb.py hook codex-install`).

F3 qualification (Codex CLI 0.176.0-alpha.10) proved the only dispatched hooks route is an
explicit `$CODEX_HOME/hooks.json` whose handlers are lowercase `type: "command"` with a
single shell-quoted string `command`; plugin-bundled hooks are inert. These tests validate
the packed artifact and the helper that renders/merges the real file, including duplicate
config preservation. They run the real entrypoint `scripts/lcb.py`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT


def _run(*argv: str, repo: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), *argv],
        cwd=repo, capture_output=True, text=True, check=False,
    )
    out: dict = {}
    if proc.stdout.strip():
        out = json.loads(proc.stdout)
    return proc.returncode, out


def _bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / "bundle"
    rc, out = _run("pack", "--target", "codex", "--output", str(bundle), "--allow-unverified", repo=LCB_ENTRYPOINT.parent.parent)
    assert rc == 0 and out.get("ok") is True, out
    return bundle


def test_bundle_ships_inert_plugin_hooks_and_template_and_helper(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    # The plugin-bundled hooks use the verified loader shape (lowercase command string).
    bundled = json.loads((bundle / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    handler = bundled["PreToolUse"][0]["hooks"][0]
    assert handler["type"] == "command" and isinstance(handler["command"], str), handler
    assert bundled["PreToolUse"][0]["matcher"] == "*", "verified wildcard matcher on 0.176.0-alpha.10"
    # The wrapper template documents the only dispatched route.
    tpl = json.loads((bundle / "adapters/codex/hooks/home-hooks.template.json").read_text(encoding="utf-8"))
    assert set(tpl) == {"description", "hooks"} and set(tpl["hooks"]) == {"PreToolUse", "Stop"}
    # The helper itself ships in the bundle.
    assert (bundle / "scripts" / "lcb.py").is_file()
    manifest = json.loads((bundle / "pack_manifest.json").read_text(encoding="utf-8"))
    assert manifest["verification_status"] == "unverified", manifest


def test_render_is_dry_run_and_never_touches_live_home(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    sentinel = tmp_path / "untouched"
    sentinel.mkdir()
    rc, out = _run("hook", "codex-install", str(bundle), repo=sentinel)
    assert rc == 0 and out["ok"] is True, out
    assert out["output"] is None and out["merged_into_existing"] is None, out
    assert list(sentinel.iterdir()) == [], "dry run must not write anything"
    assert set(out["hooks"]) == {"description", "hooks"}, out
    for event in ("PreToolUse", "Stop"):
        group = out["hooks"]["hooks"][event][0]
        handler = group["hooks"][0]
        assert handler["type"] == "command" and isinstance(handler["command"], str), handler
        assert str(bundle) in handler["command"], handler
    assert "hook-codex-pretool" in out["hooks"]["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert "hook-codex-stop" in out["hooks"]["hooks"]["Stop"][0]["hooks"][0]["command"]


def test_render_quotes_install_roots_with_spaces(tmp_path: Path) -> None:
    root = tmp_path / "root with space"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "lcb.py").write_text("# stub\n", encoding="utf-8")
    rc, out = _run("hook", "codex-install", str(root), repo=tmp_path)
    assert rc == 0 and out["ok"] is True, out
    command = out["hooks"]["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert f"'{root}/scripts/lcb.py'" in command, command


def test_render_requires_an_actual_install_root(tmp_path: Path) -> None:
    rc, out = _run("hook", "codex-install", str(tmp_path / "missing"), repo=tmp_path)
    assert rc != 0 and out["code"] == "codex_install_root", out


def test_output_refuses_overwrite_and_writes_new_file(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    target = tmp_path / "hooks.json"
    rc, out = _run("hook", "codex-install", str(bundle), "--output", str(target), repo=tmp_path)
    assert rc == 0 and out["output"] == str(target), out
    written = json.loads(target.read_text(encoding="utf-8"))
    assert written == out["hooks"], written
    rc, again = _run("hook", "codex-install", str(bundle), "--output", str(target), repo=tmp_path)
    assert rc != 0 and again["code"] == "output_exists", again


def test_apply_preserves_existing_user_hooks_and_is_idempotent(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    target = tmp_path / "hooks.json"
    existing = {
        "description": "user's own hooks",
        "hooks": {
            "Stop": [
                {"matcher": "*", "hooks": [{"type": "command", "command": "echo user-stop"}]},
                {"matcher": "other", "hooks": [{"type": "command", "command": "echo other"}]},
            ],
            "PreToolUse": [
                {"matcher": "shell", "hooks": [{"type": "command", "command": "echo user-pretool"}]},
            ],
        },
    }
    target.write_text(json.dumps(existing) + "\n", encoding="utf-8")
    rc, out = _run("hook", "codex-install", str(bundle), "--apply", str(target), repo=tmp_path)
    assert rc == 0 and out["ok"] is True, out
    merged = json.loads(target.read_text(encoding="utf-8"))
    assert merged["description"] == "user's own hooks"
    stop_groups = merged["hooks"]["Stop"]
    assert {g["matcher"] for g in stop_groups} == {"*", "other"}, stop_groups
    star = next(g for g in stop_groups if g["matcher"] == "*")
    commands = [h["command"] for h in star["hooks"]]
    assert "echo user-stop" in commands and any("hook-codex-stop" in c for c in commands), commands
    pre = merged["hooks"]["PreToolUse"]
    assert any(g["matcher"] == "shell" and "echo user-pretool" in json.dumps(g) for g in pre), pre
    assert any(g["matcher"] == "*" for g in pre), pre
    # A pre-existing file is backed up once.
    backup = target.with_name(target.name + ".lcb-backup")
    assert backup.is_file() and json.loads(backup.read_text(encoding="utf-8")) == existing
    # Re-applying neither duplicates handlers nor replaces the backup.
    rc, out = _run("hook", "codex-install", str(bundle), "--apply", str(target), repo=tmp_path)
    assert rc == 0, out
    remerged = json.loads(target.read_text(encoding="utf-8"))
    restar = next(g for g in remerged["hooks"]["Stop"] if g["matcher"] == "*")
    assert len(restar["hooks"]) == 2, restar
    assert json.loads(backup.read_text(encoding="utf-8")) == existing


def test_apply_creates_a_new_file_when_absent(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    target = tmp_path / "deep" / "hooks.json"
    rc, out = _run("hook", "codex-install", str(bundle), "--apply", str(target), repo=tmp_path)
    assert rc == 0 and out["ok"] is True and out["merged_into_existing"] is None, out
    written = json.loads(target.read_text(encoding="utf-8"))
    # The merge keeps what existed (nothing) plus the new wrapper's events.
    assert written["hooks"] == out["hooks"]["hooks"], written


def test_output_and_apply_are_mutually_exclusive(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    rc, out = _run("hook", "codex-install", str(bundle), "--output", "a", "--apply", "b", repo=tmp_path)
    assert rc != 0 and out["code"] == "invalid_argument", out

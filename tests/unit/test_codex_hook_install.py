"""Focused tests for the shipped Codex hooks.json route (`lcb.py hook codex-install`).

F3 qualification (Codex CLI 0.176.0-alpha.10) proved the only dispatched hooks route is an
explicit `$CODEX_HOME/hooks.json` whose handlers are lowercase `type: "command"` with a
single shell-quoted string `command`; plugin-bundled hooks are inert. These tests validate
the packed artifact and the helper that renders the real file. The helper only creates a
new output file exclusively; it never mutates an existing operator hooks configuration, so
an existing destination (including a symlink or a race-created file) must remain unchanged
and manual additive installation is the documented path when hooks already exist. They run
the real entrypoint `scripts/lcb.py`.
"""

from __future__ import annotations

import json
import shlex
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


def test_bundle_ships_inert_plugin_hooks_template_and_helper(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    # The plugin-bundled hooks use the verified loader shape (lowercase command string)
    # and are rendered from the same single definition (`scripts/lib/host_hooks.py`) the
    # public adapter uses — no duplicate JSON truth in the repo tree.
    bundled = json.loads((bundle / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    handler = bundled["PreToolUse"][0]["hooks"][0]
    assert handler["type"] == "command" and isinstance(handler["command"], str), handler
    assert bundled["PreToolUse"][0]["matcher"] == "*", "verified wildcard matcher on 0.176.0-alpha.10"
    assert "${LCB_INSTALL_ROOT}" in handler["command"], "bundle stays relocatable (no baked-in path)"
    sys.path.insert(0, str(bundle / "scripts"))
    try:
        from lib import host_hooks
        assert bundled == host_hooks.codex_plugin_hooks_template()
    finally:
        sys.path.remove(str(bundle / "scripts"))
    # The single-definition module and the helper itself ship in the bundle.
    assert (bundle / "scripts" / "lib" / "host_hooks.py").is_file()
    assert (bundle / "scripts" / "lcb.py").is_file()
    manifest = json.loads((bundle / "pack_manifest.json").read_text(encoding="utf-8"))
    assert manifest["verification_status"] == "unverified", manifest


def test_render_is_dry_run_and_never_touches_live_home(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    sentinel = tmp_path / "untouched"
    sentinel.mkdir()
    rc, out = _run("hook", "codex-install", str(bundle), repo=sentinel)
    assert rc == 0 and out["ok"] is True, out
    assert out["output"] is None, out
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


def test_existing_destination_is_never_mutated(tmp_path: Path) -> None:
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
    # There is no merge/apply path: an existing destination is refused, untouched, and no
    # backup artifact is created (manual additive installation is the documented route).
    rc, out = _run("hook", "codex-install", str(bundle), "--output", str(target), repo=tmp_path)
    assert rc != 0 and out["code"] == "output_exists", out
    assert json.loads(target.read_text(encoding="utf-8")) == existing
    assert list(tmp_path.glob("*.lcb-backup")) == [], "no backup artifacts without in-place mutation"
    # The unreleased --apply flag no longer exists; argparse rejects it and the
    # existing file is still untouched.
    rc, out = _run("hook", "codex-install", str(bundle), "--apply", str(target), repo=tmp_path)
    assert rc != 0, out
    assert json.loads(target.read_text(encoding="utf-8")) == existing


def test_output_refuses_symlink_destination_and_creates_exclusively(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    victim = tmp_path / "victim.json"
    victim.write_text("{}\n", encoding="utf-8")
    link = tmp_path / "link.json"
    link.symlink_to(victim)
    rc, out = _run("hook", "codex-install", str(bundle), "--output", str(link), repo=tmp_path)
    assert rc != 0 and out["code"] == "output_exists", out
    assert victim.read_text(encoding="utf-8") == "{}\n", "symlink target must remain unchanged"
    # Dangling symlinks are refused too (they exist as destinations).
    dangling = tmp_path / "dangling.json"
    dangling.symlink_to(tmp_path / "nope.json")
    rc, out = _run("hook", "codex-install", str(bundle), "--output", str(dangling), repo=tmp_path)
    assert rc != 0 and out["code"] == "output_exists", out
    assert not (tmp_path / "nope.json").exists()
    # A brand-new destination is created exactly once via exclusive create.
    target = tmp_path / "deep" / "hooks.json"
    rc, out = _run("hook", "codex-install", str(bundle), "--output", str(target), repo=tmp_path)
    assert rc == 0 and out["output"] == str(target), out
    written = json.loads(target.read_text(encoding="utf-8"))
    assert written == out["hooks"], written
    rc, again = _run("hook", "codex-install", str(bundle), "--output", str(target), repo=tmp_path)
    assert rc != 0 and again["code"] == "output_exists", again


def test_render_quotes_paths_with_spaces_and_double_quotes(tmp_path: Path) -> None:
    root = tmp_path / 'root "quoted" with space'
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "lcb.py").write_text("# stub\n", encoding="utf-8")
    rc, out = _run("hook", "codex-install", str(root), repo=tmp_path)
    assert rc == 0 and out["ok"] is True, out
    commands = [
        out["hooks"]["hooks"][event][0]["hooks"][0]["command"]
        for event in ("PreToolUse", "Stop")
    ]
    for command in commands:
        assert str(root) in command and shlex.quote(str(root / "scripts" / "lcb.py")) in command, command
        # The rendered command is exactly one shell string that survives round-tripping.
        assert shlex.split(command)[1] == str(root / "scripts" / "lcb.py"), command


def test_all_bundle_preserves_each_hosts_hooks(tmp_path: Path) -> None:
    root = LCB_ENTRYPOINT.parent.parent
    bundle = tmp_path / "all"
    rc, out = _run("pack", "--target", "all", "--output", str(bundle), "--allow-unverified", repo=root)
    assert rc == 0 and out["unverified"] is True, out
    # Use the shipped adapters together. Without a real Codex manifest the collision
    # between Gemini's conventional path and Codex's rendered template is invisible.
    shared = "hooks/hooks.json"
    assert (bundle / shared).read_bytes() == (root / "adapters/gemini" / shared).read_bytes()
    for host in ("claude", "zcode", "codex"):
        manifest = json.loads((bundle / f".{host}-plugin/plugin.json").read_bytes())
        assert manifest["hooks"] == f"./adapters/{host}/{shared}"
        payload = (bundle / manifest["hooks"]).read_bytes()
        if host == "codex":
            single = _bundle(tmp_path)
            assert (single / f".{host}-plugin/plugin.json").read_bytes() == (
                root / f"adapters/{host}/.{host}-plugin/plugin.json"
            ).read_bytes()
            assert payload == (single / shared).read_bytes()
        else:
            assert payload == (root / "adapters" / host / shared).read_bytes()

"""Single trusted definition of the Codex CLI hooks registration document.

This module is the only place the Codex hooks JSON shape is defined. It is a
distributable stdlib-only definition shipped inside the packed bundle; both the
packer (`pack --target codex`) and the public adapter (`lcb.py hook
codex-install`) import it. It never reads hooks definitions from a caller's
working tree or an untrusted fixture.

Codex CLI 0.176.0-alpha.10 contract (verified as true native callbacks in the
codex-hook-qualification F3 run): hooks dispatch only from an explicit
`$CODEX_HOME/hooks.json` shaped as a wrapper
`{"description": ..., "hooks": {"<Event>": [{"matcher": ..., "hooks": [...]}]}}`;
handler `type` is the lowercase string `command`; `command` is a single shell
string (an argv array does not load); the matcher is a regex string and `*`
fired on this build's shell/exec tool.
"""

from __future__ import annotations

import shlex
from typing import Any

# Codex hook events the wrapper carries, mapped to the guard hook mode that serves them.
CODEX_HOOK_EVENTS: tuple[str, ...] = ("PreToolUse", "Stop")
CODEX_HOOK_MODES: dict[str, str] = {
    "PreToolUse": "hook-codex-pretool",
    "Stop": "hook-codex-stop",
}
# Fixed arguments of the rendered guard command (encoded exactly once).
_GUARD_ARGS = "guard --mode {mode} --no-require-verify"

_WRAPPER_DESCRIPTION = "LCB guard hooks"
_MATCHER = "*"


def _handler(mode: str, entry_path: str) -> dict[str, Any]:
    return {
        "type": "command",
        "command": f"python3 {shlex.quote(entry_path)} " + _GUARD_ARGS.format(mode=mode),
    }


def codex_home_hooks(entry_path: str) -> dict[str, Any]:
    """Render the `$CODEX_HOME/hooks.json` document for an absolute `scripts/lcb.py` path.

    The entry path is POSIX shell-quoted (`shlex.quote`), so install roots
    containing spaces or quotes render correctly; the command stays a single
    string, the only form this Codex build parses.
    """
    return {
        "description": _WRAPPER_DESCRIPTION,
        "hooks": {
            event: [
                {"matcher": _MATCHER, "hooks": [_handler(CODEX_HOOK_MODES[event], entry_path)]}
            ]
            for event in CODEX_HOOK_EVENTS
        },
    }


def codex_plugin_hooks_template() -> dict[str, Any]:
    """The per-event hooks document shipped inside the plugin bundle.

    Plugin-bundled hooks are inert on Codex CLI 0.176.0-alpha.10 (the Agent
    Plugins manifest ignores the `hooks`/`skills` fields); this template keeps
    the verified loader shape for hosts that fix that gap. It is deliberately
    relocatable: no install path is baked in, only the documented
    `${LCB_INSTALL_ROOT}` placeholder. Rendering the real operator config uses
    `codex_home_hooks` with an absolute trusted path instead.
    """
    return {
        event: [
            {
                "matcher": _MATCHER,
                "hooks": [
                    _handler(CODEX_HOOK_MODES[event], "${LCB_INSTALL_ROOT}/scripts/lcb.py")
                ],
            }
        ]
        for event in CODEX_HOOK_EVENTS
    }

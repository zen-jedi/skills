"""Translate Gemini BeforeTool arguments for the shared write and shell checks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .host_protocol import _missing_path_reason
from .shell_guard import _with_next


def _gemini_shell_cwd(root: Path, base: Path, data: dict[str, Any]) -> Path | None:
    """Gemini shell requests may specify one working directory relative to the invocation."""
    keys = [k for k in ("dir_path", "directory") if k in data]
    if not keys:
        return base
    value = data[keys[0]]
    if len(keys) != 1 or not isinstance(value, str) or not value.strip():
        return None
    try:
        cwd = (base / value).resolve(strict=True)
        return cwd if cwd.is_relative_to(root) and cwd.is_dir() else None
    except (OSError, ValueError, RuntimeError):
        return None


def gemini_tool(
    root: Path, base: Path, name: str, data: dict[str, Any],
) -> tuple[str, dict[str, str], Path]:
    """Use the enrolled tool's own argument names. Reject missing or conflicting inputs."""
    if name in ("write_file", "replace"):
        path = data.get("file_path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError(_missing_path_reason(name))
        return "write_file", {"file_path": path}, base
    if name != "run_shell_command":
        raise ValueError(_with_next("Unknown Gemini BeforeTool request", "check the installed hook matcher."))

    cwd = _gemini_shell_cwd(root, base, data)
    if cwd is None:
        raise ValueError(_with_next("Invalid Gemini shell working directory",
                                    "choose one existing directory inside the repository."))
    command = data.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError(_with_next("Missing Gemini shell command", "supply a non-empty command string."))
    return "shell", {"command": command}, cwd

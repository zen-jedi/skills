"""Preflight the installer entries in a base policy before running any CI command."""

from __future__ import annotations

import re
import stat
from pathlib import Path
from typing import Any

from .junit import _UV_GLOBAL_FLAGS, _UV_GLOBAL_SHORT_FLAGS, _UV_GLOBAL_VALUES, uv_run_command
from .shell_commands import _PYTHON_EXE_RE

_REQUIRED = ("--no-deps", "--no-index", "--no-build-isolation")
_OPTIONS = {
    **{flag: flag for flag in (*_REQUIRED, "--no-input", "--disable-pip-version-check", "--no-cache-dir")},
    "-e": "-e", "--editable": "-e", "-q": "-q", "--quiet": "-q", "-v": "-v", "--verbose": "-v",
}
_PIP_FLAGS = frozenset(
    "-q --quiet -v --verbose --no-input --disable-pip-version-check --no-cache-dir --isolated "
    "--require-virtualenv --require-venv --no-color --no-python-version-warning -V --version -h --help --debug".split()
)
_PIP_VALUES = frozenset(
    "--log --local-log --log-file --proxy --retries --timeout --exists-action --trusted-host --cert "
    "--client-cert --cache-dir --python --keyring-provider --use-feature --use-deprecated --resume-retries".split()
)
_UV_FLAGS = _UV_GLOBAL_FLAGS | frozenset("-" + c for c in _UV_GLOBAL_SHORT_FLAGS)
_AMBIGUOUS = -1
_PIP_MODULES = ("pip", "pip.__main__")
_NEXT = (
    "Next: a human replaces it in a reviewed commit with `<python> -I -m pip install --no-deps "
    "--no-index --no-build-isolation -e .` and lists the dependencies in requirements-dev.txt at the base."
)


def _python_module(args: list[str]) -> tuple[str, int, bool] | None:
    """Find the selected module, its argument offset and CPython's isolated flag."""
    isolated = False
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if not arg.startswith("-") or arg in ("-", "--"):
            return None
        for pos, flag in enumerate(arg[1:], 1):
            if flag == "c":
                return None
            if flag == "I":
                isolated = True
            elif flag == "m":
                module = arg[pos + 1:]
                if not module and i < len(args):
                    module = args[i]
                    i += 1
                return module, i, isolated
            elif flag in "WX":
                # A value, including any I or m, consumes the tail or the next token.
                if pos == len(arg) - 1:
                    i += 1
                break
            elif flag == "-":
                # A dash even inside a short cluster starts a long option. Only this
                # spelling consumes another argument and continues to a possible -m.
                if arg[pos + 1:] != "check-hash-based-pycs":
                    return None
                i += 1
                break
    return None


def _subcommand(args: list[str], commands: tuple[str, ...], flags: frozenset[str],
                values: frozenset[str]) -> int | None:
    """Return the command index, _AMBIGUOUS for a possible installer, or None."""
    i = 0
    while i < len(args):
        arg = args[i]
        if not arg.startswith("-") or arg == "-":
            return i if arg in commands else None
        name, eq, _ = arg.partition("=")
        if name in values:
            i += 1 if eq else 2
        elif arg in flags or (not arg.startswith("--") and all("-" + c in flags for c in arg[1:])):
            i += 1
        else:
            # An unknown option might consume even a subcommand name as its value.
            return _AMBIGUOUS if any(word in commands for word in args[i + 1:]) else None
    return None


def _target_problem(target: str, root: Path) -> str | None:
    if re.match(r"^(?:[A-Za-z]:)?[/\\]", target) or ".." in re.split(r"[/\\]", target):
        return "target_not_in_checkout"
    if not re.fullmatch(r"[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*", target):
        return "not_a_directory_target"
    try:
        # Follow existing links, including parents of a missing directory. pip
        # decides whether an in-checkout target actually exists at install time.
        path = root / target
        if not path.resolve().is_relative_to(root.resolve()):
            return "target_not_in_checkout"
        if not stat.S_ISDIR(path.stat().st_mode):
            return "not_a_directory_target"
    except FileNotFoundError:
        return None
    except (OSError, RuntimeError):
        return "target_not_in_checkout"
    return None


def _installer_command(argv: list[str]) -> tuple[str, list[str], bool] | None:
    """Unwrap only explicit interpreter and uv module forms. Preserve option boundaries."""
    command, module = argv, False
    while command:
        name, args = command[0], command[1:]
        exe = Path(name).name.lower()
        isolated = False
        if not module and _PYTHON_EXE_RE.fullmatch(exe):
            found = _python_module(args)
            if found is None:
                return None
            name, offset, isolated = found
            args, module = args[offset:], True
        if module:
            if name == "runpy" and args and args[0] in _PIP_MODULES:
                return "pip", args[1:], False
            if name in _PIP_MODULES or name == "pip.__pip-runner__":
                return "pip", args, isolated and command is argv and name in _PIP_MODULES
            if name != "uv":
                return None
        elif re.fullmatch(r"pip(?:3(?:\.\d+)?)?(?:\.exe)?", exe):
            return "pip", args, False
        elif exe not in ("uv", "uv.exe"):
            return None
        run = uv_run_command(["uv", *args])
        if run is None:
            return "uv", args, False
        start, module = run
        command = args[start - 1:]  # consumes at least uv and run on each iteration
    return None


def installer_problem(argv: list[str], root: Path) -> dict[str, Any] | None:
    """Return one violation for an unsupported installer, otherwise None."""
    def refuse(reason: str, missing: list[str] | None = None) -> dict[str, Any]:
        return {
            "code": "ci_install_not_isolated", "cmd": list(argv), "path": None,
            "reason": reason, "missing_flags": missing or [],
            "message": f"ci_commands entry '{' '.join(argv)}' is not an isolated self-install ({reason}). {_NEXT}",
        }

    entry = _installer_command(argv)
    if entry is None:
        return None
    exe, args, isolated = entry
    if exe == "uv":
        at = _subcommand(args, ("pip", "sync", "add"), _UV_FLAGS, _UV_GLOBAL_VALUES)
        if at is None:
            return None
        if at != _AMBIGUOUS and args[at] == "pip":
            if _subcommand(args[at + 1:], ("install", "sync"), _UV_FLAGS, _UV_GLOBAL_VALUES) is None:
                return None
        return refuse("not_isolated_mode")
    at = _subcommand(args, ("install", "download", "wheel", "lock"), _PIP_FLAGS, _PIP_VALUES)
    if at is None:
        return None
    if not isolated:
        return refuse("not_isolated_mode")
    if at:
        return refuse("option_not_allowed")
    if args[0] != "install":
        return refuse("not_pip")

    seen: set[str] = set()
    targets = []
    for index, arg in enumerate(args[1:], 1):
        if not arg.startswith("-"):
            targets.append(arg)
            continue
        option = _OPTIONS.get(arg)
        if option is None or (option in seen and option not in _REQUIRED):
            return refuse("option_not_allowed")
        if option == "-e" and (index + 1 == len(args) or args[index + 1].startswith("-")):
            return refuse("option_not_allowed")
        seen.add(option)
    missing = [flag for flag in _REQUIRED if flag not in seen]
    if missing:
        return refuse("missing_flags", missing)
    if len(targets) != 1:
        return refuse("not_a_directory_target")
    problem = _target_problem(targets[0], root)
    return refuse(problem) if problem else None


def ci_install_violations(policy: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    """Preserve policy order, including repeated entries."""
    return [v for argv in policy["ci_commands"] if (v := installer_problem(argv, root)) is not None]

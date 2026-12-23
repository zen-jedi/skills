"""Exit codes and structured CLI errors shared by the library."""

from __future__ import annotations

from enum import IntEnum
from typing import Any


class ExitCode(IntEnum):
    """Deterministic LCB CLI exit codes."""

    OK = 0
    INTERNAL = 1
    CLI_ERROR = 2
    POLICY_FAIL = 3
    STOP_FOR_HUMAN = 4
    MISSING_BINARY = 5


EXIT_OK = int(ExitCode.OK)
EXIT_INTERNAL = int(ExitCode.INTERNAL)
EXIT_CLI_ERROR = int(ExitCode.CLI_ERROR)
EXIT_POLICY_FAIL = int(ExitCode.POLICY_FAIL)
EXIT_STOP_FOR_HUMAN = int(ExitCode.STOP_FOR_HUMAN)
EXIT_MISSING_BINARY = int(ExitCode.MISSING_BINARY)


class LcbError(Exception):
    """Structured error carrying a deterministic exit code for JSON emission."""

    def __init__(
        self,
        message: str,
        exit_code: int = EXIT_INTERNAL,
        *,
        code: str = "lcb_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = int(exit_code)
        self.code = code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        """Serialize error into a machine-readable JSON payload."""
        payload: dict[str, Any] = {
            "ok": False,
            "error": self.message,
            "code": self.code,
            "exit_code": self.exit_code,
        }
        if self.details:
            payload["details"] = self.details
        if "violations" in self.details:  # a refusal reads like the guard's own violations
            payload["violations"] = self.details["violations"]
        return payload

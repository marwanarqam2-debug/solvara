"""Typed errors with stable codes and documented exit statuses.

Exit-code contract, applied by every CLI handler:
0 = answered, 1 = negative or partial answer (not found, conflict,
permission denied), 2 = unusable input or environment.
"""

from __future__ import annotations


class SolvaraError(Exception):
    """Base error carrying a stable machine-readable code."""

    exit_status = 2
    code = "solvara_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code

    def payload(self) -> dict[str, str]:
        return {"error": self.code, "message": self.message}


class ValidationError(SolvaraError):
    """Input that cannot be accepted as given; never silently corrected."""

    exit_status = 2
    code = "validation_error"


class NotFoundError(SolvaraError):
    """A referenced entity does not exist."""

    exit_status = 1
    code = "not_found"


class ConflictError(SolvaraError):
    """The request conflicts with current state (overlap, duplicate, state)."""

    exit_status = 1
    code = "conflict"


class PermissionDeniedError(SolvaraError):
    """The actor lacks the role required for the mutation."""

    exit_status = 1
    code = "permission_denied"


class EnvironmentError_(SolvaraError):
    """The local environment (database file, backup path) is unusable."""

    exit_status = 2
    code = "environment_error"

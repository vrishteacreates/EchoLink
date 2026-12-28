"""Small shared error type passed from receiver workers to the UI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ReceiverError:
    """A human-readable failure raised while receiving (stringifies to message)."""

    message: str
    code: str = "error"

    def __str__(self) -> str:  # convenient for simple callers
        return self.message

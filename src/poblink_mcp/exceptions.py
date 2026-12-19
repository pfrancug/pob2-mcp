"""Exception hierarchy for the :mod:`poblink_mcp` library."""

from __future__ import annotations

from typing import Any, Iterable, Optional


class PoB2Error(Exception):
    """Base class for all poblink_mcp errors."""


class ParseError(PoB2Error):
    """Raised when XML cannot be parsed or does not look like a PoB build."""

    def __init__(self, message: str, *, line: Optional[int] = None,
                 column: Optional[int] = None, path: Optional[str] = None) -> None:
        self.line = line
        self.column = column
        self.path = path
        location = ""
        if path:
            location = f" ({path}"
            if line:
                location += f":{line}"
                if column:
                    location += f":{column}"
            location += ")"
        super().__init__(message + location)


class ValidationError(PoB2Error):
    """Raised when a build fails schema/constraint validation."""

    def __init__(self, message: str, issues: Optional[Iterable[Any]] = None) -> None:
        self.issues = list(issues or [])
        super().__init__(message)


class SaveError(PoB2Error):
    """Raised when a build file cannot be written."""


class ModelError(PoB2Error):
    """Raised when model conversion fails."""


class NotFoundError(PoB2Error):
    """Raised when a requested item, slot, gem or node does not exist."""


class EditError(PoB2Error):
    """Raised when an edit cannot be applied to the document."""

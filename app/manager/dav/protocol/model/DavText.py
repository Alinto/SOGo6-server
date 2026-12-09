from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavText:
    """Value of a property holding a text, as displayname, getetag or calendar-data."""

    value: str

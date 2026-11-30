from __future__ import annotations

import json
from hashlib import sha256
from typing import Any


class DavTag:
    """Tags DAV clients compare to find what changed since their last sync, never stored: computed from what the
    modules return, for the calendars and their objects alike.

    The change tag of a collection (CS:getctag) is the revision its module keeps, incremented by every write of a
    member: it tells a client whether to list the collection again. The entity tag of a resource (DAV:getetag, RFC
    9110 section 8.8.3) is a digest of its rows as they are stored: listing the collection, a client fetches only the
    resources whose entity tag changed.
    """

    @staticmethod
    def collection_tag(revision: int) -> str:
        """Return the change tag of a collection, from the revision kept by its module."""
        return str(revision)

    @staticmethod
    def resource_tag(rows: list[dict[str, Any]]) -> str:
        """Return the strong entity tag of a resource, from its rows as they are stored, whatever their order. It
        changes with any change of any row, even two writes within the same second, which the update time of a row
        would miss on MariaDB."""
        lines: list[str] = sorted(json.dumps(row, sort_keys=True, default=str) for row in rows)
        digest: str = sha256("\n".join(lines).encode("utf-8")).hexdigest()
        return f'"{digest}"'

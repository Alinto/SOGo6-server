from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavHref:
    """Reference to a resource, written in an href element (RFC 4918 section 14.7).

    ``path`` is the path of the resource, or a URI as a mailto, not percent-encoded.
    """

    path: str

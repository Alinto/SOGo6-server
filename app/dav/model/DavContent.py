from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavContent:
    """Content of a resource that is not a collection, answered by GET with its type and its entity tag."""

    body: bytes
    content_type: str
    etag: str

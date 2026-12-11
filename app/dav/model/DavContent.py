from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DavContent:
    """Content of a resource that is not a collection, answered by GET with its type, its entity tag and the
    ``headers`` it needs besides, as the ones of a file to download."""

    body: bytes
    content_type: str
    etag: str
    headers: dict[str, str] = field(default_factory=dict)

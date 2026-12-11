from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DavFile:
    """File served under a calendar object (RFC 8607 managed attachment): its key, the last segment of its path, its
    name, its media type and its bytes."""

    key: str
    filename: str
    content_type: str
    body: bytes

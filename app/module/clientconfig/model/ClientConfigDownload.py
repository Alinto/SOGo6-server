from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ClientConfigDownload:
    """Configuration profile kept for a download: its content, its media type and file name, and the user it was built
    for, for the logs."""

    content: str
    media_type: str
    filename: str
    user_uid: str

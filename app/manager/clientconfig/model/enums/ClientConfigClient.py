from __future__ import annotations

from enum import Enum


class ClientConfigClient(Enum):
    """Client a configuration is given to: the Apple clients receive a configuration profile, DAVx5 a link that opens
    its login screen."""

    IOS = "ios"
    MACOS = "macos"
    DAVX5 = "davx5"

    @property
    def is_file(self) -> bool:
        """Whether the configuration is a file downloaded and installed by the client."""
        return self in (ClientConfigClient.IOS, ClientConfigClient.MACOS)

from __future__ import annotations

from typing import Any

from app.module.clientconfig.model.ClientConfigDownload import ClientConfigDownload
from app.utils.serializer.Deserializer import Deserializer


class ClientConfigDownloadDeserializerDict(Deserializer[dict, ClientConfigDownload]):
    """Parse the dict of a download kept in the cache.

    :raises KeyError: for a dict missing a field
    """

    def deserialize(self, data: dict[str, Any]) -> ClientConfigDownload:
        return ClientConfigDownload(
            content=data["content"],
            media_type=data["media_type"],
            filename=data["filename"],
            user_uid=data["user_uid"],
        )

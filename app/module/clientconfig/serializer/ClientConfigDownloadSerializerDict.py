from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.module.clientconfig.model.ClientConfigDownload import ClientConfigDownload


class ClientConfigDownloadSerializerDict(Serializer["ClientConfigDownload", dict]):
    """Serialize a download to the dict kept in the cache."""

    def serialize(self, data: ClientConfigDownload) -> dict[str, Any]:
        return {
            "content": data.content,
            "media_type": data.media_type,
            "filename": data.filename,
            "user_uid": data.user_uid,
        }

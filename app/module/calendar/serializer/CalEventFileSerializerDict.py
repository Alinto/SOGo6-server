from __future__ import annotations

from typing import Any

from app.module.calendar.model.CalEventFile import CalEventFile
from app.utils.serializer.Serializer import Serializer


class CalEventFileSerializerDict(Serializer[CalEventFile, dict[str, Any]]):
    """Serializes the file of an event to a dict."""

    def serialize(self, data: CalEventFile) -> dict[str, Any]:
        """Convert a CalEventFile to its dict representation."""
        return {"key": data.key, "filename": data.filename, "mime_type": data.mime_type, "size": data.size}

from __future__ import annotations

from typing import Any

from app.module.calendar.model.CalEventFile import CalEventFile
from app.utils.serializer.Deserializer import Deserializer


class CalEventFileDeserializerDict(Deserializer[dict[str, Any], CalEventFile]):
    """Deserializes a dict into the file of an event."""

    def deserialize(self, data: dict[str, Any]) -> CalEventFile:
        """Convert a dict into a CalEventFile."""
        return CalEventFile(key=data["key"], filename=data["filename"], mime_type=data["mime_type"], size=data["size"])

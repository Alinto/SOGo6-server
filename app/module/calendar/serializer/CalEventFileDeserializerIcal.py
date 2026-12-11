from __future__ import annotations

from typing import ClassVar

from icalendar import vUri

from app.module.calendar.model.CalEventFile import CalEventFile
from app.utils.serializer.Deserializer import Deserializer


class CalEventFileDeserializerIcal(Deserializer[vUri, CalEventFile]):
    """Deserializes an ATTACH property citing a file by its MANAGED-ID (RFC 8607 section 4.1) into that file, as the
    client describes it: the calendar module trusts only its key (see EventFileProcessor)."""

    # A longer SIZE is no size of a file, and Python refuses to convert a text of more than 4300 digits
    _SIZE_MAX_DIGITS: ClassVar[int] = 18

    def deserialize(self, data: vUri) -> CalEventFile:
        """Convert an ATTACH property with a MANAGED-ID into a CalEventFile. A parameter missing or of several values is
        empty, and a SIZE that is not a number of at most 18 ASCII digits is 0."""
        size: str = self._text(data.params.get("SIZE"))
        return CalEventFile(
            key=self._text(data.params.get("MANAGED-ID")),
            filename=self._text(data.params.get("FILENAME")),
            mime_type=self._text(data.params.get("FMTTYPE")),
            size=int(size) if size.isascii() and size.isdigit() and len(size) <= self._SIZE_MAX_DIGITS else 0,
        )

    @staticmethod
    def _text(value: object) -> str:
        """Return a parameter of one value, or an empty text for one missing or of several values (a list)."""
        return value if isinstance(value, str) else ""

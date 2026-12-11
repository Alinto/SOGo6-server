from __future__ import annotations

from icalendar import vUri

from app.module.calendar.model.CalEventFile import CalEventFile
from app.utils.serializer.Serializer import Serializer


class CalEventFileSerializerIcal(Serializer[CalEventFile, vUri]):
    """Serializes the file of an event to the ATTACH property a CalDAV client reads (RFC 8607 section 4.1): the URL of
    the file under the calendar object read, with its MANAGED-ID, FILENAME, SIZE and FMTTYPE."""

    def __init__(self, object_url: str) -> None:
        """``object_url`` is the absolute URL of the calendar object read, the files being served under it."""
        self._object_url: str = object_url.rstrip("/")

    def serialize(self, data: CalEventFile) -> vUri:
        """Convert a CalEventFile to its ATTACH property."""
        prop: vUri = vUri(f"{self._object_url}/{data.key}")
        prop.params["MANAGED-ID"] = data.key
        prop.params["FILENAME"] = data.filename
        prop.params["SIZE"] = str(data.size)
        prop.params["FMTTYPE"] = data.mime_type
        return prop

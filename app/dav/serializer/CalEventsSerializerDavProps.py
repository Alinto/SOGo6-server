from __future__ import annotations

from typing import Any

from app.dav.DavConst import DAV_CALENDAR_CONTENT_TYPE
from app.dav.DavTag import DavTag
from app.manager.dav.protocol.DavProtocolConst import DAV_GETCONTENTTYPE, DAV_GETETAG
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
from app.utils.serializer.Serializer import Serializer


class CalEventsSerializerDavProps(Serializer[list[CalEvent], DavProps]):
    """Convert the rows of a calendar object (a master and its detached occurrences, or a task) into the properties
    of its resource that do not need its iCalendar, by name."""

    def __init__(self) -> None:
        self._event_serializer: CalEventSerializerDict = CalEventSerializerDict()

    def serialize(self, data: list[CalEvent]) -> DavProps:
        """Return the type of the content and the entity tag of the object, computed from its rows as they are
        stored (see DavTag)."""
        return DavProps(
            values={
                DAV_GETCONTENTTYPE: DavText(value=DAV_CALENDAR_CONTENT_TYPE),
                DAV_GETETAG: DavText(value=DavTag.resource_tag([self._stored_form(event) for event in data])),
            }
        )

    def _stored_form(self, event: CalEvent) -> dict[str, Any]:
        """Return a row in the form it is stored in, without the fields computed when it is read."""
        blob: dict[str, Any] = self._event_serializer.serialize(event)
        CalEvent.strip_unpersisted_fields(blob)
        return blob

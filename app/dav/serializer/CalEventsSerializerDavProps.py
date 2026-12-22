from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.dav.DavConst import DAV_CALENDAR_CONTENT_TYPE
from app.dav.DavTag import DavTag
from app.manager.dav.protocol.DavProtocolConst import CALDAV_SCHEDULE_TAG, DAV_GETCONTENTTYPE, DAV_GETETAG
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.serializer.CalEventSerializerDict import CalEventSerializerDict
from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class CalEventsSerializerDavProps(Serializer[list[CalEvent], DavProps]):
    """Convert the rows of a calendar object (a master and its detached occurrences, or a task) into the properties
    of its resource that do not need its iCalendar, by name."""

    def __init__(self, owner: frozenset[str] = frozenset()) -> None:
        """``owner`` are the addresses of the owner of the calendars read, in lowercase: its answer changes the schedule
        tag of an object (see DavTag.schedule_tag)."""
        self._event_serializer: CalEventSerializerDict = CalEventSerializerDict()
        self._owner: frozenset[str] = owner

    def serialize(self, data: list[CalEvent]) -> DavProps:
        """Return the type of the content and the entity tag of the object, computed from its rows as they are
        stored (see DavTag), and the schedule tag of a scheduling object, one with an organizer and attendees (RFC 6638
        sections 3.1 and 3.2.10), which its entity tag carries (see DavTag.scheduling_object_tag)."""
        rows: list[dict[str, Any]] = [self._stored_form(event) for event in data]
        properties: dict[DavName, DavPropValue] = {
            DAV_GETCONTENTTYPE: DavText(value=DAV_CALENDAR_CONTENT_TYPE),
            DAV_GETETAG: DavText(value=DavTag.resource_tag(rows)),
        }
        if any(event.organizer is not None and event.attendees for event in data):
            properties[CALDAV_SCHEDULE_TAG] = DavText(value=DavTag.schedule_tag(rows=rows, owner=self._owner))
            properties[DAV_GETETAG] = DavText(value=DavTag.scheduling_object_tag(rows=rows, owner=self._owner))
        return DavProps(values=properties)

    def _stored_form(self, event: CalEvent) -> dict[str, Any]:
        """Return a row in the form it is stored in, without the fields computed when it is read."""
        blob: dict[str, Any] = self._event_serializer.serialize(event)
        CalEvent.strip_unpersisted_fields(blob)
        return blob

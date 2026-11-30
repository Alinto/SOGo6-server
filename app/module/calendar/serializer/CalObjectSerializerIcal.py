from __future__ import annotations

from typing import TYPE_CHECKING

from icalendar import Calendar

from app.module.calendar.serializer.CalEventsSerializer import CalEventsSerializer
from app.module.calendar.serializer.EnvelopeIcal import EnvelopeIcal

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal


class CalObjectSerializerIcal(CalEventsSerializer[str]):
    """Serializes the components of one UID - a master and its detached occurrences, or a task - to a VCALENDAR
    string holding them alone, without the header of their calendar (RFC 4791 section 4.1). Delegates the
    components to an injected CalEventsSerializerIcal.

    The object has no METHOD: the DTSTAMP of a component is the last revision of its row in the store (RFC 5545
    section 3.8.7.2), not the time it is written, so that the object reads the same until its next write.
    """

    def __init__(self, events_serializer: CalEventsSerializerIcal) -> None:
        self._events_serializer: CalEventsSerializerIcal = events_serializer

    def serialize(self, events: list[CalEvent]) -> str:  # pylint: disable=arguments-renamed
        """Wrap the components of the events in a VCALENDAR."""
        vcalendar: Calendar = EnvelopeIcal.new_vcalendar()
        for event, component in zip(events, self._events_serializer.serialize(events), strict=True):
            if event.updated_at is not None:
                del component["DTSTAMP"]
                component.add("dtstamp", event.updated_at)
            vcalendar.add_component(component)
        return vcalendar.to_ical().decode("utf-8")

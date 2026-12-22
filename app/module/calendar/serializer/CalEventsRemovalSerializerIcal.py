from __future__ import annotations

from icalendar import Calendar

from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.EnvelopeIcal import EnvelopeIcal
from app.utils.serializer.Serializer import Serializer


class CalEventsRemovalSerializerIcal(Serializer[list[CalEvent], str]):
    """Serializes the CANCEL of the attendees an organizer takes off components (RFC 5546 section 3.2.5): each
    component lists the attendees taken off it, without STATUS, which a CANCEL uninviting some attendees never carries,
    the event going on for the others."""

    def __init__(self) -> None:
        self._events_serializer: CalEventsSerializerIcal = CalEventsSerializerIcal(CalEventSerializerIcal())

    def serialize(self, data: list[CalEvent]) -> str:
        """Return the VCALENDAR of the CANCEL, its METHOD included."""
        vcalendar: Calendar = EnvelopeIcal.new_vcalendar(method="CANCEL")
        for component in self._events_serializer.serialize([event.without_proposals() for event in data]):
            component.pop("STATUS", None)
            vcalendar.add_component(component)
        return vcalendar.to_ical().decode("utf-8")

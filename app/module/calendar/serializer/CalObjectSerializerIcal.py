from __future__ import annotations

from typing import TYPE_CHECKING

from icalendar import Calendar, Component

from app.module.calendar.serializer.CalEventsSerializer import CalEventsSerializer
from app.module.calendar.serializer.EnvelopeIcal import EnvelopeIcal
from app.utils.datetime.DateTimeUtils import to_tz

if TYPE_CHECKING:
    from datetime import datetime

    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal

# Dates of a component written in the time zone of its event
_LOCAL_DATES: tuple[str, ...] = ("DTSTART", "DTEND", "DUE")


class CalObjectSerializerIcal(CalEventsSerializer[str]):
    """Serializes the components of one UID - a master and its detached occurrences, or a task - to a VCALENDAR
    string holding them alone, without the header of their calendar (RFC 4791 section 4.1). Delegates the
    components to an injected CalEventsSerializerIcal.

    The object has no METHOD: the DTSTAMP of a component is the last revision of its row in the store (RFC 5545
    section 3.8.7.2), not the time it is written, so that the object reads the same until its next write.

    The DTSTART and DTEND or DUE of a component at a time are written in the time zone of its event, with its
    VTIMEZONE: CalEventSerializerIcal, which the other writers share, keeps them in UTC. A series stays in UTC:
    RruleEngine expands it in UTC, and a client expanding it in its time zone would not find the EXDATE and
    RECURRENCE-ID of the other season.
    """

    def __init__(self, events_serializer: CalEventsSerializerIcal) -> None:
        self._events_serializer: CalEventsSerializerIcal = events_serializer

    def serialize(self, events: list[CalEvent]) -> str:  # pylint: disable=arguments-renamed
        """Wrap the components of the events in a VCALENDAR, with the VTIMEZONE of the time zones they name."""
        vcalendar: Calendar = EnvelopeIcal.new_vcalendar()
        for event, component in zip(events, self._events_serializer.serialize(events), strict=True):
            if event.updated_at is not None:
                del component["DTSTAMP"]
                component.add("dtstamp", event.updated_at)
            if not event.all_day and event.recurrence_rule is None:
                self._localize(component=component, tz_name=event.timezone)
            vcalendar.add_component(component)
        EnvelopeIcal.add_timezones(vcalendar)
        return vcalendar.to_ical().decode("utf-8")

    @staticmethod
    def _localize(component: Component, tz_name: str) -> None:
        """Write the DTSTART and DTEND or DUE of a component in the time zone of its event."""
        for name in _LOCAL_DATES:
            if name in component:
                value: datetime = component.decoded(name)
                del component[name]
                component.add(name, to_tz(value, tz_name))

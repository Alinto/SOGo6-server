from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from icalendar import Calendar, Component

from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.serializer.CalEventsSerializer import CalEventsSerializer
from app.module.calendar.serializer.EnvelopeIcal import EnvelopeIcal
from app.utils.datetime.DateTimeUtils import to_utc

if TYPE_CHECKING:
    from datetime import datetime

    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal


class CalEventsSerializerIcal(CalEventsSerializer[list]):
    """Serializes a list of CalEvent objects into iCalendar components (VEVENT / VTODO).

    Produces the body components only; wrapping them in a VCALENDAR (with the calendar-level
    header) is the responsibility of CalCalendarSerializerIcal. Delegates per-component building
    to an injected CalEventSerializerIcal instance.

    A series and its detached occurrences are written together: the slot of a detached occurrence is not in the
    EXDATE, which clients apply to the detached occurrences too (the RECURRENCE-ID is enough to replace the slot),
    and the RECURRENCE-ID has the value type of the DTSTART of the series (RFC 5545 section 3.8.4.4). Without its
    series in the list, the occurrences are written alone, with a RECURRENCE-ID of the type given by
    ``series_all_day``, or of their own type when it is not known either.
    """

    def __init__(self, event_serializer: CalEventSerializerIcal, series_all_day: bool | None = None) -> None:
        self._event_serializer: CalEventSerializerIcal = event_serializer
        self._series_all_day: bool | None = series_all_day

    def serialize(self, events: list[CalEvent]) -> list[Component]:  # pylint: disable=arguments-renamed
        """Build one VEVENT or VTODO component per event, dispatching on component_type."""
        all_day: dict[str | None, bool] = {}
        slots: dict[str | None, set[datetime]] = {}
        for event in events:
            if event.recurrence_id is None:
                all_day[event.uid] = bool(event.all_day)
            else:
                slots.setdefault(event.uid, set()).add(to_utc(event.recurrence_id))
        return [
            self._build_component(
                event=event,
                series_all_day=all_day.get(event.uid, self._series_all_day),
                slots=slots.get(event.uid, set()),
            )
            for event in events
        ]

    def build_imip(self, events: list[CalEvent], method: str) -> str:
        """Build the iTIP VCALENDAR of an iMIP message (RFC 6047): its METHOD, then the components of one object, a
        single one or a series with its detached occurrences (RFC 5546 section 3.2.2.1). method is one of REQUEST,
        REPLY, CANCEL, ADD, REFRESH, COUNTER, DECLINECOUNTER. A message never carries the start an attendee
        proposes: a COUNTER carries its own as its start."""
        vcalendar: Calendar = EnvelopeIcal.new_vcalendar(method=method.upper())
        for component in self.serialize([event.without_proposals() for event in events]):
            vcalendar.add_component(component)
        return vcalendar.to_ical().decode("utf-8")

    def _build_component(self, event: CalEvent, series_all_day: bool | None, slots: set[datetime]) -> Component:
        """Build the component of an event, from the type of the series of its UID and the slots of the detached
        occurrences."""
        exceptions: list[datetime] = [exdate for exdate in event.recurrence_exceptions if to_utc(exdate) not in slots]
        written: CalEvent = dataclasses.replace(event, recurrence_exceptions=exceptions)
        component: Component = (
            self._event_serializer.to_vtodo(written)
            if event.component_type == ComponentType.TASK
            else self._event_serializer.to_vevent(written)
        )
        if event.recurrence_id is not None and series_all_day is not None:
            del component["RECURRENCE-ID"]
            slot: datetime = to_utc(event.recurrence_id)
            component.add("recurrence-id", slot.date() if series_all_day else slot)
        return component

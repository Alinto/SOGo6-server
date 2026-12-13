from __future__ import annotations

from datetime import datetime

from icalendar import Calendar, vDatetime

from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.serializer.CalEventSerializerIcal import CalEventSerializerIcal
from app.module.calendar.serializer.CalEventsSerializerIcal import CalEventsSerializerIcal
from app.module.calendar.serializer.EnvelopeIcal import EnvelopeIcal
from app.utils.datetime.DateTimeUtils import to_utc
from app.utils.serializer.Serializer import Serializer


class CalEventProposalSerializerIcal(Serializer[CalEvent, str]):
    """Serializes the COUNTER of an attendee (RFC 5546 section 3.2.7): the event at the time it proposes, with the
    current time of the event, given to the constructor, which Outlook reads in X-MS-OLK-ORIGINALSTART and
    X-MS-OLK-ORIGINALEND. Without them, Outlook takes the time proposed for the time of the event (MS-OXCICAL) and
    offers no proposal to accept."""

    def __init__(self, date_start: datetime, date_end: datetime | None) -> None:
        self._date_start: datetime = date_start
        self._date_end: datetime | None = date_end
        self._events_serializer: CalEventsSerializerIcal = CalEventsSerializerIcal(CalEventSerializerIcal())

    def serialize(self, data: CalEvent) -> str:
        """Return the VCALENDAR of the COUNTER, its METHOD included."""
        vcalendar: Calendar = EnvelopeIcal.new_vcalendar(method="COUNTER")
        for component in self._events_serializer.serialize([data.without_proposals()]):
            # The ones of another COUNTER a copy keeps among its properties are not the current time of the event
            component.pop("X-MS-OLK-ORIGINALSTART", None)
            component.pop("X-MS-OLK-ORIGINALEND", None)
            component.add("x-ms-olk-originalstart", vDatetime(to_utc(self._date_start)))
            if self._date_end is not None:
                component.add("x-ms-olk-originalend", vDatetime(to_utc(self._date_end)))
            vcalendar.add_component(component)
        return vcalendar.to_ical().decode("utf-8")

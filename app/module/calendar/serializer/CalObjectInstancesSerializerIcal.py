from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from app.module.calendar.serializer.CalEventsSerializer import CalEventsSerializer

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.serializer.CalObjectSerializerIcal import CalObjectSerializerIcal


class CalObjectInstancesSerializerIcal(CalEventsSerializer[str]):
    """Serializes the instances of one UID over a time range - the occurrences of a series as a listing expands
    them, or a single event or task - to a VCALENDAR holding one component per instance, without recurrence rule
    nor time zone: the dates are in UTC (RFC 4791 section 9.6.5). The occurrences keep their RECURRENCE-ID.
    Delegates the VCALENDAR to an injected CalObjectSerializerIcal, whose CalEventsSerializerIcal is given the type of
    the DTSTART of the series.
    """

    def __init__(self, object_serializer: CalObjectSerializerIcal) -> None:
        self._object_serializer: CalObjectSerializerIcal = object_serializer

    def serialize(self, events: list[CalEvent]) -> str:  # pylint: disable=arguments-renamed
        """Write the instances in UTC, without the RRULE, RDATE and EXDATE their series gives them."""
        return self._object_serializer.serialize(
            [
                dataclasses.replace(event, recurrence_rule=None, recurrence_exceptions=[], timezone="UTC")
                for event in events
            ]
        )

from __future__ import annotations

from datetime import datetime, timezone

from icalendar import Calendar, FreeBusy

from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.module.calendar.serializer.CalFreeBusyResultSerializer import CalFreeBusyResultSerializer
from app.module.calendar.serializer.EnvelopeIcal import EnvelopeIcal
from app.module.calendar.serializer.FreeBusyIcal import FreeBusyIcal
from app.utils.datetime.DateTimeUtils import to_utc
from app.utils.maths.sogo_hash import generate_uuid


class CalFreeBusyPeriodsSerializerIcal(CalFreeBusyResultSerializer[str]):
    """Serializes the free/busy periods of a calendar to a VCALENDAR holding one VFREEBUSY over the range, the answer
    of the report free-busy-query (RFC 4791 section 7.10). Unlike the iTIP reply of CalFreeBusyResultSerializerIcal, it
    has no METHOD, which a text/calendar without method parameter must not hold (RFC 5545 section 3.7.2), nor ORGANIZER
    or ATTENDEE. The periods of every entry are written.
    """

    def serialize(self, data: CalFreeBusyResult) -> str:
        cal: Calendar = EnvelopeIcal.new_vcalendar()
        cal.add_component(self._vfreebusy(data))
        return cal.to_ical().decode("utf-8")

    def _vfreebusy(self, data: CalFreeBusyResult) -> FreeBusy:
        """Return the VFREEBUSY of the periods over the range."""
        fb: FreeBusy = FreeBusy()
        fb.add("uid", generate_uuid())
        fb.add("dtstamp", datetime.now(timezone.utc))
        fb.add("dtstart", to_utc(data.start))
        fb.add("dtend", to_utc(data.end))
        FreeBusyIcal.add_periods(fb, [period for periods in data.periods_by_uid.values() for period in periods])
        return fb

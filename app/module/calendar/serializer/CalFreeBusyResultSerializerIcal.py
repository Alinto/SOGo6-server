from __future__ import annotations

from datetime import datetime, timezone

from icalendar import FreeBusy

from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.module.calendar.serializer.CalFreeBusyResultSerializer import CalFreeBusyResultSerializer
from app.module.calendar.serializer.EnvelopeIcal import EnvelopeIcal
from app.module.calendar.serializer.FreeBusyIcal import FreeBusyIcal
from app.utils.datetime.DateTimeUtils import to_utc
from app.utils.maths.sogo_hash import generate_uuid


class CalFreeBusyResultSerializerIcal(CalFreeBusyResultSerializer[str]):
    """Serializes free/busy periods to a VCALENDAR/VFREEBUSY iCalendar string (RFC 5546 §3.3).

    One VFREEBUSY component is emitted per attendee.
    An optional organizer_uid can be injected via the constructor.
    """

    def __init__(self, organizer_uid: str = "") -> None:
        self._organizer_uid: str = organizer_uid

    def serialize(self, data: CalFreeBusyResult) -> str:  # pylint: disable=too-many-locals
        cal = EnvelopeIcal.new_vcalendar(method="REPLY")

        start_utc = to_utc(data.start)
        end_utc = to_utc(data.end)
        now = datetime.now(timezone.utc)

        for uid, periods in data.periods_by_uid.items():
            fb = FreeBusy()
            fb.add("uid", generate_uuid())
            fb.add("dtstamp", now)
            fb.add("dtstart", start_utc)
            fb.add("dtend", end_utc)
            fb.add("attendee", f"mailto:{uid}")
            if self._organizer_uid:
                fb.add("organizer", f"mailto:{self._organizer_uid}")
            FreeBusyIcal.add_periods(fb, periods)

            cal.add_component(fb)

        return cal.to_ical().decode("utf-8")

from __future__ import annotations

from icalendar import FreeBusy

from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult
from app.module.calendar.serializer.CalFreeBusyPeriodsSerializerIcal import CalFreeBusyPeriodsSerializerIcal


class CalFreeBusyPublicationSerializerIcal(CalFreeBusyPeriodsSerializerIcal):
    """Serializes the busy time an account publishes, read by Outlook at its Internet free/busy address: the VFREEBUSY
    of CalFreeBusyPeriodsSerializerIcal, with the ORGANIZER the publication of a busy time requires (RFC 5545 section
    3.8.4.3), the address of the account, given to the constructor.
    """

    def __init__(self, organizer: str) -> None:
        self._organizer: str = organizer

    def _vfreebusy(self, data: CalFreeBusyResult) -> FreeBusy:
        fb: FreeBusy = super()._vfreebusy(data)
        fb.add("organizer", f"mailto:{self._organizer}")
        return fb

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import MAX_FREEBUSY_DAYS
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyEngine, FreeBusyPrefs
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.source.CalendarSources import CalendarSources
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_calendar

if TYPE_CHECKING:
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
    from app.module.calendar.model.CalResource import CalResource


class FreeBusyProcessor:
    """The free/busy periods of a user."""

    def __init__(self, sources: CalendarSources) -> None:
        self._sources: CalendarSources = sources

    def get_freebusy(
        self,
        target_uid: str,
        start: datetime,
        end: datetime,
        prefs: FreeBusyPrefs,
        calendar_key: str | None = None,
        addresses: frozenset[str] = frozenset(),
        resource: CalResource | None = None,
    ) -> list[CalFreeBusyPeriod]:
        """Return merged free/busy periods for target_uid in [start, end], of the calendar_key calendar only if given.

        addresses are the addresses of target_uid in lowercase, given by the caller: they find its events in the
        calendars shared with it and its answers to its invitations (see CalendarSources.get_freebusy_events and
        FreeBusyEngine.compute). Without them, only its own calendars count, its answers left out.

        prefs must be provided by the caller (loaded from user settings).
        When target_uid is a resource (resource given), its busy periods follow its maximum
        simultaneous bookings instead (FreeBusyEngine.compute_resource): always free with no limit,
        busy once the limit is reached.

        IMPORTANT - timezone: the off-hours computation (when prefs.busy_off_hours is True)
        uses prefs.timezone, which must be the target user's IANA timezone (SOGO_U_TIMEZONE).
        This means that "working hours" (e.g. 09:00-17:00) are interpreted in that timezone,
        not in UTC or in the requester's timezone. The caller (interface layer) is responsible
        for loading SOGO_U_TIMEZONE and setting it on FreeBusyPrefs before calling this method.
        """
        if (end - start) > timedelta(days=MAX_FREEBUSY_DAYS):
            raise RequestException(error=err.ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE)
        try:
            if resource is not None:
                if resource.max_bookings == 0:
                    return []
                resource_events: list[CalEvent] = self._sources.get_freebusy_events(resource.uid, start, end)
                return FreeBusyEngine().compute_resource(
                    resource_events, start, end, resource.max_bookings, resource.email_key
                )
            events: list[CalEvent] = self._sources.get_freebusy_events(
                target_uid, start, end, calendar_key, addresses=addresses
            )
            return FreeBusyEngine().compute(events, start, end, prefs, addresses=addresses)
        except RequestException:
            raise
        except Exception as exc:
            logger_calendar.exception("Unexpected error computing freebusy for uid=%s", target_uid)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

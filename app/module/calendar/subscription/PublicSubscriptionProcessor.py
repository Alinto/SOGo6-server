from __future__ import annotations

from typing import TYPE_CHECKING

from app.module.calendar.CalendarConst import PUBLIC_SUBSCRIPTION_REFRESH, SHARE_TOKEN_LENGTH
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.source.CalendarSources import CalendarSources
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.maths.sogo_hash import get_unique_token
from app.auth.User import User

if TYPE_CHECKING:
    from app.config.settings.DomainSettings import CalendarContactSettingsObj
    from app.module.calendar.source.CalendarSource import CalendarSource
    from app.module.calendar.calendar.CalendarProcessor import CalendarProcessor
    from app.module.calendar.transfer.CalendarImportExportProcessor import CalendarImportExportProcessor


class PublicSubscriptionProcessor:
    """The public subscription link of a calendar."""

    def __init__(
        self, sources: CalendarSources, calendars: CalendarProcessor, import_export: CalendarImportExportProcessor,
    ) -> None:
        self._sources: CalendarSources = sources
        self._calendars: CalendarProcessor = calendars
        self._import_export: CalendarImportExportProcessor = import_export

    def enable_subscription(self, user: User, key: str, domain_settings: CalendarContactSettingsObj) -> str:
        """Activate the public .ics subscription for a calendar and return its token.

        Generates a fresh capability token (replacing any existing one) and persists it.
        Refused when the user's domain disables the public link feature
        (``SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED``); disabling an existing subscription stays
        allowed regardless of the setting.

        :param user: The acting user (calendar owner).
        :param key: Opaque key of the calendar.
        :param domain_settings: Typed domain settings of the acting user.
        :raises RequestException: ERROR_CALENDAR_PUBLIC_LINK_DISABLED when the domain setting
            is off; ERROR_CALENDAR_NOT_FOUND / ERROR_CALENDAR_ACCESS_DENIED from the lookup.
        """
        if not domain_settings.SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED:
            raise RequestException(error=err.ERROR_CALENDAR_PUBLIC_LINK_DISABLED)
        # Owner-only: the public feed exposes the whole calendar to anyone holding the link, which
        # no share right (even modify) entitles a sharee to decide.
        source: CalendarSource = self._calendars.require_owned_calendar(user, key)
        # 64 alphanumeric chars (~381 bits): uniqueness is enforced by the UNIQUE constraint on
        # the share_token column, so no pre-check select is needed for a value this large.
        token: str = get_unique_token(SHARE_TOKEN_LENGTH)
        source.calendar.share_token = token
        source.update_calendar(source.calendar)
        return token

    def disable_subscription(self, user: User, key: str) -> None:
        """Revoke the public .ics subscription for a calendar (clears the token). Owner-only, like enabling it."""
        source: CalendarSource = self._calendars.require_owned_calendar(user, key)
        source.calendar.share_token = None
        source.update_calendar(source.calendar)

    def get_calendar_by_share_token(self, share_token: str) -> CalCalendar:
        """Return the calendar exposed by a public subscription token.

        No user scope: the token is the capability. Used by the anonymous fetch flow to learn
        the calendar owner before loading the owner's domain settings.

        :raises RequestException: ERROR_CALENDAR_NOT_FOUND when the token does not match an
            active subscription (so we never reveal whether a token ever existed).
        """
        source: CalendarSource | None = self._sources.get_by_share_token(share_token)
        if source is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        return source.calendar

    def export_by_share_token(self, share_token: str, domain_settings: CalendarContactSettingsObj) -> str:
        """Return the full VCALENDAR for the calendar exposed by a public subscription token.

        The calendar owner's domain must still allow public links: when
        ``SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED`` is off, the URL goes dead (the token is kept,
        so re-enabling the setting revives existing URLs).

        :param share_token: The capability token from the public URL.
        :param domain_settings: Typed domain settings of the calendar OWNER's domain - the
            caller is anonymous, so the caller resolves the owner first (see
            ``get_calendar_by_share_token``) and loads that domain's settings.
        :raises RequestException: ERROR_CALENDAR_NOT_FOUND when the token does not match an
            active subscription, or when the owner's domain disables public links - the same
            error on purpose, so we never reveal whether a token ever existed.
        """
        source: CalendarSource | None = self._sources.get_by_share_token(share_token)
        if source is None:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        if not domain_settings.SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED:
            raise RequestException(error=err.ERROR_CALENDAR_NOT_FOUND)
        return self._import_export.serialize_calendar_to_ics(source, refresh_interval=PUBLIC_SUBSCRIPTION_REFRESH)

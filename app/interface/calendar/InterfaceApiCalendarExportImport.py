from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.config.settings.DomainSettings import CalendarContactSettings, CalendarContactSettingsObj
from app.module.admin.ModuleAdminConfig import ModuleAdminConfig
from app.module.calendar.model.CalSyncResult import CalSyncResult
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException
from app.utils.strings import get_domain_from_mail
from app.utils.logger.logger import logger_api
from app.interface.calendar.InterfaceApiCalendarBase import InterfaceApiCalendarBase

if TYPE_CHECKING:
    from app.module.calendar.source.CalendarSource import CalendarSource


class InterfaceApiCalendarExportImport(InterfaceApiCalendarBase):
    """Interface of the export and the import of the calendars of the REST API, and of their public subscription
    link."""

    def export_calendar(self, key: str, query_args: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Enqueue an ICS export as an Agent job and return its ``job_id``.

        The export always runs in the background: the response carries a
        ``job_id`` (202). The caller polls ``GET /jobs/<job_id>`` until SUCCESS
        then fetches ``GET /jobs/<job_id>/result``.

        :param key: Opaque calendar key.
        :param query_args: Validated query string - ``start_date_time`` /
            ``end_date_time`` bounds.
        :return: API envelope with ``{"job_id": "..."}`` and status 202, or the
            standard error envelope on failure.
        """
        try:
            date_start: datetime | None = query_args.get("start_date_time")
            date_end: datetime | None = query_args.get("end_date_time")
            job_id: str = self.module.export_calendar(
                self.user, key, date_start=date_start, date_end=date_end,
            )
            return create_api_base_response({"job_id": job_id}, code=202)
        except RequestException as ex:
            logger_api.error("export_calendar failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def import_calendar(self, key: str, ics_text: str, is_async: bool = True) -> tuple[dict[str, Any], int]:
        """Import an ICS payload into a calendar, optionally synchronously or asynchronously.

        When ``is_async=True`` (default), enqueues an Agent job and returns a ``job_id`` (202).
        The caller polls ``GET /jobs/<job_id>`` until SUCCESS; the import counters are then
        available in the job's ``result``.

        When ``is_async=False``, applies the import synchronously and returns the counters
        immediately (200).

        :param key: Opaque calendar key.
        :param ics_text: Decoded VCALENDAR text.
        :param is_async: Whether to run the import asynchronously (default: True).
        :return: API envelope with counters and status 200 (sync), or job_id and status 202 (async).
        """
        try:
            result = self.module.import_calendar(self.user, key, ics_text, is_async=is_async)
            if is_async:
                return create_api_base_response({"job_id": result}, code=202)
            if isinstance(result, CalSyncResult):
                return create_api_base_response(result.to_dict())
            raise TypeError("Expected CalSyncResult for sync import")
        except RequestException as ex:
            logger_api.error("import_calendar failed for user %s key %s is_async %s: %s", self.user.uid, key, is_async, ex)
            return create_api_base_response(None, ex.error)

    def enable_subscription(self, key: str) -> tuple[dict[str, Any], int]:
        """Activate the public .ics subscription and return its token and absolute URL.

        The module refuses when the user's domain disables the public link feature
        (``SOGO_D_CALENDAR_PUBLIC_LINK_ENABLED``).
        """
        try:
            token: str = self.module.enable_subscription(self.user, key, self.settings)
            return create_api_base_response({"share_token": token, "public_url": self._public_url(token)})
        except RequestException as ex:
            logger_api.error("enable_subscription failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def disable_subscription(self, key: str) -> tuple[dict[str, Any], int]:
        """Revoke the public .ics subscription and return the updated calendar."""
        try:
            self.module.disable_subscription(self.user, key)
            source: CalendarSource = self.module.get_calendar(self.user, key)
            cal_dict: dict[str, Any] = self._calendar_serializer.serialize(source.calendar)
            cal_dict["public_url"] = self._public_url(source.calendar.share_token)
            return create_api_base_response(cal_dict)
        except RequestException as ex:
            logger_api.error("disable_subscription failed for user %s key %s: %s", self.user.uid, key, ex)
            return create_api_base_response(None, ex.error)

    def export_public_calendar(self, token: str) -> tuple[str, int, dict[str, str]] | tuple[dict[str, Any], int]:
        """Serve the full calendar as ``text/calendar`` for a public subscription token.

        Unauthenticated path - the token is the capability. Returns the standard error
        envelope (404) when the token does not match an active subscription, or when the
        calendar owner's domain disables public links. The caller being anonymous, the
        relevant domain settings are the owner's ones: the owner is resolved from the token
        first, then their domain settings are loaded and handed to the export.
        """
        try:
            owner_uid: str = self.module.get_calendar_by_share_token(token).user_uid
            owner_settings: CalendarContactSettingsObj = self._calendar_settings_by_uid(owner_uid)
            ics_text: str = self.module.export_by_share_token(token, owner_settings)
            return ics_text, 200, {"Content-Type": "text/calendar; charset=utf-8"}
        except RequestException as ex:
            # An unknown token is a normal 404, not an anomaly - no log (and never log the
            # token itself, it is a secret capability).
            return create_api_base_response(None, ex.error)

    def _calendar_settings_by_uid(self, user_uid: str) -> CalendarContactSettingsObj:
        """Typed calendar domain settings of the domain owning ``user_uid``.

        Used by the anonymous public fetch, where the relevant domain is the calendar owner's
        one (not the caller's). A domainless uid resolves like an unknown domain:
        get_one_domain_setting falls back to the default domain settings when no row matches.
        """
        config_module: ModuleAdminConfig = ModuleAdminConfig(self._process_setting)
        domain: str = get_domain_from_mail(user_uid) or ""
        raw: dict = config_module.get_one_domain_setting(domain)["settings"]
        return CalendarContactSettingsObj(raw[CalendarContactSettings.subparent])

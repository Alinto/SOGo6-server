from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from app.module.calendar.imip.ImipSender import ImipSender
from app.module.calendar.model.CalendarUser import CalendarUser
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api
from app.interface.calendar.InterfaceApiCalendarBase import InterfaceApiCalendarBase

if TYPE_CHECKING:
    from app.module.calendar.model.CalEventFile import CalEventFile


class InterfaceApiCalendarEventFile(InterfaceApiCalendarBase):
    """Interface of the files of the events of the REST API (RFC 8607 managed attachments)."""

    def create_event_file(
        self, event_key: str, data: bytes, filename: str, mime_type: str
    ) -> tuple[dict[str, Any], int]:
        """Add a file to an event its organizer writes, then send its invitation again with all its files."""
        try:
            stored: CalEventFile
            calendar_user: CalendarUser = self._event_user_for(event_key)
            _, stored = self.module.create_event_file(
                calendar_user=calendar_user,
                event_key=event_key,
                data=data,
                filename=filename,
                mime_type=mime_type,
            )
            # The invitation goes again with all the files (RFC 8607 section 3.12.6), one mail per attendee
            ImipSender.send_all(
                self._mail_outgoing,
                self.module.build_imip_requests(calendar_user, event_key, self.settings),
            )
            return create_api_base_response(self._file_serializer.serialize(stored), code=201)
        except RequestException as ex:
            logger_api.error("create_event_file failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def update_event_file(
        self, event_key: str, file_key: str, data: bytes, filename: str, mime_type: str
    ) -> tuple[dict[str, Any], int]:
        """Replace a file of an event by a new one, under a new key, then send its invitation again with all its
        files."""
        try:
            stored: CalEventFile
            calendar_user: CalendarUser = self._event_user_for(event_key)
            # The arguments of the module, which hands them on to its file processor the same way
            # pylint: disable=duplicate-code
            _, stored = self.module.update_event_file(
                calendar_user=calendar_user,
                event_key=event_key,
                file_key=file_key,
                data=data,
                filename=filename,
                mime_type=mime_type,
            )
            # pylint: enable=duplicate-code
            # The invitation goes again with all the files (RFC 8607 section 3.12.6), one mail per attendee
            ImipSender.send_all(
                self._mail_outgoing,
                self.module.build_imip_requests(calendar_user, event_key, self.settings),
            )
            return create_api_base_response(self._file_serializer.serialize(stored))
        except RequestException as ex:
            logger_api.error("update_event_file failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def delete_event_file(self, event_key: str, file_key: str) -> tuple[dict[str, Any], int]:
        """Remove a file from an event, then send its invitation again with the files left."""
        try:
            calendar_user: CalendarUser = self._event_user_for(event_key)
            self.module.delete_event_file(calendar_user=calendar_user, event_key=event_key, file_key=file_key)
            # The invitation goes again with all the files (RFC 8607 section 3.12.6), one mail per attendee
            ImipSender.send_all(
                self._mail_outgoing,
                self.module.build_imip_requests(calendar_user, event_key, self.settings),
            )
            return create_api_base_response(None)
        except RequestException as ex:
            logger_api.error("delete_event_file failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    def get_event_file(
        self, event_key: str, file_key: str
    ) -> tuple[bytes, int, dict[str, str]] | tuple[dict[str, Any], int]:
        """Serve the bytes of a file of an event the user sees, always as an attachment (see _download_headers).

        :param event_key: Key of the event in the calendar of the user, the one of their copy for an attendee
        :type event_key: str
        :param file_key: Key of the file, one of the files of that event
        :type file_key: str
        :return: ``(bytes, 200, headers)``, or the standard error envelope: 404 for an event or a file the user does
            not see, 410 for a file whose bytes are no longer stored
        :rtype: tuple[bytes, int, dict[str, str]] | tuple[dict[str, Any], int]
        """
        try:
            file: CalEventFile
            data: bytes
            file, data = self.module.get_event_file(
                calendar_user=self._event_user_for(event_key), event_key=event_key, file_key=file_key
            )
            return data, 200, self._download_headers(file)
        except RequestException as ex:
            logger_api.error("get_event_file failed for user %s event %s: %s", self.user.uid, event_key, ex)
            return create_api_base_response(None, ex.error)

    @staticmethod
    def _download_headers(file: CalEventFile) -> dict[str, str]:
        """Return the headers of a file served: saved rather than shown, its name encoded (RFC 6266, RFC 5987), never
        sniffed, run in a sandbox if a browser opens it anyway, and kept out of every cache: a file a user stored, of
        any type, must never run in the origin of the webmail."""
        return {
            "Content-Type": file.mime_type,
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.filename, safe='')}",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-store",
        }

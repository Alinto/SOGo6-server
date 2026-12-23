"""Files of the events of the calendar interface of the DAV server (see InterfaceDavCalendar)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.manager.dav.protocol.model.DavFile import DavFile
from app.module.calendar.model.CalendarUser import CalendarUser
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.interface.calendar.InterfaceDavCalendarBase import InterfaceDavCalendarBase

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalEventFile import CalEventFile


class InterfaceDavCalendarEventFile(InterfaceDavCalendarBase):
    """Files of the events of the calendar interface of the DAV server (RFC 8607 managed attachments)."""

    def get_event_file(self, calendar_name: str, object_name: str, file_key: str) -> DavFile:
        """Return a file of an event found in the request (RFC 8607 managed attachment), as the user sees the event:
        through the series, or its first component (see ModuleCalendar.get_event_file).

        :raises RequestException: ERROR_CALENDAR_EVENT_FILE_NOT_FOUND for a key the event does not show to the user,
            ERROR_CALENDAR_EVENT_FILE_GONE when its bytes are no longer stored
        """
        event: CalEvent = self._found_events(calendar_name=calendar_name, object_name=object_name)[0]
        calendar_user: CalendarUser = self._calendar_user_for(self._require_calendar(calendar_name))
        file: CalEventFile
        data: bytes
        file, data = self.module.get_event_file(
            calendar_user=calendar_user, event_key=event.require_key, file_key=file_key
        )
        return DavFile(key=file.key, filename=file.filename, content_type=file.mime_type, body=data)

    def create_event_file(
        self, calendar_name: str, object_name: str, data: bytes, filename: str, mime_type: str
    ) -> str:
        """Add a file to an event found in the request, for its organizer (see ModuleCalendar.create_event_file), and
        return its key, then send its invitation again with all its files, when the server sends the invitations of the
        user."""
        event: CalEvent = self._event_with_files(calendar_name=calendar_name, object_name=object_name)
        calendar_user: CalendarUser = self._calendar_user_for(self._require_calendar(calendar_name))
        stored: CalEventFile
        _, stored = self.module.create_event_file(
            calendar_user=calendar_user,
            event_key=event.require_key,
            data=data,
            filename=filename,
            mime_type=mime_type,
        )
        del self._events_by_name[(calendar_name, object_name)]
        # The invitation goes again with all the files (RFC 8607 section 3.12.6), one mail per attendee
        for message in self.module.build_imip_requests(calendar_user, event.require_key, self._calendar_settings):
            self._send(message)
        return stored.key

    def update_event_file(
        self, calendar_name: str, object_name: str, file_key: str, data: bytes, filename: str, mime_type: str
    ) -> str:
        """Replace a file of an event found in the request by a new one, under a new key it returns (see
        ModuleCalendar.update_event_file)."""
        event: CalEvent = self._event_with_files(calendar_name=calendar_name, object_name=object_name)
        calendar_user: CalendarUser = self._calendar_user_for(self._require_calendar(calendar_name))
        stored: CalEventFile
        _, stored = self.module.update_event_file(
            calendar_user=calendar_user,
            event_key=event.require_key,
            file_key=file_key,
            data=data,
            filename=filename,
            mime_type=mime_type,
        )
        del self._events_by_name[(calendar_name, object_name)]
        # The invitation goes again with all the files (RFC 8607 section 3.12.6), one mail per attendee
        for message in self.module.build_imip_requests(calendar_user, event.require_key, self._calendar_settings):
            self._send(message)
        return stored.key

    def delete_event_file(self, calendar_name: str, object_name: str, file_key: str) -> None:
        """Remove a file from an event found in the request (see ModuleCalendar.delete_event_file)."""
        event: CalEvent = self._event_with_files(calendar_name=calendar_name, object_name=object_name)
        calendar_user: CalendarUser = self._calendar_user_for(self._require_calendar(calendar_name))
        self.module.delete_event_file(calendar_user=calendar_user, event_key=event.require_key, file_key=file_key)
        del self._events_by_name[(calendar_name, object_name)]
        # The invitation goes again with all the files (RFC 8607 section 3.12.6), one mail per attendee
        for message in self.module.build_imip_requests(calendar_user, event.require_key, self._calendar_settings):
            self._send(message)

    def _event_with_files(self, calendar_name: str, object_name: str) -> CalEvent:
        """Return the first component of an event found in the request, whose files are written: a task has none.

        :raises RequestException: ERROR_DAV_ACTION_INVALID for a task
        """
        event: CalEvent = self._found_events(calendar_name=calendar_name, object_name=object_name)[0]
        if event.component_type == ComponentType.TASK:
            raise RequestException(error=err.ERROR_DAV_ACTION_INVALID)
        return event

from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import (
    DAV_ATTACHMENT_ADD,
    DAV_ATTACHMENT_UPDATE,
    DAV_CALENDAR_CONTENT_TYPE,
    DAV_OBJECT_REPORTS,
)
from app.dav.DavPath import DavPath
from app.dav.model.DavContent import DavContent
from app.dav.resource.DavResource import DavResource
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_MEDIA_TYPE,
    CALDAV_SCHEDULE_TAG,
    DAV_GETETAG,
    DAV_UNBIND,
    DAV_WRITE_CONTENT,
    ICAL_CHARSETS,
    ICAL_DEFAULT_CHARSET,
)
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavText import DavText
from app.module.calendar.CalendarConst import MAX_EVENT_ICS_BYTES
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
    from app.manager.dav.protocol.model.DavProps import DavProps
    from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest
    from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
    from app.manager.cache.CacheLock import CacheLock


class DavCalendarObjectResource(DavResource):
    """Object of a calendar (RFC 4791 section 4.1): the events and tasks of one UID.

    ``calendar_name`` is the segment of its calendar in the path, ``object_name`` the name of the object (see DavPath).
    ``properties`` are the ones of the object, as InterfaceDavCalendar gives them, its entity tag included. It keeps the
    calendar interface to read its content.
    """

    def __init__(
        self,
        account: DavAccount,
        calendar_name: str,
        object_name: str,
        properties: DavProps,
        calendar_interface: InterfaceDavCalendar,
    ) -> None:
        super().__init__(
            path=DavPath.calendar_object(account=account, calendar_name=calendar_name, object_name=object_name),
            account=account,
        )
        self._calendar_name: str = calendar_name
        self._object_name: str = object_name
        self._properties: DavProps = properties
        self._calendar_interface: InterfaceDavCalendar = calendar_interface

    def content(self) -> DavContent:
        """Return the object as a VCALENDAR, with the entity tag of its properties, and the schedule tag of a
        scheduling object (RFC 6638 section 3.2.10)."""
        ics: str = self._calendar_interface.get_event_ics(
            calendar_name=self._calendar_name, object_name=self._object_name, object_url=self._url()
        )
        etag: DavPropValue = self._properties.values[DAV_GETETAG]
        if not isinstance(etag, DavText):
            raise BugException("getetag read without a text")
        schedule_tag: DavPropValue | None = self._properties.values.get(CALDAV_SCHEDULE_TAG)
        return DavContent(
            body=ics.encode("utf-8"),
            content_type=DAV_CALENDAR_CONTENT_TYPE,
            etag=etag.value,
            headers={"Schedule-Tag": schedule_tag.value} if isinstance(schedule_tag, DavText) else {},
        )

    def calendar_data(self, expand: DavTimeRange | None) -> str | None:
        """Return the VCALENDAR of the object, or of its instances over the time range of an expand, None without
        instance in that range. The time range of an expand has both bounds (CalendarDataRequestDeserializerElement).
        """
        if expand is None:
            return self._calendar_interface.get_event_ics(
                calendar_name=self._calendar_name, object_name=self._object_name, object_url=self._url()
            )
        if expand.start is None or expand.end is None:
            raise BugException("Expand read without both bounds")
        return self._calendar_interface.get_event_instances_ics(
            calendar_name=self._calendar_name,
            object_name=self._object_name,
            start=expand.start,
            end=expand.end,
            object_url=self._url(),
        )

    def write(self, body: bytes, media_type: str, charset: str | None, keep_answers: bool = False) -> None:
        """Replace the object by the iCalendar received (see read_body and InterfaceDavCalendar.update_event), keeping
        the answers of the attendees the server applied since the version the client read when asked.

        :raises DavPrivilegeException: when the calendar module refuses it for lack of rights, naming DAV:write-content
            on the object (RFC 3744 section 7.1.1)
        """
        ics: str = DavCalendarObjectResource.read_body(body=body, media_type=media_type, charset=charset)
        try:
            self._calendar_interface.update_event(
                calendar_name=self._calendar_name, object_name=self._object_name, body=ics, keep_answers=keep_answers
            )
        except RequestException as ex:
            if ex.error is not err.ERROR_CALENDAR_ACCESS_DENIED:
                raise
            raise DavPrivilegeException(
                error=ex.error, href=DavHref(path=self.path), privilege=DAV_WRITE_CONTENT
            ) from ex

    def post(self, body: bytes, media_type: str, charset: str | None) -> bytes:
        """Refuse a POST without action: an object receives only the actions on its files (see manage_file).

        :raises RequestException: ERROR_DAV_ACTION_INVALID
        """
        raise RequestException(error=err.ERROR_DAV_ACTION_INVALID)

    def manage_file(
        self, action: str, managed_id: str | None, body: bytes, media_type: str, filename: str
    ) -> str | None:
        """
        Add, replace or remove a file of the object (RFC 8607 section 3.3), for its organizer (see
        InterfaceDavCalendar).

        :param action: DAV_ATTACHMENT_ADD, DAV_ATTACHMENT_UPDATE or DAV_ATTACHMENT_REMOVE
        :type action: str
        :param managed_id: The key of the file to replace or to remove, None to add one
        :type managed_id: str | None
        :param body: The bytes of the file added or replacing
        :type body: bytes
        :param media_type: Their type, in lowercase without parameters (see DavRequest)
        :type media_type: str
        :param filename: The name of the file, from the Content-Disposition of the request, or empty
        :type filename: str
        :raises RequestException: ERROR_DAV_MANAGED_ID_INVALID for a key the object does not have, or the error of the
            calendar module
        :raises DavPrivilegeException: for an attendee or a user who may not modify the object, naming
            DAV:write-content on it (RFC 3744 section 7.1.1)
        :return: The key of the file added or replacing, None for a removal
        :rtype: str | None
        """
        try:
            if action == DAV_ATTACHMENT_ADD:
                return self._calendar_interface.create_event_file(
                    calendar_name=self._calendar_name,
                    object_name=self._object_name,
                    data=body,
                    filename=filename,
                    mime_type=media_type,
                )
            if action == DAV_ATTACHMENT_UPDATE:
                return self._calendar_interface.update_event_file(
                    calendar_name=self._calendar_name,
                    object_name=self._object_name,
                    file_key=managed_id or "",
                    data=body,
                    filename=filename,
                    mime_type=media_type,
                )
            self._calendar_interface.delete_event_file(
                calendar_name=self._calendar_name, object_name=self._object_name, file_key=managed_id or ""
            )
            return None
        except RequestException as ex:
            if ex.error is err.ERROR_CALENDAR_EVENT_FILE_NOT_FOUND:
                raise RequestException(error=err.ERROR_DAV_MANAGED_ID_INVALID) from ex
            if ex.error not in (err.ERROR_CALENDAR_NOT_ORGANIZER, err.ERROR_CALENDAR_ACCESS_DENIED):
                raise
            raise DavPrivilegeException(
                error=err.ERROR_CALENDAR_ACCESS_DENIED, href=DavHref(path=self.path), privilege=DAV_WRITE_CONTENT
            ) from ex

    def delete(self, reply: bool = True) -> None:
        """Delete the object, with all its events and tasks (see InterfaceDavCalendar.delete_event), with the reply of
        an attendee unless ``reply`` is False.

        :raises DavPrivilegeException: when the calendar module refuses it for lack of rights, naming DAV:unbind on
            the calendar of the object (RFC 3744 appendix B)
        """
        try:
            self._calendar_interface.delete_event(
                calendar_name=self._calendar_name, object_name=self._object_name, reply=reply
            )
        except RequestException as ex:
            if ex.error is not err.ERROR_CALENDAR_ACCESS_DENIED:
                raise
            calendar_path: str = DavPath.calendar(account=self._account, name=self._calendar_name)
            raise DavPrivilegeException(error=ex.error, href=DavHref(path=calendar_path), privilege=DAV_UNBIND) from ex

    def resources_matching(self, query: DavQueryRequest) -> list[DavResource]:
        """Return the object itself when the query selects it.

        :raises RequestException: ERROR_DAV_REPORT_NOT_SUPPORTED for a query other than calendar-query, refused before
            by reports()
        """
        if not isinstance(query, CalendarQueryRequest):
            raise RequestException(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED)
        matching: dict[str, DavProps] = self._calendar_interface.get_all_events_matching(
            calendar_name=self._calendar_name,
            calendar_filter=query.calendar_filter,
            timezone_ics=query.timezone,
            object_names=[self._object_name],
        )
        return [self] if self._object_name in matching else []

    def has_content(self) -> bool:
        return True

    def answered_by_creation(self) -> bool:
        """Return whether the client answers the invitation of the object by creating it again (see
        InterfaceDavCalendar.answers_by_creation)."""
        return self._calendar_interface.answers_by_creation(
            calendar_name=self._calendar_name, object_name=self._object_name
        )

    def lock(self) -> CacheLock:
        """Return the lock of the event of the object (see InterfaceDavCalendar.lock_event)."""
        return self._calendar_interface.lock_event(calendar_name=self._calendar_name, object_name=self._object_name)

    def schedules(self) -> bool:
        """Return whether the server sends the iMIP messages of the writes of the user (see
        InterfaceDavCalendar.schedules)."""
        return self._calendar_interface.schedules()

    def reports(self) -> tuple[DavName, ...]:
        return DAV_OBJECT_REPORTS

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        return dict(self._properties.values)

    def _url(self) -> str:
        """Return the absolute URL of the object, under which its files are served (see DavCalendarFileResource)."""
        return DavPath.url(account=self._account, path=self.path)

    def file_url(self, file_key: str) -> str:
        """Return the absolute URL of a file of the object, the one its ATTACH gives (see DavCalendarFileResource)."""
        return DavPath.url(
            account=self._account,
            path=DavPath.calendar_file(
                account=self._account,
                calendar_name=self._calendar_name,
                object_name=self._object_name,
                file_key=file_key,
            ),
        )

    def _resource_types(self) -> tuple[DavName, ...]:
        return ()

    @staticmethod
    def read_body(body: bytes, media_type: str, charset: str | None) -> str:
        """
        Return the iCalendar text of the body of a write, once its type, its charset and its size are accepted (RFC
        4791 section 5.3.2.1).

        :param body: The body of the request
        :type body: bytes
        :param media_type: The type of the body, in lowercase without its parameters
        :type media_type: str
        :param charset: The charset of the body, None for UTF-8 (RFC 5545 section 3.1.4)
        :type charset: str | None
        :raises RequestException: ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED for a type other than iCalendar or a charset
            other than UTF-8 and US-ASCII (RFC 5545 section 6), ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE for a body longer
            than MAX_EVENT_ICS_BYTES, ERROR_DAV_CALENDAR_DATA_INVALID for a body that is not text in its charset
        :return: The text of the body
        :rtype: str
        """
        encoding: str = ICAL_DEFAULT_CHARSET if charset is None else charset.lower()
        if media_type != CALDAV_CALENDAR_MEDIA_TYPE or encoding not in ICAL_CHARSETS:
            raise RequestException(error=err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED)
        if len(body) > MAX_EVENT_ICS_BYTES:
            raise RequestException(error=err.ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE)
        try:
            return body.decode(encoding)
        except UnicodeDecodeError as ex:
            raise RequestException(error=err.ERROR_DAV_CALENDAR_DATA_INVALID) from ex

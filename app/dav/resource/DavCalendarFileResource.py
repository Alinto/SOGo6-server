from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote

from app.dav.DavConst import DAV_FILE_HEADERS, DAV_FILE_METHODS
from app.dav.DavPath import DavPath
from app.dav.model.DavContent import DavContent
from app.dav.resource.DavResource import DavResource

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendarEventFile import InterfaceDavCalendarEventFile
    from app.manager.dav.protocol.model.DavFile import DavFile
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class DavCalendarFileResource(DavResource):
    """File of a calendar object (RFC 8607 managed attachment), served under the path of its object: the URL its
    ATTACH gives. It is only read, by whoever sees its event, with the rights of the calendar module: a key its event
    does not show is not found, a file whose bytes are gone answers 410. Never listed in its calendar.
    """

    def __init__(
        self,
        account: DavAccount,
        calendar_name: str,
        object_name: str,
        file_key: str,
        calendar_interface: InterfaceDavCalendarEventFile,
    ) -> None:
        super().__init__(
            path=DavPath.calendar_file(
                account=account, calendar_name=calendar_name, object_name=object_name, file_key=file_key
            ),
            account=account,
        )
        self._calendar_name: str = calendar_name
        self._object_name: str = object_name
        self._file_key: str = file_key
        self._calendar_interface: InterfaceDavCalendarEventFile = calendar_interface

    def content(self) -> DavContent:
        """Return the bytes of the file, with its type, its key as entity tag, a file under a key never changing, and
        the headers of a download (DAV_FILE_HEADERS), its name encoded (RFC 6266, RFC 5987).

        :raises RequestException: ERROR_CALENDAR_EVENT_FILE_NOT_FOUND for a key its event does not show,
            ERROR_CALENDAR_EVENT_FILE_GONE when its bytes are no longer stored
        """
        file: DavFile = self._calendar_interface.get_event_file(
            calendar_name=self._calendar_name, object_name=self._object_name, file_key=self._file_key
        )
        return DavContent(
            body=file.body,
            content_type=file.content_type,
            etag=f'"{file.key}"',
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.filename, safe='')}",
                **DAV_FILE_HEADERS,
            },
        )

    def methods(self) -> frozenset[str]:
        return DAV_FILE_METHODS

    def has_content(self) -> bool:
        return True

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        return {}

    def _resource_types(self) -> tuple[DavName, ...]:
        return ()

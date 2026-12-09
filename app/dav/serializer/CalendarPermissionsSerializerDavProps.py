from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_READ_FREE_BUSY,
    DAV_BIND,
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_READ,
    DAV_UNBIND,
    DAV_WRITE,
    DAV_WRITE_CONTENT,
    DAV_WRITE_PROPERTIES,
)
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavProps import DavProps
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.enums.CalendarShareLevel import CalendarShareLevel
from app.utils.serializer.Serializer import Serializer


class CalendarPermissionsSerializerDavProps(Serializer[CalendarPermissions, DavProps]):
    """Convert the permissions of the user on a calendar, as the calendar module resolves them, into the privileges of
    the user on its collection (current-user-privilege-set, RFC 3744 section 5.4)."""

    # Privileges DAV:write holds (RFC 3744 section 3.12), as DavCalendarResource defines them
    _WRITE_CONTAINED: frozenset[DavPrivilege] = frozenset(
        {DAV_WRITE_PROPERTIES, DAV_WRITE_CONTENT, DAV_BIND, DAV_UNBIND}
    )

    def serialize(self, data: CalendarPermissions) -> DavProps:
        """Return the privileges: reading, then writing the objects as the calendar module allows it. The properties
        of the calendar are written by a user who edits it and writes its content: Thunderbird shows a calendar
        writable when one of the writing privileges is granted, a subscription would not be read only. DAV:write,
        which holds the other writing privileges, is granted with all of them."""
        privileges: list[DavPrivilege] = [DAV_READ, CALDAV_READ_FREE_BUSY]
        levels: tuple[CalendarShareLevel, ...] = (data.public_level, data.confidential_level, data.private_level)
        writes: list[DavPrivilege] = []
        if CalendarShareLevel.MODIFY in levels:
            if data.can_edit_calendar:
                writes.append(DAV_WRITE_PROPERTIES)
            writes.append(DAV_WRITE_CONTENT)
        if data.can_create:
            writes.append(DAV_BIND)
        if data.can_delete:
            writes.append(DAV_UNBIND)
        if CalendarPermissionsSerializerDavProps._WRITE_CONTAINED <= set(writes):
            privileges.append(DAV_WRITE)
        return DavProps(values={DAV_CURRENT_USER_PRIVILEGE_SET: DavPrivilegeSet(privileges=tuple(privileges + writes))})

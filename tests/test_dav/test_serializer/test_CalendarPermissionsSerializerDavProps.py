"""Unit tests for CalendarPermissionsSerializerDavProps."""

import pytest

from app.dav.serializer.CalendarPermissionsSerializerDavProps import CalendarPermissionsSerializerDavProps
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavProps import DavProps
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.enums.CalendarShareLevel import CalendarShareLevel

PRIVILEGES = DavName(namespace="DAV:", name="current-user-privilege-set")
READ = (
    DavPrivilege(name=DavName(namespace="DAV:", name="read")),
    DavPrivilege(name=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="read-free-busy")),
)


def _permissions(level, can_create, can_delete, can_edit_calendar=False):
    return CalendarPermissions(
        public_level=CalendarShareLevel.VIEW_ALL,
        confidential_level=CalendarShareLevel.VIEW_ALL,
        private_level=level,
        can_create=can_create,
        can_delete=can_delete,
        can_edit_calendar=can_edit_calendar,
    )


# ========== Tests for serialize ==========


@pytest.mark.parametrize(
    "permissions, privileges",
    [
        # The owner writes the properties of a calendar whose content it writes, and so the whole calendar
        (
            CalendarPermissions.owner(),
            (
                DavPrivilege(name=DavName(namespace="DAV:", name="write")),
                DavPrivilege(name=DavName(namespace="DAV:", name="write-properties")),
                DavPrivilege(name=DavName(namespace="DAV:", name="write-content")),
                DavPrivilege(name=DavName(namespace="DAV:", name="bind")),
                DavPrivilege(name=DavName(namespace="DAV:", name="unbind")),
            ),
        ),
        # A subscription of the user: its properties are not written, Thunderbird would show it writable
        (_permissions(CalendarShareLevel.VIEW_ALL, False, False, can_edit_calendar=True), ()),
        (_permissions(CalendarShareLevel.VIEW_ALL, False, False), ()),
        (CalendarPermissions.denied(), ()),
        # Writing the events of one visibility class is writing the content of the calendar
        (
            _permissions(CalendarShareLevel.MODIFY, True, False),
            (
                DavPrivilege(name=DavName(namespace="DAV:", name="write-content")),
                DavPrivilege(name=DavName(namespace="DAV:", name="bind")),
            ),
        ),
        (
            _permissions(CalendarShareLevel.MODIFY_IF_ORG, False, True),
            (DavPrivilege(name=DavName(namespace="DAV:", name="unbind")),),
        ),
        # A calendar shared with every right on its events is not written whole
        (
            _permissions(CalendarShareLevel.MODIFY, True, True),
            (
                DavPrivilege(name=DavName(namespace="DAV:", name="write-content")),
                DavPrivilege(name=DavName(namespace="DAV:", name="bind")),
                DavPrivilege(name=DavName(namespace="DAV:", name="unbind")),
            ),
        ),
    ],
)
def test_serialize(permissions, privileges):
    assert CalendarPermissionsSerializerDavProps().serialize(permissions) == DavProps(
        values={PRIVILEGES: DavPrivilegeSet(privileges=READ + privileges)}
    )

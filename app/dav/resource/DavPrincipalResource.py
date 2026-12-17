from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavPath import DavPath
from app.dav.resource.DavAddressBookHomeResource import DavAddressBookHomeResource
from app.dav.resource.DavCalendarHomeResource import DavCalendarHomeResource
from app.dav.resource.DavResource import DavResource
from app.dav.serializer.UserSerializerDavProps import UserSerializerDavProps
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_HOME_SET,
    CALDAV_SCHEDULE_INBOX_URL,
    CALDAV_SCHEDULE_OUTBOX_URL,
    CARDDAV_ADDRESSBOOK_HOME_SET,
    CARDDAV_DIRECTORY_GATEWAY,
    DAV_COLLECTION,
    DAV_PRINCIPAL,
    DAV_PRINCIPAL_URL,
)
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
    from app.interface.contact.InterfaceDavContact import InterfaceDavContact
    from app.manager.dav.protocol.model.DavName import DavName
    from app.manager.dav.protocol.model.DavPropResponse import DavPropValue


class DavPrincipalResource(DavResource):
    """Principal of the account of the request (RFC 3744 section 2), locating its calendars and address books.

    It is also the collection holding the two homes. It keeps the calendar interface to build the home of the
    calendars, which lists them, and the contact interface, when given, to name the directories of the domain.
    """

    def __init__(
        self,
        account: DavAccount,
        calendar_interface: InterfaceDavCalendar,
        contact_interface: InterfaceDavContact | None = None,
    ) -> None:
        super().__init__(path=DavPath.principal(account), account=account)
        self._calendar_interface: InterfaceDavCalendar = calendar_interface
        self._contact_interface: InterfaceDavContact | None = contact_interface

    def schedules(self) -> bool:
        """Return whether the server sends the iMIP messages of the writes of the user (see
        InterfaceDavCalendar.schedules)."""
        return self._calendar_interface.schedules()

    def children(self) -> list[DavResource]:
        """Return the home of the calendars and the home of the address books, of the modules the account reaches (see
        DavAccount.access)."""
        homes: list[DavResource] = []
        if self._account.access.calendar:
            homes.append(DavCalendarHomeResource(account=self._account, calendar_interface=self._calendar_interface))
        if self._account.access.contact:
            homes.append(DavAddressBookHomeResource(account=self._account))
        return homes

    def _own_properties(self) -> dict[DavName, DavPropValue]:
        """Return the paths of the principal and of its homes, the one of the address books when the domain serves
        CardDAV, with the directory gateway when it has directories, then the properties of the user. A home, and the
        scheduling collections of the calendars, only for a module the account reaches (see DavAccount.access). The
        paths are the ones of the account, with the alias of its login and the root of the request: a client following
        them stays on that account."""
        calendars: bool = self._account.access.calendar
        properties: dict[DavName, DavPropValue] = {
            # One per root and alias, as every path of the tree, where RFC 3744 section 4.2 asks for a single one: it
            # identifies the principal in the ACL requests, which are not served
            DAV_PRINCIPAL_URL: DavHrefs(hrefs=(DavHref(path=self.path),)),
        }
        if calendars:
            properties[CALDAV_CALENDAR_HOME_SET] = DavHrefs(hrefs=(DavHref(path=DavPath.calendar_home(self._account)),))
        properties[CARDDAV_ADDRESSBOOK_HOME_SET] = DavHrefs(
            hrefs=(DavHref(path=DavPath.addressbook_home(self._account)),)
        )
        if calendars and self.schedules():
            # Only while the server sends the invitations of the user (see DavResourceResolver)
            properties[CALDAV_SCHEDULE_OUTBOX_URL] = DavHrefs(
                hrefs=(DavHref(path=DavPath.schedule_outbox(self._account)),)
            )
            properties[CALDAV_SCHEDULE_INBOX_URL] = DavHrefs(
                hrefs=(DavHref(path=DavPath.schedule_inbox(self._account)),)
            )
        if not self._account.access.contact or (
            self._contact_interface is not None and not self._contact_interface.serves()
        ):
            # A user without the contact module, or a domain that does not serve CardDAV
            del properties[CARDDAV_ADDRESSBOOK_HOME_SET]
        elif self._contact_interface is not None and self._contact_interface.get_all_directories():
            properties[CARDDAV_DIRECTORY_GATEWAY] = DavHrefs(
                hrefs=tuple(
                    DavHref(path=DavPath.addressbook(account=self._account, name=name))
                    for name in self._contact_interface.get_all_directories()
                )
            )
        properties.update(UserSerializerDavProps().serialize(self._account.user).values)
        return properties

    def _resource_types(self) -> tuple[DavName, ...]:
        return (DAV_COLLECTION, DAV_PRINCIPAL)

from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_FILE_KEY, DAV_FREEBUSY_NAME
from app.dav.DavPath import DavPath
from app.dav.resource.DavAddressBookHomeResource import DavAddressBookHomeResource
from app.dav.resource.DavAddressBookResource import DavAddressBookResource
from app.dav.resource.DavAddressObjectResource import DavAddressObjectResource
from app.dav.resource.DavCalendarFileResource import DavCalendarFileResource
from app.dav.resource.DavCalendarHomeResource import DavCalendarHomeResource
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.dav.resource.DavFreeBusyResource import DavFreeBusyResource
from app.dav.resource.DavPrincipalResource import DavPrincipalResource
from app.dav.resource.DavRootResource import DavRootResource
from app.dav.resource.DavScheduleInboxResource import DavScheduleInboxResource
from app.dav.resource.DavScheduleOutboxResource import DavScheduleOutboxResource
from app.dav.serializer.CalCalendarDeserializerDavProps import CalCalendarDeserializerDavProps
from app.dav.serializer.CalCalendarSerializerDavProps import CalCalendarSerializerDavProps
from app.dav.serializer.CalEventsSerializerDavProps import CalEventsSerializerDavProps
from app.dav.serializer.CardAddressBookDeserializerDavProps import CardAddressBookDeserializerDavProps
from app.dav.serializer.CardAddressBookSerializerDavProps import CardAddressBookSerializerDavProps
from app.dav.serializer.CardContactSerializerDavProps import CardContactSerializerDavProps
from app.dav.serializer.CardListSerializerDavProps import CardListSerializerDavProps
from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
from app.interface.calendar.InterfaceDavCalendarApple import InterfaceDavCalendarApple
from app.interface.calendar.InterfaceDavCalendarOutlook import InterfaceDavCalendarOutlook
from app.interface.calendar.InterfaceDavCalendarThunderbird import InterfaceDavCalendarThunderbird
from app.interface.contact.InterfaceDavContact import InterfaceDavContact
from app.interface.contact.InterfaceDavContactApple import InterfaceDavContactApple
from app.interface.contact.InterfaceDavContactMacos import InterfaceDavContactMacos
from app.manager.dav.DavConst import DAV_DEFAULT_COLLECTION
from app.manager.dav.protocol.model.enums.DavClient import DavClient
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.strings import lower_addresses

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount
    from app.dav.model.DavContext import DavContext
    from app.dav.resource.DavResource import DavResource
    from app.manager.dav.protocol.model.DavProps import DavProps


class DavResourceResolver:
    """Find the resource a request path targets, in the DAV tree of the account of the request (see DavPath).

    The calendar interface is built for every request from its context: the root and the principal need it to build
    their members, down to the home of the calendars. The interfaces are given the choices of the DAV server: the
    serializers of the properties of a calendar, a calendar object, an address book and its contacts and lists, the
    deserializer of the properties of a calendar, and the name of the default calendar and address book in the paths.
    A client of a vendor that departs from the RFCs is served by the subclass of its vendor, the others by
    InterfaceDavCalendar and InterfaceDavContact. The contact interface is built for the principal and the paths of the
    address books only.
    """

    _CALENDAR_INTERFACES: dict[DavClient, type[InterfaceDavCalendar]] = {
        DavClient.APPLE: InterfaceDavCalendarApple,
        DavClient.OUTLOOK: InterfaceDavCalendarOutlook,
        DavClient.THUNDERBIRD: InterfaceDavCalendarThunderbird,
    }
    _CONTACT_INTERFACES: dict[DavClient, type[InterfaceDavContact]] = {
        DavClient.APPLE: InterfaceDavContactApple,
        DavClient.APPLE_CONTACTS: InterfaceDavContactMacos,
    }

    @staticmethod
    def resolve(path: str, context: DavContext) -> DavResource:  # pylint: disable=too-many-return-statements
        """
        Return the resource targeted by a path.

        :param path: The path relative to the DAV root, percent-decoded, with or without its final "/"
        :type path: str
        :param context: The context of the request, with its account: the authenticated user, the alias of its
            login and the DAV root the request went through
        :type context: DavContext
        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown path, or a path of another
            account (another user, or another alias), whose existence is not disclosed; the busy time of an address
            (<address>/freebusy.ifb) being the only path out of the account. Also for the calendars and the busy time
            of an account without the calendar module, and the address books of an account without the contact module
            (see DavAccount.access)
        :return: The resource
        :rtype: DavResource
        """
        account: DavAccount = context.account
        normalized: str = DavPath.normalize(path=path, account=account)
        interface_class: type[InterfaceDavCalendar] = DavResourceResolver._CALENDAR_INTERFACES.get(
            context.client, InterfaceDavCalendar
        )
        calendar_interface: InterfaceDavCalendar = interface_class(
            process_setting=context.process_settings,
            user=account.user,
            user_domain_settings=context.user_domain_settings,
            cache=context.cache,
            calendar_serializer=CalCalendarSerializerDavProps(),
            calendar_deserializer=CalCalendarDeserializerDavProps(),
            events_serializer=CalEventsSerializerDavProps(
                owner=lower_addresses(account.user.mail, *account.user.extra_mail)
            ),
            default_calendar_name=DAV_DEFAULT_COLLECTION,
        )
        # The busy time of any address of the server, which is no path of the account (see DavFreeBusyResource)
        segments: list[str] = [segment for segment in path.split("/") if segment]
        if len(segments) == 2 and segments[1] == DAV_FREEBUSY_NAME:
            DavResourceResolver._require_access(account.access.calendar)
            return DavFreeBusyResource(account=account, address=segments[0], calendar_interface=calendar_interface)
        calendar_home: str = DavPath.calendar_home(account)
        if normalized == account.root:
            return DavRootResource(account=account, calendar_interface=calendar_interface)
        if normalized == DavPath.principal(account):
            return DavPrincipalResource(
                account=account,
                calendar_interface=calendar_interface,
                contact_interface=DavResourceResolver._contact_interface(context),
            )
        if normalized.startswith(calendar_home):
            DavResourceResolver._require_access(account.access.calendar)
        if normalized == calendar_home:
            return DavCalendarHomeResource(account=account, calendar_interface=calendar_interface)
        if normalized in (DavPath.schedule_outbox(account), DavPath.schedule_inbox(account)):
            return DavResourceResolver._resolve_schedule_box(
                path=normalized, account=account, calendar_interface=calendar_interface
            )
        if normalized.startswith(calendar_home):
            return DavResourceResolver._resolve_calendar(
                path=normalized.removesuffix("/"), account=account, calendar_interface=calendar_interface
            )
        addressbook_home: str = DavPath.addressbook_home(account)
        if normalized.startswith(addressbook_home):
            DavResourceResolver._require_access(account.access.contact)
            contact_interface: InterfaceDavContact = DavResourceResolver._contact_interface(context)
            if not contact_interface.serves():
                raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
            if normalized == addressbook_home:
                return DavAddressBookHomeResource(account=account, contact_interface=contact_interface)
            return DavResourceResolver._resolve_addressbook(
                path=normalized.removesuffix("/"), account=account, contact_interface=contact_interface
            )
        raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)

    @staticmethod
    def find(path: str, context: DavContext) -> DavResource | None:
        """Return the resource targeted by a path as resolve, or None for an unknown path."""
        try:
            return DavResourceResolver.resolve(path=path, context=context)
        except RequestException as ex:
            if ex.error is not err.ERROR_DAV_RESOURCE_NOT_FOUND:
                raise
            return None

    @staticmethod
    def _require_access(allowed: bool) -> None:
        """Refuse a path of a module the domain or the user source of the user refuses it (see DavAccount.access), as
        an unknown path.

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND when the access to the module is not allowed
        """
        if not allowed:
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)

    @staticmethod
    def _resolve_schedule_box(
        path: str, account: DavAccount, calendar_interface: InterfaceDavCalendar
    ) -> DavScheduleOutboxResource | DavScheduleInboxResource:
        """Return the scheduling outbox or inbox of a path, which exist only while the server sends the invitations
        of the user: a client sending them itself could take an outbox for explicit scheduling (RFC 6638 section 2).

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND while the user sends its invitations itself
        """
        if not calendar_interface.schedules():
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        if path == DavPath.schedule_outbox(account):
            return DavScheduleOutboxResource(account=account, calendar_interface=calendar_interface)
        return DavScheduleInboxResource(account=account, calendar_interface=calendar_interface)

    @staticmethod
    def _resolve_calendar(
        path: str, account: DavAccount, calendar_interface: InterfaceDavCalendar
    ) -> DavCalendarResource | DavCalendarObjectResource | DavCalendarFileResource:
        """Return the calendar, the object of a calendar or a file of an object, of a path below the home of the
        calendars, without its final "/": the home followed by "<calendar>", "<calendar>/<object>" or
        "<calendar>/<object>/<key>", the key of a file being a UUID (see InterfaceDavCalendar.get_calendar).

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown calendar or object, or a deeper path
        """
        segments: list[str] = path.removeprefix(DavPath.calendar_home(account)).split("/")
        if len(segments) == 1:
            return DavCalendarResource(
                account=account,
                name=segments[0],
                properties=calendar_interface.get_calendar(segments[0]),
                calendar_interface=calendar_interface,
            )
        if len(segments) == 2:
            object_name: str | None = DavPath.calendar_object_name(
                account=account, calendar_name=segments[0], path=path
            )
            if object_name is not None:
                object_properties: DavProps | None = calendar_interface.get_event(
                    calendar_name=segments[0], object_name=object_name
                )
                if object_properties is not None:
                    return DavCalendarObjectResource(
                        account=account,
                        calendar_name=segments[0],
                        object_name=object_name,
                        properties=object_properties,
                        calendar_interface=calendar_interface,
                    )
        if len(segments) == 3 and DAV_FILE_KEY.fullmatch(segments[2]):
            file_object_name: str | None = DavPath.calendar_object_name(
                account=account, calendar_name=segments[0], path=path.rpartition("/")[0]
            )
            if (
                file_object_name is not None
                and calendar_interface.get_event(calendar_name=segments[0], object_name=file_object_name) is not None
            ):
                return DavCalendarFileResource(
                    account=account,
                    calendar_name=segments[0],
                    object_name=file_object_name,
                    file_key=segments[2],
                    calendar_interface=calendar_interface,
                )
        raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)

    @staticmethod
    def _contact_interface(context: DavContext) -> InterfaceDavContact:
        """Return the contact interface of a request, of the class of its client, built for the paths of the
        principal, which names the directories, and of the address books only: the other ones do not read them."""
        interface_class: type[InterfaceDavContact] = DavResourceResolver._CONTACT_INTERFACES.get(
            context.client, InterfaceDavContact
        )
        return interface_class(
            process_setting=context.process_settings,
            user=context.account.user,
            user_domain_settings=context.user_domain_settings,
            cache=context.cache,
            addressbook_serializer=CardAddressBookSerializerDavProps(),
            addressbook_deserializer=CardAddressBookDeserializerDavProps(),
            contact_serializer=CardContactSerializerDavProps(),
            list_serializer=CardListSerializerDavProps(),
            default_addressbook_name=DAV_DEFAULT_COLLECTION,
            addressbook_alias=context.account.alias,
        )

    @staticmethod
    def _resolve_addressbook(
        path: str, account: DavAccount, contact_interface: InterfaceDavContact
    ) -> DavAddressBookResource | DavAddressObjectResource:
        """Return the address book or the object of an address book of a path below the home of the address books,
        without its final "/": the home followed by "<address book>" or "<address book>/<object>".

        :raises RequestException: ERROR_DAV_RESOURCE_NOT_FOUND for an unknown address book or object, or a deeper
            path
        """
        segments: list[str] = path.removeprefix(DavPath.addressbook_home(account)).split("/")
        if len(segments) == 1:
            return DavAddressBookResource(
                account=account,
                name=segments[0],
                properties=contact_interface.get_addressbook(segments[0]),
                contact_interface=contact_interface,
            )
        if len(segments) == 2:
            object_name: str | None = DavPath.addressbook_object_name(
                account=account, addressbook_name=segments[0], path=path
            )
            if object_name is not None:
                object_properties: DavProps | None = contact_interface.get_contact(
                    addressbook_name=segments[0], object_name=object_name
                )
                if object_properties is not None:
                    return DavAddressObjectResource(
                        account=account,
                        addressbook_name=segments[0],
                        object_name=object_name,
                        properties=object_properties,
                        contact_interface=contact_interface,
                    )
        raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)

from __future__ import annotations
from typing import TYPE_CHECKING
from urllib.parse import quote, unquote

from app.dav.DavConst import (
    DAV_ACCOUNT_ALIAS_SEPARATOR,
    DAV_ADDRESS_OBJECT_EXTENSION,
    DAV_ADDRESSBOOK_HOME,
    DAV_CALENDAR_HOME,
    DAV_CALENDAR_OBJECT_EXTENSION,
    DAV_FREEBUSY_NAME,
    DAV_SCHEDULE_INBOX,
    DAV_SCHEDULE_OUTBOX,
)
from app.manager.dav.protocol.DavProtocolConst import DAV_PATH_SAFE
from app.module.calendar.CalendarConst import MAX_EVENT_OBJECT_NAME_LENGTH
from app.module.contact.ContactConst import MAX_CONTACT_OBJECT_NAME_LENGTH
from app.utils.strings import lower_login_domain

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount


class DavPath:
    """Paths of the DAV tree of an account, absolute, not percent-encoded, ending with "/" for a collection:

    <root>                                      root
    <root><account>/                            principal
    <root><account>/Calendar/                   home of the calendars
    <root><account>/Calendar/<name>/            calendar
    <root><account>/Calendar/<name>/<object>    object of a calendar
    <root><account>/Calendar/<name>/<object>/<key>   file of an object (RFC 8607 managed attachment)
    <root><account>/Contacts/                   home of the address books
    <root><account>/Contacts/<name>/            address book
    <root><account>/Contacts/<name>/<object>    address object of an address book, a contact or a list
    <root><address>/freebusy.ifb                busy time of an address, of any account (see DavFreeBusyResource)

    <root> is the DAV root the request went through: "/dav/", or "/SOGo/dav/" for the clients set up on SOGo 5.
    <account> is the login of the user, followed by "!<alias>" for an account signed in with an alias. <name> is
    "personal" for the default calendar, as on SOGo 5, and the key of the calendar for the other ones; a calendar
    shared with the user is prefixed with its owner, as SOGo 5 names a subscribed folder (see
    InterfaceDavCalendar._calendar_name), as "bob_A_example_D_org_personal". <object> is the
    name of the object kept by the calendar module, the one the client that created it gave it or its UID followed by
    ".ics", with "%" and "/" written "%25" and "%2F": a path reaches the server percent-decoded, and a "/" of a name
    would read as a new segment. The address books are named as the calendars, the default one "personal", and their
    objects as the objects of the calendars, with ".vcf" instead of ".ics".
    """

    @staticmethod
    def normalize(path: str, account: DavAccount) -> str:
        """Return a request path in the form of the paths built here, to compare them: under the root of the
        account, without empty segment, ending with "/". The account is read as the Basic login: the domain of the
        login is lowered, its alias is kept as is.

        :param path: The path relative to the DAV root, percent-decoded, with or without its final "/"
        :type path: str
        :param account: The account of the request, whose root the request went through
        :type account: DavAccount
        :return: The normalized path
        :rtype: str
        """
        segments: list[str] = [segment for segment in path.split("/") if segment]
        if segments:
            login, separator, account_alias = segments[0].partition(DAV_ACCOUNT_ALIAS_SEPARATOR)
            segments[0] = lower_login_domain(login) + separator + account_alias
        return account.root + "".join(f"{segment}/" for segment in segments)

    @staticmethod
    def principal(account: DavAccount) -> str:
        """Return the path of the principal of an account, with the alias of its login if any."""
        segment: str = account.user.uid
        if account.alias is not None:
            segment += DAV_ACCOUNT_ALIAS_SEPARATOR + account.alias
        return f"{account.root}{segment}/"

    @staticmethod
    def calendar_home(account: DavAccount) -> str:
        """Return the path of the home of the calendars of an account."""
        return f"{DavPath.principal(account)}{DAV_CALENDAR_HOME}/"

    @staticmethod
    def schedule_outbox(account: DavAccount) -> str:
        """Return the path of the scheduling outbox of an account, in the home of its calendars (RFC 6638 section
        2.1)."""
        return f"{DavPath.calendar_home(account)}{DAV_SCHEDULE_OUTBOX}/"

    @staticmethod
    def schedule_inbox(account: DavAccount) -> str:
        """Return the path of the scheduling inbox of an account, in the home of its calendars (RFC 6638 section
        2.2)."""
        return f"{DavPath.calendar_home(account)}{DAV_SCHEDULE_INBOX}/"

    @staticmethod
    def addressbook_home(account: DavAccount) -> str:
        """Return the path of the home of the address books of an account."""
        return f"{DavPath.principal(account)}{DAV_ADDRESSBOOK_HOME}/"

    @staticmethod
    def addressbook(account: DavAccount, name: str) -> str:
        """Return the path of an address book of an account, from its name in the path."""
        return f"{DavPath.addressbook_home(account)}{name}/"

    @staticmethod
    def addressbook_object_name(account: DavAccount, addressbook_name: str, path: str) -> str | None:
        """Return the name of the object of an address book a path names, the path being built as
        addressbook_object builds it, or None for another path or a name longer than an object can hold."""
        return DavPath._member_name(
            collection=DavPath.addressbook(account=account, name=addressbook_name),
            path=path,
            extension=DAV_ADDRESS_OBJECT_EXTENSION,
            max_length=MAX_CONTACT_OBJECT_NAME_LENGTH,
        )

    @staticmethod
    def addressbook_object(account: DavAccount, addressbook_name: str, object_name: str) -> str:
        """Return the path of an address object of an address book of an account, from the name of the address book
        and the name of the object."""
        return DavPath._member_path(
            collection=DavPath.addressbook(account=account, name=addressbook_name), name=object_name
        )

    @staticmethod
    def calendar(account: DavAccount, name: str) -> str:
        """Return the path of a calendar of an account, from its name in the path."""
        return f"{DavPath.calendar_home(account)}{name}/"

    @staticmethod
    def calendar_object_name(account: DavAccount, calendar_name: str, path: str) -> str | None:
        """Return the name of the object of a calendar a path names, the path being built as calendar_object builds
        it, or None for another path or a name longer than an object can hold."""
        return DavPath._member_name(
            collection=DavPath.calendar(account=account, name=calendar_name),
            path=path,
            extension=DAV_CALENDAR_OBJECT_EXTENSION,
            max_length=MAX_EVENT_OBJECT_NAME_LENGTH,
        )

    @staticmethod
    def calendar_object(account: DavAccount, calendar_name: str, object_name: str) -> str:
        """Return the path of an object of a calendar of an account, from the name of the calendar and the name of
        the object."""
        return DavPath._member_path(collection=DavPath.calendar(account=account, name=calendar_name), name=object_name)

    @staticmethod
    def freebusy(account: DavAccount, address: str) -> str:
        """Return the path of the busy time of an address, under the root of an account (see DavFreeBusyResource)."""
        return f"{account.root}{address}/{DAV_FREEBUSY_NAME}"

    @staticmethod
    def calendar_file(account: DavAccount, calendar_name: str, object_name: str, file_key: str) -> str:
        """Return the path of a file of an object of a calendar of an account, under the path of the object."""
        calendar_object: str = DavPath.calendar_object(
            account=account, calendar_name=calendar_name, object_name=object_name
        )
        return f"{calendar_object}/{file_key}"

    @staticmethod
    def _member_name(collection: str, path: str, extension: str, max_length: int) -> str | None:
        """Return the name of the object of a collection a path names, built as _member_path builds it, or None for
        another path, a name without the extension of the objects or longer than an object can hold."""
        name: str = path.removeprefix(collection)
        if not path.startswith(collection) or "/" in name or not name.endswith(extension):
            return None
        object_name: str = unquote(name)
        if object_name == extension or len(object_name) > max_length:
            return None
        return object_name

    @staticmethod
    def _member_path(collection: str, name: str) -> str:
        """Return the path of an object of a collection, its name with "%" and "/" written "%25" and "%2F"."""
        return collection + name.replace("%", "%25").replace("/", "%2F")

    @staticmethod
    def url(account: DavAccount, path: str) -> str:
        """Return the absolute URL of a path of the tree of an account: the origin of its request, then the path
        percent-encoded as an href."""
        return f"{account.origin}{quote(path, safe=DAV_PATH_SAFE)}"

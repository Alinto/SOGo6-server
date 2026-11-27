from __future__ import annotations
from typing import TYPE_CHECKING

from app.dav.DavConst import DAV_ACCOUNT_ALIAS_SEPARATOR, DAV_ADDRESSBOOK_HOME, DAV_CALENDAR_HOME
from app.utils.strings import lower_login_domain

if TYPE_CHECKING:
    from app.dav.model.DavAccount import DavAccount


class DavPath:
    """Paths of the DAV tree of an account, absolute, not percent-encoded and ending with "/":

    <root>                             root
    <root><account>/                   principal
    <root><account>/Calendar/          home of the calendars
    <root><account>/Calendar/<name>/   calendar
    <root><account>/Contacts/          home of the address books

    <root> is the DAV root the request went through: "/dav/", or "/SOGo/dav/" for the clients set up on SOGo 5.
    <account> is the login of the user, followed by "!<alias>" for an account signed in with an alias. <name> is
    "personal" for the default calendar, as on SOGo 5, and the key of the calendar for the other ones.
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
    def addressbook_home(account: DavAccount) -> str:
        """Return the path of the home of the address books of an account."""
        return f"{DavPath.principal(account)}{DAV_ADDRESSBOOK_HOME}/"

    @staticmethod
    def calendar(account: DavAccount, name: str) -> str:
        """Return the path of a calendar of an account, from its name in the path."""
        return f"{DavPath.calendar_home(account)}{name}/"

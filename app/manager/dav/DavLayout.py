from __future__ import annotations

from app.manager.dav.DavConst import DAV_ACCOUNT_ALIAS_SEPARATOR, DAV_DEFAULT_COLLECTION
from app.utils.strings import sogo5_identifier


class DavLayout:
    """Names of the DAV tree of SOGo, shared by the DAV server and by what configures its clients: the login and the
    principal of an account, and the name of an address book in its path, as SOGo 5 named them so that a client set
    up on SOGo 5 keeps its URLs (see DavConst)."""

    @staticmethod
    def account_login(login: str, alias: str | None) -> str:
        """Return the login of an account: the login of the user, followed by the alias of an account alias."""
        return login if alias is None else f"{login}{DAV_ACCOUNT_ALIAS_SEPARATOR}{alias}"

    @staticmethod
    def principal_path(root: str, login: str, alias: str | None) -> str:
        """Return the path of the principal of an account under a DAV root, with the alias of its login if any."""
        return f"{root}{DavLayout.account_login(login=login, alias=alias)}/"

    @staticmethod
    def addressbook_name(  # pylint: disable=too-many-arguments
        key: str,
        is_default: bool,
        owner_uid: str,
        user_uid: str,
        is_directory: bool,
        default_name: str = DAV_DEFAULT_COLLECTION,
    ) -> str:
        """Return the name of an address book in its path: the key of its source for a directory, the default name for
        the default address book, its key otherwise. The name of an address book shared with the user starts with its
        owner, as SOGo 5 names a subscribed folder.

        :param key: The key of the address book, or of the source of a directory
        :type key: str
        :param is_default: Whether it is the default address book of its owner
        :type is_default: bool
        :param owner_uid: The uid of its owner
        :type owner_uid: str
        :param user_uid: The uid of the user the path is built for
        :type user_uid: str
        :param is_directory: Whether it is a directory of the domain
        :type is_directory: bool
        :param default_name: The name of a default address book
        :type default_name: str
        :return: The name of the address book in its path
        :rtype: str
        """
        if is_directory:
            return key
        name: str = default_name if is_default else key
        if owner_uid == user_uid:
            return name
        return f"{sogo5_identifier(owner_uid)}_{name}"

from __future__ import annotations

from typing import TYPE_CHECKING

from app.module.contact.acl.ContactAclEngine import ContactAclEngine

if TYPE_CHECKING:
    from app.auth.User import User
    from app.factory.share.RepositoryAcl import AclEntry
    from app.module.contact.addressbook.AddressBookProcessor import AddressBookProcessor


class AddressBookShareProcessor:
    """The shares of an address book its owner grants."""

    def __init__(self, acl: ContactAclEngine, addressbooks: AddressBookProcessor) -> None:
        self._acl: ContactAclEngine = acl
        self._addressbooks: AddressBookProcessor = addressbooks

    def get_addressbook_share(self, user: User, key: str) -> list[AclEntry]:
        """Return all ACL entries (one per user) granted on the address book identified by key.

        The caller must be the owner of the address book.
        """
        return self._acl.get_shares(self._addressbooks.require_owned_addressbook(user, key).addressbook)

    def grant_addressbook_share(self, user: User, key: str, target_uids: list[str]) -> list[AclEntry]:
        """Grant full permissions on the address book to one or several users.

        :param user: the acting user, must own the address book.
        :param key: opaque key of the address book to share.
        :param target_uids: uids to grant full permissions to.
        :raises RequestException: ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND if the address book does not
            exist; ERROR_CONTACT_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.grant_full_shares(
            self._addressbooks.require_owned_addressbook(user, key).addressbook, target_uids,
        )

    def patch_addressbook_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """Grant or update rights for one or several users, leaving other existing shares untouched.

        :param user: the acting user, must own the address book.
        :param key: opaque key of the address book to share.
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries to upsert.
        :raises RequestException: ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND if the address book does not
            exist; ERROR_CONTACT_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.upsert_shares(self._addressbooks.require_owned_addressbook(user, key).addressbook, users)

    def put_addressbook_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """Replace all existing shares on the address book with exactly the given users' rights.

        Any user currently shared with but absent from ``users`` is revoked.

        :param user: the acting user, must own the address book.
        :param key: opaque key of the address book to share.
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries; becomes the full set of shares.
        :raises RequestException: ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND if the address book does not
            exist; ERROR_CONTACT_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.replace_shares(self._addressbooks.require_owned_addressbook(user, key).addressbook, users)

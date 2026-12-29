from __future__ import annotations

from typing import TYPE_CHECKING

from app.factory.share.shareContact import FULL_MODIFY_RIGHTS, RIGHT_VIEW
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.auth.User import User
    from app.factory.share.RepositoryAcl import AclEntry
    from app.factory.share.anyone_scope import AnyoneScope
    from app.factory.share.shareContact import ShareContact
    from app.module.contact.model.CardAddressBook import CardAddressBook


class ContactAclEngine:
    """Resolves and enforces address book permissions.

    Centralizes contact ACL logic. Each action checks the right it actually needs (the names of
    the rights blob: can_view, can_create_objects, can_edit_objects, can_erase_objects), like
    the calendar engine keeps can_create / can_delete apart. The owner holds every right; a
    non-owner's rights come from the sogo6_acl-backed ``ShareContact``, which the engine alone holds:
    it also manages the shares of a book and finds the books shared with a user.
    """

    def __init__(self, share: ShareContact) -> None:
        self._share: ShareContact = share

    def set_anyone_scope(self, scope: AnyoneScope | None) -> None:
        """Give the scope of the user of the request: the "anyone" shares of the owners they can see in the address
        book apply to them (see Share.set_anyone_scope). Without it, "anyone" grants nothing."""
        self._share.set_anyone_scope(scope)

    def has_right(self, addressbook: CardAddressBook, user: User, right: str) -> bool:
        """Return True if the acting user holds the named right on the address book.

        The owner holds every right on their own books. A non-owner's rights come from the
        sogo6_acl entry granted on this book (see ShareContact.get_user_or_anyone), or are
        denied when none exists.
        """
        if addressbook.user_uid == user.uid:
            return True
        if addressbook.key is None:
            return False
        return self._share.has_right(user.uid, addressbook.key, right)

    def check_permission(self, addressbook: CardAddressBook, user: User, *rights: str) -> None:
        """Raise ERROR_CONTACT_ACCESS_DENIED unless the acting user holds every one of ``rights``."""
        if not all(self.has_right(addressbook, user, right) for right in rights):
            raise RequestException(error=err.ERROR_CONTACT_ACCESS_DENIED)

    def has_view_right(self, addressbook: CardAddressBook, user_uid: str) -> bool:
        """True when a user sees an address book (can_view): its owner always, another user through their share,
        their own or the "anyone" one when it reaches them (see ShareContact.get_user_or_anyone). Takes the uid of the
        user, as the sources know it."""
        if addressbook.user_uid == user_uid:
            return True
        return self._share.has_right(user_uid, addressbook.require_key, RIGHT_VIEW)

    def get_rights(self, user: User, book: CardAddressBook) -> dict[str, bool]:
        """Return the rights of the acting user on an address book, one flag per right of a share (can_view,
        can_create_objects, can_edit_objects, can_erase_objects): every right for the owner, else the ones of the
        user's sogo6_acl entry (their own, or the "anyone" one), each flag defaulting to False; no entry means no right
        at all."""
        if book.user_uid == user.uid:
            return dict(FULL_MODIFY_RIGHTS)
        entry: AclEntry | None = self._share.get_user_or_anyone(user.uid, book.require_key)
        stored: dict = entry.rights if entry is not None else {}
        return {name: bool(stored.get(name, False)) for name in FULL_MODIFY_RIGHTS}

    def get_keys_shared_with(self, user_uid: str, owner_uid: str | None = None) -> list[str]:
        """Return the keys of the address books shared with a user: without owner_uid, the ones shared with them by
        name (see Share.get_shared_with); with owner_uid, the ones of that owner, shared by name or with "anyone" when
        it reaches the user (see Share.get_shared_by)."""
        entries: list[AclEntry] = (
            self._share.get_shared_with(user_uid)
            if owner_uid is None
            else self._share.get_shared_by(owner_uid, user_uid)
        )
        return [entry.key for entry in entries]

    def is_shared_with(self, user_uid: str, key: str) -> bool:
        """True when an address book is shared with a user, by a share of their own or with "anyone" when it reaches
        them (see ShareContact.get_user_or_anyone), whatever the rights it gives."""
        return self._share.get_user_or_anyone(user_uid, key) is not None

    @staticmethod
    def check_owner(user: User, book: CardAddressBook) -> None:
        """Raise ERROR_CONTACT_ACCESS_DENIED unless the user owns the address book: only its owner manages its shares,
        renames it for everyone or deletes it."""
        if book.user_uid != user.uid:
            raise RequestException(error=err.ERROR_CONTACT_ACCESS_DENIED)

    def get_shares(self, book: CardAddressBook) -> list[AclEntry]:
        """Return the entries (one per user) granted on an address book."""
        return self._share.get_permissions(book.require_key)

    def grant_full_shares(self, book: CardAddressBook, target_uids: list[str]) -> list[AclEntry]:
        """Grant every right on an address book to each user, and return its entries.

        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF for the owner of the address book
        """
        key: str = book.require_key
        for target_uid in target_uids:
            self._share.add_permissions(
                for_user=target_uid, on_key=key, owner=book.user_uid, rights=dict(FULL_MODIFY_RIGHTS)
            )
        return self._share.get_permissions(key)

    def upsert_shares(self, book: CardAddressBook, users: list[dict]) -> list[AclEntry]:
        """Grant or update the rights of each user (``{"uid": ..., "rights": {...}}``) on an address book, leaving the
        other shares untouched, and return its entries.

        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF for the owner of the address book
        """
        key: str = book.require_key
        for entry in users:
            self._share.add_permissions(for_user=entry["uid"], on_key=key, owner=book.user_uid, rights=entry["rights"])
        return self._share.get_permissions(key)

    def replace_shares(self, book: CardAddressBook, users: list[dict]) -> list[AclEntry]:
        """Make the given rights the only shares of an address book: a user left out loses their share (see
        upsert_shares).

        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF for the owner of the address book
        """
        key: str = book.require_key
        new_uids: set[str] = {entry["uid"] for entry in users}
        for existing in self._share.get_permissions(key):
            if existing.to_user not in new_uids:
                self._share.remove_permissions(existing.to_user, key)
        return self.upsert_shares(book, users)

    def remove_all_shares(self, book: CardAddressBook) -> list[str]:
        """Remove every share of an address book and return the users that had one: "anyone" is no user, it has no
        subscription to clean up."""
        key: str = book.require_key
        shared_uids: list[str] = [
            entry.to_user for entry in self._share.get_permissions(key) if entry.to_user != cs.ANYONE_TO_USER
        ]
        self._share.remove_all_permissions_for_key(key)
        return shared_uids

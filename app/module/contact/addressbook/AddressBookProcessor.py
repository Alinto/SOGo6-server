from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.module.contact.ContactConst import DEFAULT_ADDRESSBOOK_NAME
from app.module.contact.acl.ContactAclEngine import ContactAclEngine
from app.factory.share.shareContact import RIGHT_VIEW
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.enums.CardSourceType import CardSourceType
from app.module.contact.source.ContactSources import ContactSources
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.maths.sogo_hash import generate_uuid

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.DomainSettings import UserSourceSettingsObj
    from app.module.contact.source.ContactSource import ContactSource


class AddressBookProcessor:
    """The address books of a user: created, read, renamed and deleted, the books shared with the user and
    the names it gives them, and the checks of the reading, the writing and the ownership of a book."""

    def __init__(self, sources: ContactSources, acl: ContactAclEngine) -> None:
        self._sources: ContactSources = sources
        self._acl: ContactAclEngine = acl

    def create_personal_addressbook(self, user_uid: str, name: str = DEFAULT_ADDRESSBOOK_NAME) -> CardAddressBook:
        """Create and persist the default personal address book for a user.

        Idempotent: if the user already owns a default address book, returns it without creating
        a new one. Default address books shared with the user by others are ignored.
        Called at first login alongside the personal calendar provisioning.
        """
        existing: ContactSource | None = self._sources.get_default(user_uid)
        if existing is not None:
            return existing.addressbook
        book: CardAddressBook = CardAddressBook(
            user_uid=user_uid, name=name, is_default=True, source_type=CardSourceType.LOCAL,
        )
        book.key = generate_uuid()
        source = self._sources.get(book)
        return source.save_addressbook(book)

    @staticmethod
    def subscribed_shared_keys(user: User) -> list[str]:
        """Return the keys of the shared address books the user subscribed to (folders.ADDRESSBOOKS.SUBS).

        Presence in SUBS is the subscription; the boolean value is only a display toggle, so a
        hidden subscription is still returned.
        """
        subs: object = user.folders.get("ADDRESSBOOKS", {}).get("SUBS", {})
        return list(subs) if isinstance(subs, dict) else []

    @staticmethod
    def _subscription_name(user: User, key: str | None) -> str | None:
        """Return the user's own name for a subscribed shared address book (folders.ADDRESSBOOKS.SUBS.{key}.name).

        None when the book is not subscribed, or its entry is a bare display toggle (legacy format).
        """
        subs: object = user.folders.get("ADDRESSBOOKS", {}).get("SUBS", {})
        entry: object = subs.get(key) if isinstance(subs, dict) else None
        return entry.get("name") if isinstance(entry, dict) else None

    @staticmethod
    def with_personal_name(user: User, book: CardAddressBook) -> CardAddressBook:
        """Return the address book named as user sees it: their own name for a shared book, if any.

        The owner always sees the stored name. A renamed book is returned as a copy (the given one is
        left untouched); it is meant for display only and must never be persisted (that would rename
        the book for its owner and every subscriber).
        """
        personal_name: str | None = None
        if book.user_uid != user.uid:
            personal_name = AddressBookProcessor._subscription_name(user, book.key)
        return replace(book, name=personal_name) if personal_name else book

    @staticmethod
    def split_personal_update(user: User, book: CardAddressBook, update: dict) -> tuple[dict, dict]:
        """Split an address book update into what is written on the book and the user's own settings for it.

        The owner's update is returned as is, with no personal settings. On a book shared with user,
        the book row belongs to its owner: ``name`` becomes the user's own name (stored in
        folders.ADDRESSBOOKS.SUBS by the user profile module) and every other field is dropped, so a
        client sending its whole edit form still renames a shared book for its user only.

        :return: the update for the address book row (always empty for a sharee), and the personal
            settings (``{"name": ...}`` or empty).
        """
        if book.user_uid == user.uid:
            return update, {}
        return {}, {"name": update["name"]} if "name" in update else {}

    def get_all_addressbooks(
        self, user: User, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> list[CardAddressBook]:
        """Return the owned address books plus the shared ones the user subscribed to (folders.ADDRESSBOOKS.SUBS).

        A subscribed book the user can no longer view is dropped, so stale subscriptions vanish
        without error. Shared books not subscribed to are only returned by get_shared_addressbooks.
        A shared book carries the user's own name for it.
        """
        sources: list[ContactSource] = self._sources.get_listed(user.uid, self.subscribed_shared_keys(user), user_sources)
        return [self.with_personal_name(user, source.addressbook) for source in sources]

    def get_shared_addressbooks(self, user: User, owner_uid: str | None = None) -> list[CardAddressBook]:
        """Return the address books shared with the user that they can view: the ones shared by name, or with
        owner_uid the ones of that owner, shared by name or with "anyone" (see ContactSources.get_shared_addressbooks).

        Each book carries the user's own ``rights`` and ``subscribed``: whether it is in the user's
        subscriptions (folders.ADDRESSBOOKS.SUBS).
        """
        subscribed: set[str] = set(self.subscribed_shared_keys(user))
        books: list[CardAddressBook] = [
            book for book in self._sources.get_shared_addressbooks(user_uid=user.uid, owner_uid=owner_uid)
            if self._acl.has_right(book, user, RIGHT_VIEW)
        ]
        for book in books:
            book.rights = self.get_rights_on(user, book)
            book.subscribed = book.key in subscribed
        return books

    def require_subscribable(self, user: User, key: str) -> CardAddressBook:
        """Return the shared address book the user may subscribe to (can_view required), or raise.

        The book is returned with the user's ``rights`` and ``subscribed=True``: the state once the
        caller has written the subscription (folders.ADDRESSBOOKS.SUBS belongs to the user profile
        module, not to this one). A book the user cannot view is reported like an unknown key
        (ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND), so the endpoint does not reveal which keys exist.
        Raises ERROR_CONTACT_CANNOT_SUBSCRIBE_OWN when the user owns it.
        """
        book: CardAddressBook = self.get_addressbook(user, key).addressbook
        if book.user_uid == user.uid:
            raise RequestException(error=err.ERROR_CONTACT_CANNOT_SUBSCRIBE_OWN)
        if not self._acl.has_right(book, user, RIGHT_VIEW):
            raise RequestException(error=err.ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND)
        book.rights = self.get_rights_on(user, book)
        book.subscribed = True
        return book

    def get_addressbook(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactSource:
        """Return the source for an address book, or raise ADDRESSBOOK_NOT_FOUND."""
        source: ContactSource | None = self._sources.get_by_key(user.uid, key, user_sources)
        if source is None:
            raise RequestException(error=err.ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND)
        return source

    def get_displayed_addressbook(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardAddressBook:
        """Return an address book as the user sees it: their own name for it when it is shared with them.

        For display only: the returned book must never be persisted (see with_personal_name).
        """
        return self.with_personal_name(user, self.get_addressbook(user, key, user_sources).addressbook)

    def get_readable_addressbook(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactSource:
        """Resolve the source for an address book the acting user may read (can_view)."""
        source: ContactSource = self.get_addressbook(user, key, user_sources)
        self._acl.check_permission(source.addressbook, user, RIGHT_VIEW)
        return source

    def get_writable_addressbook(
        self, user: User, key: str, *rights: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactSource:
        """Resolve the source for an address book on which the acting user holds every one of ``rights``."""
        source: ContactSource = self.get_addressbook(user, key, user_sources)
        self._acl.check_permission(source.addressbook, user, *rights)
        return source

    def get_addressbook_rights(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> dict[str, bool]:
        """Return the acting user's own rights on an address book, in the ContactShareRightsSchema shape.

        The owner has every right. Any other user gets the rights of their sogo6_acl entry (their own,
        or the "anyone" one), each flag defaulting to False; no entry means no right at all.
        """
        return self.get_rights_on(user, self.get_addressbook(user, key, user_sources).addressbook)

    def get_rights_on(self, user: User, book: CardAddressBook) -> dict[str, bool]:
        """Return the acting user's own rights on an already-resolved address book (see get_addressbook_rights)."""
        return self._acl.get_rights(user, book)

    def create_addressbook(
        self, user: User, book: CardAddressBook, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardAddressBook:
        """Persist a new address book, under its key or a generated one, with a ctag of 0.

        :raises RequestException: ERROR_CONTACT_ADDRESSBOOK_DUPLICATE for a key another address book has
        """
        book.user_uid = user.uid
        book.key = book.key or generate_uuid()
        book.ctag = 0
        source: ContactSource = self._sources.get(book, user_sources)
        return source.save_addressbook(book)

    def update_addressbook(
        self, user: User, key: str, updates: dict, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardAddressBook:
        """Apply updates to an existing address book and persist it (owner-only, like deleting it). The default
        address book keeps its name.

        :raises RequestException: ERROR_CONTACT_ACCESS_DENIED for a user the address book is merely shared with,
            ERROR_CONTACT_DEFAULT_NOT_RENAMABLE for another name of the default address book
        """
        source: ContactSource = self.require_owned_addressbook(user, key, user_sources)
        book: CardAddressBook = source.addressbook
        if book.is_default and updates.get("name", book.name) != book.name:
            raise RequestException(error=err.ERROR_CONTACT_DEFAULT_NOT_RENAMABLE)
        book.apply_update(updates)
        source.update_addressbook(book)
        return book

    def delete_addressbook(
        self, user: User, key: str, hard_delete: bool = False,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> list[str]:
        """Delete an address book, but the default one; its contacts are tombstoned and detached (soft) or removed
        (hard).

        Owner-only: a sharee, even holding can_erase_objects, may delete the book's contacts and
        lists but never the book itself. Also cleans up any sogo6_acl rows granting other users access to this address book.

        :return: the list of uids that had a share on this address book (so the interface layer can
            clean up their folders.ADDRESSBOOKS.SUBS entry too).
        :raises RequestException: ERROR_CONTACT_ACCESS_DENIED for a user the address book is merely shared with,
            ERROR_CONTACT_DEFAULT_NOT_DELETABLE for the default address book
        """
        source: ContactSource = self.require_owned_addressbook(user, key, user_sources)
        if source.addressbook.is_default:
            raise RequestException(error=err.ERROR_CONTACT_DEFAULT_NOT_DELETABLE)
        source.delete_addressbook(hard_delete=hard_delete)
        return self._acl.remove_all_shares(source.addressbook)

    def require_owned_addressbook(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactSource:
        """Return the address book source, raising ACCESS_DENIED if user is not its owner.

        Sharing management (list / grant / patch / put), renaming and deleting the book are owner-only: get_addressbook
        also resolves address books merely shared with user, so the ownership is checked here
        (ContactAclEngine.check_owner) to prevent a sharee from managing the resource's ACL.
        """
        source: ContactSource = self.get_addressbook(user, key, user_sources)
        self._acl.check_owner(user, source.addressbook)
        return source

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.manager.storage.ClientStorage import ClientStorage
from app.manager.storage.StorageSource import StorageSource
from app.module.contact.ContactConst import (
    ALLOWED_FILE_MIME_TYPES, DEFAULT_ADDRESSBOOK_NAME, FILE_MAX_SIZE_KB, IMPORT_MAX_BYTES,
)
from app.module.contact.acl.ContactAclEngine import ContactAclEngine
from app.factory.share.shareContact import (
    RIGHT_CREATE, RIGHT_EDIT, RIGHT_ERASE, RIGHT_VIEW, ShareContact,
)
from app.module.contact.jobs.ContactJobKind import ContactJobKind
from app.module.contact.jobs.JobRequestExportContact import JobRequestExportContact
from app.module.contact.jobs.JobRequestImportContact import JobRequestImportContact
from app.module.contact.model.AddressBookContent import AddressBookContent
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.ContactImportResult import ContactImportResult
from app.module.contact.model.enums.CardSourceType import CardSourceType
from app.module.contact.source.ContactSources import ContactSources
from app.module.common_module import get_sogo6_database
from app.utils import errors as err
from app.utils.db.Condition import Order
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_contact
from app.utils.maths.sogo_hash import generate_uuid
from app.utils.module.importManager import import_and_instantiate_manager

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.DomainSettings import UserSourceSettingsObj
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.factory.share.RepositoryAcl import AclEntry
    from app.manager.agent.ClientAgent import ClientAgent
    from app.manager.cache.ClientRedis import ClientRedis
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.contact.model.CardContact import CardContact
    from app.module.contact.model.CardList import CardList
    from app.module.contact.source.ContactSource import ContactSource


class ModuleContact:  # pylint: disable=too-many-public-methods
    """Module for address book and contact operations."""

    def __init__(
        self, process_settings: ProcessSetting,
        cache: ClientRedis | None = None, agent: ClientAgent | None = None,
    ) -> None:
        self._db: ClientSQL = get_sogo6_database(process_settings)
        self._db.connect()
        self._cache: ClientRedis | None = cache
        self._agent: ClientAgent | None = agent
        self._acl: ContactAclEngine = ContactAclEngine(share=ShareContact(self._db))
        self._sources: ContactSources = ContactSources(self._db, acl=self._acl)
        self._file: ClientStorage = import_and_instantiate_manager(
            module_path="app.manager.storage",
            module_and_class_name=f"ClientStorage{process_settings.SOGO_P_STORAGE_TYPE.capitalize()}",
            module_args={
                "process_setting": process_settings,
                "source": StorageSource.CONTACT,
                "db": self._db,
                "allowed_types": ALLOWED_FILE_MIME_TYPES,
            },
        )

    def __del__(self) -> None:
        if hasattr(self, "_db"):
            self._db.close()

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

    #
    # Address books
    #
    @staticmethod
    def _subscribed_shared_keys(user: User) -> list[str]:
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
            personal_name = ModuleContact._subscription_name(user, book.key)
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
        sources: list[ContactSource] = self._sources.get_listed(user.uid, self._subscribed_shared_keys(user), user_sources)
        return [self.with_personal_name(user, source.addressbook) for source in sources]

    def get_shared_addressbooks(self, user: User) -> list[CardAddressBook]:
        """Return every address book shared with the user (direct or "anyone" share) that they can view.

        Each book carries the user's own ``rights`` and ``subscribed``: whether it is in the user's
        subscriptions (folders.ADDRESSBOOKS.SUBS).
        """
        subscribed: set[str] = set(self._subscribed_shared_keys(user))
        books: list[CardAddressBook] = [
            book for book in self._sources.get_shared_addressbooks(user.uid)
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

    def _get_readable_addressbook(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactSource:
        """Resolve the source for an address book the acting user may read (can_view)."""
        source: ContactSource = self.get_addressbook(user, key, user_sources)
        self._acl.check_permission(source.addressbook, user, RIGHT_VIEW)
        return source

    def _get_writable_addressbook(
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
        """Persist a new address book. Generates key and ctag."""
        book.user_uid = user.uid
        book.key = generate_uuid()
        book.ctag = 0
        source: ContactSource = self._sources.get(book, user_sources)
        return source.save_addressbook(book)

    def update_addressbook(
        self, user: User, key: str, updates: dict, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardAddressBook:
        """Apply updates to an existing address book and persist it (owner-only, like deleting it)."""
        source: ContactSource = self._require_owned_addressbook(user, key, user_sources)
        book: CardAddressBook = source.addressbook
        book.apply_update(updates)
        source.update_addressbook(book)
        return book

    def delete_addressbook(
        self, user: User, key: str, hard_delete: bool = False,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> list[str]:
        """Delete an address book; its contacts are tombstoned and detached (soft) or removed (hard).

        Owner-only: a sharee, even holding can_erase_objects, may delete the book's contacts and
        lists but never the book itself. Also cleans up any sogo6_acl rows granting other users access to this address book.

        :return: the list of uids that had a share on this address book (so the interface layer can
            clean up their folders.ADDRESSBOOKS.SUBS entry too).
        """
        source: ContactSource = self._require_owned_addressbook(user, key, user_sources)
        source.delete_addressbook(hard_delete=hard_delete)
        return self._acl.remove_all_shares(source.addressbook)

    #
    # Address book sharing
    #
    def _require_owned_addressbook(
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

    def get_addressbook_share(self, user: User, key: str) -> list[AclEntry]:
        """Return all ACL entries (one per user) granted on the address book identified by key.

        The caller must be the owner of the address book.
        """
        return self._acl.get_shares(self._require_owned_addressbook(user, key).addressbook)

    def grant_addressbook_share(self, user: User, key: str, target_uids: list[str]) -> list[AclEntry]:
        """Grant full permissions on the address book to one or several users.

        :param user: the acting user, must own the address book.
        :param key: opaque key of the address book to share.
        :param target_uids: uids to grant full permissions to.
        :raises RequestException: ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND if the address book does not
            exist; ERROR_CONTACT_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.grant_full_shares(self._require_owned_addressbook(user, key).addressbook, target_uids)

    def patch_addressbook_share(self, user: User, key: str, users: list[dict]) -> list[AclEntry]:
        """Grant or update rights for one or several users, leaving other existing shares untouched.

        :param user: the acting user, must own the address book.
        :param key: opaque key of the address book to share.
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries to upsert.
        :raises RequestException: ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND if the address book does not
            exist; ERROR_CONTACT_ACCESS_DENIED if user does not own it;
            ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself.
        """
        return self._acl.upsert_shares(self._require_owned_addressbook(user, key).addressbook, users)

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
        return self._acl.replace_shares(self._require_owned_addressbook(user, key).addressbook, users)

    #
    # Contacts
    #
    def _save_files(self, previous: list[str], incoming: list[str]) -> list[str]:
        """Save a contact's inline files (photos) through the file layer, with the contact limits."""
        return self._file.save_all(previous, incoming, FILE_MAX_SIZE_KB * 1024)

    def _delete_dropped_files(self, previous: list[str], current: list[str]) -> None:
        """Reclaim the blobs a write stopped using. Call after the row commit, never before: deleting
        first would strand the row on missing bytes if the commit then failed. clean() is the backstop.
        """
        for reference in previous:
            if ClientStorage.is_reference(reference) and reference not in current:
                self._file.delete(reference)

    def get_contacts(  # pylint: disable=too-many-locals
        self, user: User, addressbook_key: str | None = None, search: str | None = None,
        offset: int = 0, limit: int = 0, sort_by: str | None = None, order: Order = Order.ASC,
        resolve_ab: bool = True, resolve_images: bool = True,
        user_sources: dict[str, UserSourceSettingsObj] | None = None, object_names: list[str] | None = None,
        keep_photo_references: bool = False,
    ) -> tuple[list[CardContact], int]:
        """Return a page of contacts plus the total count.

        When addressbook_key is None the search spans the user's listed address books - the owned ones
        plus the shared ones they subscribed to (transverse, like ModuleCalendar.get_all_events with
        calendar_key=None); otherwise it is scoped to one book, which only needs the ACL.
        sort_by must be validated against an allowlist by the caller (it becomes an ORDER BY column);
        the interface restricts it to the sortable contact fields.

        :param resolve_ab: When True, stamp each contact with its address book name for the response.
        :param resolve_images: When True, inline stored photos as data URIs; when False, drop the managed
            references (keeping external URIs) so a listing does not load every photo blob from storage.
        :param user_sources: Domain user sources by source_uid (None = local DB).
        :param object_names: With addressbook_key, only the contacts of these names in the book, the total being
            their number.
        :param keep_photo_references: Without resolve_images, keep the managed references as stored instead of
            dropping them: a reference changes with the content of its photo, so a digest of the contacts follows
            their photos without loading them. The caller never serves them.
        :return: A tuple (contacts page, total count matching the filter).
        """
        try:
            if addressbook_key is not None:
                self._get_readable_addressbook(user, addressbook_key, user_sources)  # existence + can_view
            contacts, total = self._sources.get_contacts(
                user.uid, search=search, offset=offset, limit=limit, sort_by=sort_by,
                order=order, addressbook_key=addressbook_key, user_sources=user_sources, resolve_ab=resolve_ab,
                listed_shared_keys=None if addressbook_key is not None else self._subscribed_shared_keys(user),
                object_names=object_names,
            )
            for contact in contacts:
                if resolve_images:
                    contact.photos = self._file.load_all(contact.photos)
                elif not keep_photo_references:
                    contact.photos = [photo for photo in contact.photos if not ClientStorage.is_reference(photo)]
            return contacts, total
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error fetching contacts (book=%s)", addressbook_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def get_contact(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardContact:
        """Return a single contact by key within an address book, or raise CONTACT_NOT_FOUND."""
        source: ContactSource = self._get_readable_addressbook(user, addressbook_key, user_sources)
        contact: CardContact | None = source.get_contact_by_key(key)
        if contact is None:
            raise RequestException(error=err.ERROR_CONTACT_NOT_FOUND)
        contact.photos = self._file.load_all(contact.photos)
        return contact

    def _insert_contact(self, source: ContactSource, contact: CardContact) -> CardContact:
        """Persist a new contact into an already-resolved writable source (shared by create and import).

        Photos are offloaded to the file layer; the returned contact keeps the stored references (the
        caller inlines them only when it needs to return them to a client).
        """
        contact.apply_defaults()
        contact.addressbook_key = source.addressbook.require_key
        contact.validate()
        contact.photos = self._save_files([], contact.photos)
        try:
            return source.insert_contact(contact)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception(
                "Unexpected error creating contact in address book %s", source.addressbook.require_key)
            raise RequestException(error=err.ERROR_CONTACT_INSERT_FAILED) from exc

    def _update_contact(self, source: ContactSource, existing: CardContact, contact_update: CardContact) -> None:
        """Persist an update onto an existing contact, preserving its identity (shared by update and import)."""
        # Identity columns are not mutable through an update: a contact cannot be moved to
        # another book nor have its uid/key reassigned by the incoming data.
        contact_update.db_id = existing.db_id
        contact_update.key = existing.key
        contact_update.uid = existing.uid
        contact_update.addressbook_key = existing.addressbook_key
        contact_update.validate()
        contact_update.photos = self._save_files(existing.photos, contact_update.photos)
        try:
            source.update_contact(contact_update)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error updating contact %s", existing.key)
            raise RequestException(error=err.ERROR_CONTACT_UPDATE_FAILED) from exc
        self._delete_dropped_files(existing.photos, contact_update.photos)

    def create_contact(
        self, user: User, addressbook_key: str, contact: CardContact,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardContact:
        """Persist a new contact in the address book and return it (uid/display name filled by apply_defaults). A UID
        given names one contact or list of the book: ERROR_CONTACT_DUPLICATE otherwise."""
        source: ContactSource = self._get_writable_addressbook(
            user, addressbook_key, RIGHT_CREATE, user_sources=user_sources,
        )
        if contact.uid is not None and (
            source.get_contact_by_uid(contact.uid) is not None or source.get_list_by_uid(contact.uid) is not None
        ):
            raise RequestException(error=err.ERROR_CONTACT_DUPLICATE)
        created: CardContact = self._insert_contact(source, contact)
        created.photos = self._file.load_all(created.photos)
        return created

    def update_contact(
        self, user: User, addressbook_key: str, key: str, contact_update: CardContact,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardContact:
        """Update an existing contact, preserving its identity, and return the persisted result."""
        source: ContactSource = self._get_writable_addressbook(
            user, addressbook_key, RIGHT_EDIT, user_sources=user_sources,
        )
        existing: CardContact | None = source.get_contact_by_key(key)
        if existing is None:
            raise RequestException(error=err.ERROR_CONTACT_NOT_FOUND)
        self._update_contact(source, existing, contact_update)
        refetched: CardContact | None = source.get_contact_by_key(key)
        if refetched is None:
            raise BugException(f"Contact key={key} was updated but could not be fetched back")
        refetched.photos = self._file.load_all(refetched.photos)
        return refetched

    def delete_contact(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> None:
        """Soft-delete a contact by key within an address book."""
        source: ContactSource = self._get_writable_addressbook(
            user, addressbook_key, RIGHT_ERASE, user_sources=user_sources,
        )
        if source.get_contact_by_key(key) is None:
            raise RequestException(error=err.ERROR_CONTACT_NOT_FOUND)
        try:
            source.delete_contact(key)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error deleting contact %s", key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    #
    # Distribution lists
    #
    def get_all_lists(
        self, user: User, addressbook_key: str, search: str | None = None,
        offset: int = 0, limit: int = 0, sort_by: str | None = None, order: Order = Order.ASC,
        user_sources: dict[str, UserSourceSettingsObj] | None = None, object_names: list[str] | None = None,
    ) -> tuple[list[CardList], int]:
        """Return a page of distribution lists of an address book plus the total count.

        Lists are book-scoped (unlike the transverse contact listing): a list belongs to one book. With object_names,
        only the lists of these names, the total being their number.
        """
        try:
            source: ContactSource = self._get_readable_addressbook(user, addressbook_key, user_sources)
            lists: list[CardList] = source.get_lists(search, offset, limit, sort_by, order, object_names=object_names)
            return lists, len(lists) if object_names is not None else source.count_lists(search)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error fetching lists (book=%s)", addressbook_key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def search_all_lists(
        self, user: User, search: str | None = None, limit: int = 0,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> list[CardList]:
        """Return the user's distribution lists across their listed books, name-filtered and capped (autocomplete).

        Transverse counterpart of get_all_lists, used by recipient autocompletion so a list surfaces
        as a suggestion alongside contacts. Spans the same books as the transverse get_contacts.
        """
        try:
            return self._sources.search_all_lists(
                user.uid, search=search, limit=limit, user_sources=user_sources,
                listed_shared_keys=self._subscribed_shared_keys(user),
            )
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error searching lists for user %s", user.uid)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def get_list(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """Return a single list by key within an address book (members populated), or raise LIST_NOT_FOUND."""
        source: ContactSource = self._get_readable_addressbook(user, addressbook_key, user_sources)
        card_list: CardList | None = source.get_list_by_key(key)
        if card_list is None:
            raise RequestException(error=err.ERROR_CONTACT_LIST_NOT_FOUND)
        return card_list

    @staticmethod
    def _validate_members(source: ContactSource, member_keys: list[str]) -> None:
        """Ensure every member key is a non-deleted contact of the list's own address book.

        A distribution list references contacts stored in its address book; a member key that does
        not resolve there (unknown, deleted, or from another book) is rejected.
        """
        for member_key in dict.fromkeys(member_keys):
            if source.get_contact_by_key(member_key) is None:
                raise RequestException(error=err.ERROR_CONTACT_LIST_MEMBER_INVALID)

    def create_list(
        self, user: User, addressbook_key: str, card_list: CardList,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """Persist a new distribution list in the address book and return it, with the UID given, else one generated
        here. A UID given names one contact or list of the book: ERROR_CONTACT_LIST_DUPLICATE otherwise."""
        source: ContactSource = self._get_writable_addressbook(
            user, addressbook_key, RIGHT_CREATE, user_sources=user_sources,
        )
        if card_list.uid is not None and (
            source.get_contact_by_uid(card_list.uid) is not None or source.get_list_by_uid(card_list.uid) is not None
        ):
            raise RequestException(error=err.ERROR_CONTACT_LIST_DUPLICATE)
        card_list.validate()
        self._validate_members(source, card_list.members)
        card_list.addressbook_key = source.addressbook.require_key
        card_list.uid = card_list.uid or generate_uuid()
        try:
            return source.insert_list(card_list)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error creating list in address book %s", addressbook_key)
            raise RequestException(error=err.ERROR_CONTACT_LIST_INSERT_FAILED) from exc

    def update_list(
        self, user: User, addressbook_key: str, key: str, list_update: CardList,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """Update an existing list, preserving its identity, and return the persisted result."""
        source: ContactSource = self._get_writable_addressbook(
            user, addressbook_key, RIGHT_EDIT, user_sources=user_sources,
        )
        existing: CardList | None = source.get_list_by_key(key)
        if existing is None:
            raise RequestException(error=err.ERROR_CONTACT_LIST_NOT_FOUND)
        list_update.validate()
        self._validate_members(source, list_update.members)
        # Identity columns are not mutable through an update: a list cannot be moved to another book
        # nor have its uid/key reassigned by the caller.
        list_update.id = existing.id
        list_update.key = existing.key
        list_update.uid = existing.uid
        list_update.addressbook_key = existing.addressbook_key
        try:
            source.update_list(list_update)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error updating list %s", key)
            raise RequestException(error=err.ERROR_CONTACT_LIST_UPDATE_FAILED) from exc
        refetched: CardList | None = source.get_list_by_key(key)
        if refetched is None:
            raise BugException(f"List key={key} was updated but could not be fetched back")
        return refetched

    def delete_list(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> None:
        """Soft-delete a distribution list by key within an address book and clear its membership."""
        source: ContactSource = self._get_writable_addressbook(
            user, addressbook_key, RIGHT_ERASE, user_sources=user_sources,
        )
        if source.get_list_by_key(key) is None:
            raise RequestException(error=err.ERROR_CONTACT_LIST_NOT_FOUND)
        try:
            source.delete_list(key)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error deleting list %s", key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    #
    # Async import / export (enqueue)
    #
    def enqueue_import(
        self, user: User, kind: ContactJobKind, addressbook_key: str | None, document: str, fmt: str,
    ) -> str:
        """Enqueue a contact import as an Agent job and return the job id.

        Size and ACL checks run synchronously so the caller sees errors immediately. The uploaded
        document is offloaded to the blob store and only its reference travels in the job payload;
        the worker reads it back, deserialises and applies it, then deletes the blob.

        :param user: The user importing the document.
        :param kind: Target scope (whole book / contacts / lists).
        :param addressbook_key: Destination book key for CONTACT/LIST; ``None`` for a new book.
        :param document: Decoded upload content (the byte-accurate size cap is enforced at the API read).
        :param fmt: Source format token (``vcard3`` / ``vcard4`` / ``ldif`` / ``json``).
        :return: id of the enqueued Agent job.
        :raises RequestException: ERROR_CONTACT_IMPORT_TOO_LARGE, ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND,
            or ERROR_JOB_CONCURRENT_LIMIT.
        """
        if self._agent is None:
            raise RuntimeError("ModuleContact.enqueue_import requires a ClientAgent")
        if len(document) > IMPORT_MAX_BYTES:
            raise RequestException(error=err.ERROR_CONTACT_IMPORT_TOO_LARGE)
        if kind is not ContactJobKind.ADDRESSBOOK:
            # CONTACT / LIST target an existing book: fail fast on missing book or no write access.
            # The import upserts (inserts new entries, updates existing ones), so it needs both rights.
            self._get_writable_addressbook(user, self._require_key(addressbook_key), RIGHT_CREATE, RIGHT_EDIT)
        ref: str = self._agent.get_large_store().save_text(document, "text/plain")
        try:
            request: JobRequestImportContact = JobRequestImportContact(
                kind=kind.value, addressbook_key=addressbook_key, source_ref=ref, fmt=fmt,
            )
            return self._agent.enqueue(request, user_uid=user.uid)
        except Exception:
            # If we couldn't queue the job, the uploaded blob would dangle - drop it.
            self._agent.get_large_store().delete(ref)
            raise

    def enqueue_export(
        self, user: User, kind: ContactJobKind, addressbook_key: str, item_key: str | None, fmt: str,
    ) -> str:
        """Enqueue a contact export as an Agent job and return the job id.

        ACL/existence check on the book runs synchronously (fail fast on 404/403); the worker
        serialises the requested scope and offloads the result to the blob store.

        :param user: The user exporting.
        :param kind: Source scope (whole book / one contact / one list).
        :param addressbook_key: The book key.
        :param item_key: The contact or list key; ``None`` for a whole book.
        :param fmt: Export format token (a ``ContactExportFormat`` member name).
        :return: id of the enqueued Agent job.
        :raises RequestException: ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND or ERROR_JOB_CONCURRENT_LIMIT.
        """
        if self._agent is None:
            raise RuntimeError("ModuleContact.enqueue_export requires a ClientAgent")
        self._get_readable_addressbook(user, addressbook_key)  # existence + can_view
        request: JobRequestExportContact = JobRequestExportContact(
            kind=kind.value, addressbook_key=addressbook_key, item_key=item_key, fmt=fmt,
        )
        return self._agent.enqueue(request, user_uid=user.uid)

    @staticmethod
    def _require_key(key: str | None) -> str:
        """Return a non-empty key or raise ADDRESSBOOK_NOT_FOUND; an item import needs a destination book."""
        if not key:
            raise RequestException(error=err.ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND)
        return key

    #
    # Export
    #
    def get_list_for_export(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """Return a single list with its member_contacts resolved, ready to serialize as a group card.

        Read access requires can_view. The list serializers emit members by their contact UID, so the
        members (kept as keys) are resolved to the contacts of the same book here; a member pointing to a
        purged contact is skipped.
        """
        source: ContactSource = self._get_readable_addressbook(user, addressbook_key, user_sources)
        card_list: CardList | None = source.get_list_by_key(key)
        if card_list is None:
            raise RequestException(error=err.ERROR_CONTACT_LIST_NOT_FOUND)
        members: list[CardContact | None] = [source.get_contact_by_key(member) for member in card_list.members]
        card_list.member_contacts = [member for member in members if member is not None]
        return card_list

    def get_addressbook_content(
        self, user: User, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> AddressBookContent:
        """Return a book's full content (every contact and list) for export, read access requires can_view.

        Photos are inlined as data URIs so the exported document is self-contained. Each list's
        member_contacts are populated from the already-loaded contacts (the list serializers emit members
        by their contact UID), so resolving membership costs no extra per-member query.
        """
        try:
            source: ContactSource = self._get_readable_addressbook(user, key, user_sources)
            contacts: list[CardContact] = source.get_contacts()
            for contact in contacts:
                contact.photos = self._file.load_all(contact.photos)
            by_key: dict[str, CardContact] = {contact.key: contact for contact in contacts if contact.key}
            lists: list[CardList] = source.get_lists()
            for card_list in lists:
                card_list.member_contacts = [by_key[member] for member in card_list.members if member in by_key]
            return AddressBookContent(contacts=contacts, lists=lists)
        except RequestException:
            raise
        except Exception as exc:
            logger_contact.exception("Unexpected error reading content of book %s", key)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

    def import_addressbook(
        self, user: User, content: AddressBookContent, name: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> tuple[CardAddressBook, ContactImportResult]:
        """Create a new address book and import a document's full content (contacts + lists) into it.

        Symmetric with the whole-book export: the book is created here (the document carries no book
        identity), then the two internal upserts run. Returns the created book and the counters.
        """
        book: CardAddressBook = self.create_addressbook(
            user, CardAddressBook(user_uid=user.uid, name=name, source_type=CardSourceType.LOCAL), user_sources)
        source: ContactSource = self._get_writable_addressbook(
            user, book.require_key, RIGHT_CREATE, RIGHT_EDIT, user_sources=user_sources,
        )
        result: ContactImportResult = ContactImportResult()
        self._upsert_contacts(source, content.contacts, result)
        self._upsert_lists(source, content.lists, result)
        return book, result

    def import_contact(
        self, user: User, key: str, contacts: list[CardContact],
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactImportResult:
        """Import contacts into an existing address book, upserting by uid (create + edit rights)."""
        source: ContactSource = self._get_writable_addressbook(
            user, key, RIGHT_CREATE, RIGHT_EDIT, user_sources=user_sources,
        )
        result: ContactImportResult = ContactImportResult()
        self._upsert_contacts(source, contacts, result)
        return result

    def import_list(
        self, user: User, key: str, lists: list[CardList],
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactImportResult:
        """Import distribution lists into an existing address book, upserting by uid (create + edit rights).

        A list's members must already exist in the book: its member_contacts, linked by the document deserializer
        to the contacts of the document, are found in the book by their uid, never by a key the document gives (the
        one of the book it was exported from); a member the book does not hold is dropped.
        """
        source: ContactSource = self._get_writable_addressbook(
            user, key, RIGHT_CREATE, RIGHT_EDIT, user_sources=user_sources,
        )
        for card_list in lists:
            in_book: list[CardContact] = []
            for member in card_list.member_contacts:
                found: CardContact | None = source.get_contact_by_uid(member.uid) if member.uid else None
                if found is not None:
                    in_book.append(found)
            card_list.member_contacts = in_book
        result: ContactImportResult = ContactImportResult()
        self._upsert_lists(source, lists, result)
        return result

    def _upsert_contacts(
        self, source: ContactSource, contacts: list[CardContact], result: ContactImportResult,
    ) -> None:
        """Upsert each contact by uid into a resolved source; each persisted object gets its key stamped.

        An entry that fails on its own is counted in skipped and never aborts the import.
        """
        for contact in contacts:
            try:
                existing: CardContact | None = source.get_contact_by_uid(contact.uid) if contact.uid else None
                if existing is not None:
                    self._update_contact(source, existing, contact)
                    result.contacts_updated += 1
                else:
                    self._insert_contact(source, contact)
                    result.contacts_inserted += 1
            except RequestException:
                logger_contact.exception("Skipping a contact during import into book %s", source.addressbook.key)
                result.skipped += 1

    def _upsert_lists(
        self, source: ContactSource, lists: list[CardList], result: ContactImportResult,
    ) -> None:
        """Upsert each list by uid; members are resolved from the keys of the contacts persisted this import."""
        for card_list in lists:
            try:
                self._upsert_one_list(source, card_list, result)
            except RequestException:
                logger_contact.exception("Skipping a list during import into book %s", source.addressbook.key)
                result.skipped += 1

    def _upsert_one_list(self, source: ContactSource, card_list: CardList, result: ContactImportResult) -> None:
        """Upsert one parsed list by uid; members come from the keys of the contacts persisted this import."""
        # Members reference parsed contacts now carrying their persisted key; a member whose contact was
        # skipped (insert failed) has no key and is dropped.
        card_list.members = [member.key for member in card_list.member_contacts if member.key]
        card_list.validate()
        existing: CardList | None = source.get_list_by_uid(card_list.uid) if card_list.uid else None
        if existing is not None:
            card_list.id = existing.id
            card_list.key = existing.key
            card_list.uid = existing.uid
            card_list.addressbook_key = existing.addressbook_key
            source.update_list(card_list)
            result.lists_updated += 1
        else:
            card_list.addressbook_key = source.addressbook.require_key
            card_list.uid = card_list.uid or generate_uuid()
            source.insert_list(card_list)
            result.lists_inserted += 1

    def clean(self) -> int:
        """Physically remove soft-deleted rows, dangling membership and orphan media; returns the total reclaimed.

        Global purge (unlike the calendar's per-calendar/user clean): deleting an address book detaches
        its contacts and lists (addressbook_key NULL), so only an is_deleted sweep reaches those
        tombstones. Delegated to the source layer, which owns all data access.
        """
        return self._sources.purge_orphans(self._file)

from __future__ import annotations

from typing import TYPE_CHECKING

from app.manager.storage.ClientStorage import ClientStorage
from app.module.contact.ContactConst import FILE_MAX_SIZE_KB
from app.factory.share.shareContact import RIGHT_CREATE, RIGHT_EDIT, RIGHT_ERASE
from app.module.contact.source.ContactSources import ContactSources
from app.utils import errors as err
from app.utils.db.Condition import Order
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_contact

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.DomainSettings import UserSourceSettingsObj
    from app.module.contact.model.CardContact import CardContact
    from app.module.contact.source.ContactSource import ContactSource
    from app.module.contact.addressbook.AddressBookProcessor import AddressBookProcessor


class ContactProcessor:
    """The contacts of the address books, their files, and the purge of the deleted ones."""

    def __init__(self, sources: ContactSources, file: ClientStorage, addressbooks: AddressBookProcessor) -> None:
        self._sources: ContactSources = sources
        self._file: ClientStorage = file
        self._addressbooks: AddressBookProcessor = addressbooks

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
                self._addressbooks.get_readable_addressbook(user, addressbook_key, user_sources)  # existence + can_view
            contacts, total = self._sources.get_contacts(
                user.uid, search=search, offset=offset, limit=limit, sort_by=sort_by,
                order=order, addressbook_key=addressbook_key, user_sources=user_sources, resolve_ab=resolve_ab,
                listed_shared_keys=(
                    None if addressbook_key is not None else self._addressbooks.subscribed_shared_keys(user)
                ),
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
        source: ContactSource = self._addressbooks.get_readable_addressbook(user, addressbook_key, user_sources)
        contact: CardContact | None = source.get_contact_by_key(key)
        if contact is None:
            raise RequestException(error=err.ERROR_CONTACT_NOT_FOUND)
        contact.photos = self._file.load_all(contact.photos)
        return contact

    def insert_contact(self, source: ContactSource, contact: CardContact) -> CardContact:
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

    def apply_contact_update(self, source: ContactSource, existing: CardContact, contact_update: CardContact) -> None:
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
        source: ContactSource = self._addressbooks.get_writable_addressbook(
            user, addressbook_key, RIGHT_CREATE, user_sources=user_sources,
        )
        if contact.uid is not None and (
            source.get_contact_by_uid(contact.uid) is not None or source.get_list_by_uid(contact.uid) is not None
        ):
            raise RequestException(error=err.ERROR_CONTACT_DUPLICATE)
        created: CardContact = self.insert_contact(source, contact)
        created.photos = self._file.load_all(created.photos)
        return created

    def update_contact(
        self, user: User, addressbook_key: str, key: str, contact_update: CardContact,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardContact:
        """Update an existing contact, preserving its identity, and return the persisted result."""
        source: ContactSource = self._addressbooks.get_writable_addressbook(
            user, addressbook_key, RIGHT_EDIT, user_sources=user_sources,
        )
        existing: CardContact | None = source.get_contact_by_key(key)
        if existing is None:
            raise RequestException(error=err.ERROR_CONTACT_NOT_FOUND)
        self.apply_contact_update(source, existing, contact_update)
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
        source: ContactSource = self._addressbooks.get_writable_addressbook(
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

    def clean(self) -> int:
        """Physically remove soft-deleted rows, dangling membership and orphan media; returns the total reclaimed.

        Global purge (unlike the calendar's per-calendar/user clean): deleting an address book detaches
        its contacts and lists (addressbook_key NULL), so only an is_deleted sweep reaches those
        tombstones. Delegated to the source layer, which owns all data access.
        """
        return self._sources.purge_orphans(self._file)

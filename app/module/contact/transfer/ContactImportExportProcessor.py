from __future__ import annotations

from typing import TYPE_CHECKING

from app.manager.storage.ClientStorage import ClientStorage
from app.module.contact.ContactConst import IMPORT_MAX_BYTES
from app.factory.share.shareContact import RIGHT_CREATE, RIGHT_EDIT
from app.module.contact.jobs.ContactJobKind import ContactJobKind
from app.module.contact.jobs.JobRequestExportContact import JobRequestExportContact
from app.module.contact.jobs.JobRequestImportContact import JobRequestImportContact
from app.module.contact.model.AddressBookContent import AddressBookContent
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.ContactImportResult import ContactImportResult
from app.module.contact.model.enums.CardSourceType import CardSourceType
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_contact
from app.utils.maths.sogo_hash import generate_uuid

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.DomainSettings import UserSourceSettingsObj
    from app.manager.agent.ClientAgent import ClientAgent
    from app.module.contact.model.CardContact import CardContact
    from app.module.contact.model.CardList import CardList
    from app.module.contact.source.ContactSource import ContactSource
    from app.module.contact.addressbook.AddressBookProcessor import AddressBookProcessor
    from app.module.contact.contact.ContactProcessor import ContactProcessor


class ContactImportExportProcessor:
    """The import and the export of the address books, contacts and lists, run by the agent."""

    def __init__(
        self,
        agent: ClientAgent | None,
        file: ClientStorage,
        addressbooks: AddressBookProcessor,
        contacts: ContactProcessor,
    ) -> None:
        self._agent: ClientAgent | None = agent
        self._file: ClientStorage = file
        self._addressbooks: AddressBookProcessor = addressbooks
        self._contacts: ContactProcessor = contacts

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
            self._addressbooks.get_writable_addressbook(
                user, self._require_key(addressbook_key), RIGHT_CREATE, RIGHT_EDIT,
            )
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
        self._addressbooks.get_readable_addressbook(user, addressbook_key)  # existence + can_view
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

    def get_list_for_export(
        self, user: User, addressbook_key: str, key: str,
        user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> CardList:
        """Return a single list with its member_contacts resolved, ready to serialize as a group card.

        Read access requires can_view. The list serializers emit members by their contact UID, so the
        members (kept as keys) are resolved to the contacts of the same book here; a member pointing to a
        purged contact is skipped.
        """
        source: ContactSource = self._addressbooks.get_readable_addressbook(user, addressbook_key, user_sources)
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
            source: ContactSource = self._addressbooks.get_readable_addressbook(user, key, user_sources)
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
        book: CardAddressBook = self._addressbooks.create_addressbook(
            user, CardAddressBook(user_uid=user.uid, name=name, source_type=CardSourceType.LOCAL), user_sources)
        source: ContactSource = self._addressbooks.get_writable_addressbook(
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
        source: ContactSource = self._addressbooks.get_writable_addressbook(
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
        source: ContactSource = self._addressbooks.get_writable_addressbook(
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
                    self._contacts.apply_contact_update(source, existing, contact)
                    result.contacts_updated += 1
                else:
                    self._contacts.insert_contact(source, contact)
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

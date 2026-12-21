from __future__ import annotations

from typing import TYPE_CHECKING

from app.config.db import tables as tbl
from app.factory.share.shareContact import RIGHT_VIEW
from app.module.contact.model.enums.CardSourceType import CardSourceType
from app.module.contact.repository.RepositoryAddressBook import RepositoryAddressBook
from app.module.contact.repository.RepositoryContact import RepositoryContact
from app.module.contact.repository.RepositoryContactList import RepositoryContactList
from app.module.contact.source.ContactSourceDb import SORTABLE_COLUMNS, ContactSourceDb
from app.utils import errors as err
from app.utils.db.Condition import Order
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_contact
from app.utils.strings import get_domain_from_mail

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.config.settings.DomainSettings import UserSourceSettingsObj
    from app.factory.share.shareContact import ShareContact
    from app.manager.db.ClientSQL import ClientSQL
    from app.manager.storage.ClientStorage import ClientStorage
    from app.module.contact.model.CardAddressBook import CardAddressBook
    from app.module.contact.model.CardContact import CardContact
    from app.module.contact.model.CardList import CardList
    from app.module.contact.source.ContactSource import ContactSource


class ContactSources:
    """Factory and lookup for ContactSource instances.

    Single entry point for all address book access - ModuleContact never touches
    RepositoryAddressBook directly. All reads are scoped to a user_uid.

    The optional user_sources threaded through the read methods are the domain's user sources
    (keyed by source_uid). When None, only the local DB address books are served; when provided,
    the ones flagged US_IS_ADDRESSBOOK are surfaced as read-only directory address books - the seam
    for the annuaire (SQL or LDAP), one ContactSourceDirectory per source.
    """

    def __init__(self, db: ClientSQL, share: ShareContact | None = None) -> None:
        self._db = db
        self._repo_addressbook = RepositoryAddressBook(db)
        self._share: ShareContact | None = share

    def purge_orphans(self, file_store: ClientStorage) -> int:
        """Physically remove soft-deleted rows, dangling list memberships and orphan media; return total reclaimed.

        Global sweep (not scoped to one book): deleting an address book detaches its contacts and lists
        (addressbook_key NULL), so only an is_deleted purge reaches those tombstones. Orphan membership
        rows and blobs no contact references any more are then reclaimed.
        """
        contact_repo: RepositoryContact = RepositoryContact(self._db)
        list_repo: RepositoryContactList = RepositoryContactList(self._db)
        purged: int = contact_repo.purge_deleted() + list_repo.purge_deleted()
        purged += list_repo.purge_orphan_members(list_repo.all_keys(), contact_repo.all_keys())
        referenced: set[str] = {value for value in contact_repo.all_photo_values() if file_store.is_reference(value)}
        purged += file_store.purge_orphans(referenced)
        return purged

    def get(self, addressbook: CardAddressBook, user_sources: dict[str, UserSourceSettingsObj] | None = None) -> ContactSource:
        """Return the appropriate ContactSource for the given address book.

        Local books are served from the DB; user_sources is reserved for building the directory
        source of a directory address book (the matching US_IS_ADDRESSBOOK source is picked from it).
        """
        if addressbook.source_type == CardSourceType.LOCAL:
            return ContactSourceDb(self._db, addressbook)
        # TODO directory: a non-LOCAL source builds a read-only ContactSourceDirectory from the
        # matching US_IS_ADDRESSBOOK entry in user_sources. Blocked on the user source query
        # primitive; wired together with the key routing in get_by_key (see TODO there).
        logger_contact.error("Unknown source_type=%s for address book key=%s", addressbook.source_type, addressbook.key)
        raise RequestException(error=err.ERROR_CONTACT_ADDRESSBOOK_NOT_SUPPORTED)

    def get_shared_addressbooks(self, user_uid: str) -> list[CardAddressBook]:
        """Return every address book shared with user_uid, directly or via an "anyone" share.

        Directly: sogo6_acl entries where to_user=user_uid. Via "anyone": sogo6_acl entries where
        to_user="<default>", restricted to books whose owner shares user_uid's mail domain (see
        ShareContact.get_user_or_anyone). Skips entries whose key no longer resolves to a book
        (deleted resource, stale ACL row) and books owned by user_uid. Rights are not checked here:
        an entry without can_view is still returned.
        """
        if self._share is None:
            return []
        shared: list[CardAddressBook] = []
        seen_keys: set[str] = set()
        for entry in self._share.get_keys_shared_with(user_uid):
            book: CardAddressBook | None = self._repo_addressbook.find_by_key_only(entry.key)
            if book is not None and book.key not in seen_keys and book.user_uid != user_uid:
                shared.append(book)
                seen_keys.add(entry.key)
        user_domain: str | None = get_domain_from_mail(user_uid)
        if user_domain:
            for entry in self._share.get_keys_shared_with_anyone_in_domain(user_domain):
                if entry.key in seen_keys:
                    continue
                book = self._repo_addressbook.find_by_key_only(entry.key)
                if (book is not None and book.user_uid != user_uid
                        and get_domain_from_mail(book.user_uid) == user_domain):
                    shared.append(book)
                    seen_keys.add(entry.key)
        return shared

    def get_all(self, user_uid: str, user_sources: dict[str, UserSourceSettingsObj] | None = None) -> list[ContactSource]:
        """Return a source for every address book owned by, or shared with, user_uid (directory later).

        This is the access-resolution set: it ignores subscriptions. Listings shown to the user
        (address book list, transverse contact search, autocompletion) go through :meth:`get_listed`.
        """
        owned: list[CardAddressBook] = self._repo_addressbook.find_all(user_uid)
        return [self.get(book, user_sources) for book in owned + self.get_shared_addressbooks(user_uid)]

    def get_listed(
        self, user_uid: str, shared_keys: Iterable[str], user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> list[ContactSource]:
        """Return the address books listed for user_uid: every owned book, plus the shared ones in shared_keys.

        shared_keys are the user's subscriptions (folders.ADDRESSBOOKS.SUBS). Each one is resolved
        through :meth:`get_by_key` and must still grant can_view, so a subscription whose share was
        revoked or downgraded (or whose book was deleted) is silently dropped: a subscription never
        grants access on its own.
        """
        owned: list[CardAddressBook] = self._repo_addressbook.find_all(user_uid)
        sources: list[ContactSource] = [self.get(book, user_sources) for book in owned]
        seen_keys: set[str | None] = {book.key for book in owned}
        for key in shared_keys:
            if key in seen_keys:
                continue
            source: ContactSource | None = self.get_by_key(user_uid, key, user_sources)
            if source is None or self._share is None:
                continue
            book: CardAddressBook = source.addressbook
            if self._share.has_right(user_uid, book.user_uid, key, RIGHT_VIEW):
                sources.append(source)
                seen_keys.add(key)
        return sources

    def _listing_sources(
        self, user_uid: str, listed_shared_keys: Iterable[str] | None,
        user_sources: dict[str, UserSourceSettingsObj] | None,
    ) -> list[ContactSource]:
        """Sources spanned by a transverse listing: the listed ones, or every accessible one when None."""
        if listed_shared_keys is None:
            return self.get_all(user_uid, user_sources)
        return self.get_listed(user_uid, listed_shared_keys, user_sources)

    def get_default(self, user_uid: str) -> ContactSource | None:
        """Return the default address book source for user_uid, or None if the user has none."""
        book: CardAddressBook | None = self._repo_addressbook.get_default_for_user(user_uid)
        return self.get(book) if book is not None else None

    def get_by_key(
        self, user_uid: str, key: str, user_sources: dict[str, UserSourceSettingsObj] | None = None,
    ) -> ContactSource | None:
        """Return the source for a specific address book, or None if not found.

        Resolves address books owned by user_uid, shared with user_uid directly (sogo6_acl),
        and shared with "anyone" when user_uid shares the owner's mail domain (see
        ShareContact.get_user_or_anyone).
        """
        # TODO directory: route on the key. Directory books carry a reserved "dir:<source_uid>"
        # prefix (a raw UUID never starts with it), so the branch is unambiguous: strip the prefix,
        # look the source_uid up in user_sources, build a synthetic directory book. A plain UUID
        # falls through to the DB lookup below. Blocked on the user source query primitive.
        book = self._repo_addressbook.find_by_key(user_uid, key)
        if book is None and self._share is not None:
            candidate: CardAddressBook | None = self._repo_addressbook.find_by_key_only(key)
            if candidate is not None and self._share.get_user_or_anyone(user_uid, candidate.user_uid, key) is not None:
                book = candidate
        return self.get(book, user_sources) if book is not None else None

    def get_contacts(  # pylint: disable=too-many-locals
        self, user_uid: str, search: str | None = None, offset: int = 0, limit: int = 0,
        sort_by: str | None = None, order: Order = Order.ASC, addressbook_key: str | None = None,
        user_sources: dict[str, UserSourceSettingsObj] | None = None, resolve_ab: bool = True,
        listed_shared_keys: Iterable[str] | None = None, categories: list[str] | None = None,
    ) -> tuple[list[CardContact], int]:
        """Return a page of contacts plus the total count.

        When addressbook_key is given, the query is scoped to that single address book (DB-level
        pagination). When None, contacts from every source of the user are merged, sorted by display
        name and paginated in memory - the seam through which the LDAP directory will also contribute.

        When resolve_ab is True, each returned contact is stamped with its originating address book
        name (display only) from a local key->name cache built from the sources already loaded - no
        extra query, no Redis. Callers that do not need the provenance can pass resolve_ab=False.

        :param user_uid: Owner of the address books to query.
        :param search: Optional full-text query.
        :param offset: Number of contacts to skip (pagination).
        :param limit: Maximum number of contacts to return (0 = no limit).
        :param sort_by: Sort column applied at the DB level for the single-book case.
        :param order: Sort direction (ascending or descending).
        :param addressbook_key: Restrict to one book, or None to span all the user's books.
        :param user_sources: Domain user sources keyed by source_uid; the US_IS_ADDRESSBOOK ones are surfaced as directory books (None = local DB only).
        :param resolve_ab: When True, stamp each contact with its address book name for the response.
        :param listed_shared_keys: Transverse case only - when not None, span the owned books plus
            these shared ones (see :meth:`get_listed`); when None, every accessible book.
        :param categories: Labels to filter on: a contact is kept when it carries at least one of them
            (None: no label filter). Directory entries carry no label.
        :return: A tuple (contacts page, total count matching the filter).
        """
        if addressbook_key is not None:
            source = self.get_by_key(user_uid, addressbook_key, user_sources)
            if source is None:
                raise RequestException(error=err.ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND)
            page: list[CardContact] = source.get_contacts(search, offset, limit, sort_by, order, categories)
            if resolve_ab:
                self._stamp_addressbook_name(page, {source.addressbook.key: source.addressbook.name})
            return page, source.count_contacts(search, categories)

        sources = self._listing_sources(user_uid, listed_shared_keys, user_sources)
        book_names: dict[str | None, str] = {src.addressbook.key: src.addressbook.name for src in sources}

        if all(isinstance(src, ContactSourceDb) for src in sources):
            # Single DB query across every book, paginated and sorted at the DB level (no full load).
            book_keys: list[str] = [src.addressbook.require_key for src in sources]
            sort_column: str = sort_by if sort_by in SORTABLE_COLUMNS else tbl.COL_CT_DISPLAY_NAME.name
            repo: RepositoryContact = RepositoryContact(self._db)
            page = repo.find_by_addressbooks(book_keys, search, offset, limit, sort_column, order, categories)
            if resolve_ab:
                self._stamp_addressbook_name(page, book_names)
            return page, repo.count_by_addressbooks(book_keys, search, categories)

        # Mixed sources (a directory contributes): merge and paginate in memory.
        contacts: list[CardContact] = []
        for source in sources:
            contacts.extend(source.get_contacts(search, categories=categories))
        contacts.sort(key=lambda contact: (contact.display_name or "").casefold(), reverse=order == Order.DESC)
        total: int = len(contacts)
        page = contacts[offset:offset + limit] if limit else contacts[offset:]
        if resolve_ab:
            self._stamp_addressbook_name(page, book_names)
        return page, total

    def search_all_lists(
        self, user_uid: str, search: str | None = None, limit: int = 0,
        user_sources: dict[str, UserSourceSettingsObj] | None = None, resolve_ab: bool = True,
        listed_shared_keys: Iterable[str] | None = None,
    ) -> list[CardList]:
        """Return the user's distribution lists across every book (transverse), for autocomplete.

        Lists from every source are merged, sorted by name, then capped to limit (the cap is on the
        number of lists, not on members). Each surviving list is stamped with its originating address
        book name and has its members fully resolved to their CardContact (exhaustively, so a
        suggestion can expand to every recipient); resolution stays within the list's own book.
        listed_shared_keys restricts the shared books spanned, as in :meth:`get_contacts`.
        """
        sources = self._listing_sources(user_uid, listed_shared_keys, user_sources)
        source_by_book: dict[str | None, ContactSource] = {src.addressbook.key: src for src in sources}
        lists: list[CardList] = []
        for source in sources:
            lists.extend(source.get_lists(search))
        lists.sort(key=lambda card_list: (card_list.name or "").casefold())
        if limit:
            lists = lists[:limit]
        for card_list in lists:
            list_source: ContactSource | None = source_by_book.get(card_list.addressbook_key)
            if list_source is None:
                continue
            if resolve_ab:
                card_list.addressbook_name = list_source.addressbook.name
            card_list.member_contacts = [
                contact for contact in (list_source.get_contact_by_key(key) for key in card_list.members)
                if contact is not None
            ]
        return lists

    @staticmethod
    def _stamp_addressbook_name(contacts: list[CardContact], book_names: dict[str | None, str]) -> None:
        """Stamp each contact's originating address book name (display only) from a key->name cache."""
        for contact in contacts:
            contact.addressbook_name = book_names.get(contact.addressbook_key)

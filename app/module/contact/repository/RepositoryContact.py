from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.config.db import tables as tbl
from app.module.contact.model.CardContact import CardContact
from app.module.contact.model.enums.CardKind import CardKind
from app.module.contact.serializer.CardContactDeserializerDict import CardContactDeserializerDict
from app.module.contact.serializer.CardContactSerializerDict import CardContactSerializerDict
from app.utils import errors as err
from app.utils.datetime.DateTimeUtils import to_utc
from app.utils.db.Condition import (AndCondition, Condition, EqualCondition, FullTextCondition, JsonArrayContainsAnyCondition,
                                    Order, OrCondition, TrueCondition)
from app.utils.db.FullTextValue import FullTextValue
from app.utils.exceptions import BugException, RequestException
from app.utils.logger.logger import logger_contact
from app.utils.maths.sogo_hash import generate_uuid
from app.utils.strings import strip_accents

if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL


_ALL_COLS_NAME: tuple[str, ...] = tuple(col.name for col in tbl.ALL_CT_COL)
_INSERT_COLS: tuple[str, ...] = tuple(col.name for col in tbl.ALL_CT_COL if col.name != tbl.COL_ID.name)

_serializer = CardContactSerializerDict()
_deserializer = CardContactDeserializerDict()
# Key of the labels (vCard CATEGORIES) in the contact_data blob, written by CardContactSerializerDict
CATEGORIES_KEY: str = "categories"


class RepositoryContact:
    """Handles all DB reads and writes for sogo6_contacts_contacts."""

    def __init__(self, db: ClientSQL) -> None:
        """Bind the repository to a SQL client."""
        self._db = db

    @staticmethod
    def _build_search_vector(contact: CardContact) -> str:
        """Build a plain-text, accent-insensitive search index from the contact's textual fields.

        The same normalization (strip_accents) is applied to the stored vector and to the query,
        so the match works regardless of the PostgreSQL text-search config or MariaDB collation.
        """
        parts: list[str] = [contact.display_name or ""]
        for value in (contact.first_name, contact.last_name, contact.nickname, contact.organization, contact.note):
            if value:
                parts.append(value)
        parts.extend(email.value for email in contact.emails)
        parts.extend(phone.number for phone in contact.phones)
        return strip_accents(" ".join(parts))

    @staticmethod
    def _row_to_contact(row: tuple) -> CardContact:
        """Map a DB row (ordered per ALL_CT_COL) to a CardContact.

        The full fiche is rebuilt from the JSON blob, then the relational columns (authoritative)
        override their blob counterparts.
        """
        d = dict(zip(_ALL_COLS_NAME, row))
        contact = _deserializer.deserialize(d[tbl.COL_CT_CONTACT_DATA.name])

        contact.db_id = d[tbl.COL_ID.name]
        contact.key = d[tbl.COL_CT_KEY.name]
        contact.addressbook_key = d[tbl.COL_CT_ADDRESSBOOK_KEY.name]
        contact.uid = d[tbl.COL_CT_UID.name]
        contact.kind = CardKind(d[tbl.COL_CT_KIND.name])
        contact.display_name = d[tbl.COL_CT_DISPLAY_NAME.name]
        contact.last_name = d[tbl.COL_CT_LAST_NAME.name]
        contact.first_name = d[tbl.COL_CT_FIRST_NAME.name]
        contact.organization = d[tbl.COL_CT_ORGANIZATION.name]
        contact.created_at = to_utc(d[tbl.COL_CT_CREATED_AT.name]) if d[tbl.COL_CT_CREATED_AT.name] is not None else None
        contact.updated_at = to_utc(d[tbl.COL_CT_UPDATED_AT.name]) if d[tbl.COL_CT_UPDATED_AT.name] is not None else None
        return contact

    def insert(self, contact: CardContact) -> CardContact:
        """Persist a new contact and return it with id and key populated."""
        now = datetime.now(timezone.utc)
        contact.key = generate_uuid()
        contact.created_at = now
        contact.updated_at = now

        values = [[
            contact.key,
            contact.addressbook_key,
            contact.uid,
            contact.kind.value,
            contact.last_name,
            contact.first_name,
            contact.organization,
            contact.display_name,
            False,
            FullTextValue(RepositoryContact._build_search_vector(contact)),
            _serializer.serialize(contact),
            contact.created_at,
            contact.updated_at,
        ]]

        try:
            inserted = self._db.insert_in_table(
                table_name=tbl.TABLE_CONTACT.name,
                column_tuple=_INSERT_COLS,
                values_tuple=values,
            )
        except BugException as exc:
            logger_contact.error("Unique violation inserting contact uid=%s book=%s: %s", contact.uid, contact.addressbook_key, exc)
            raise RequestException(error=err.ERROR_CONTACT_DUPLICATE) from exc

        if inserted != 1:
            logger_contact.error("Contact insert affected %s rows instead of 1 (uid=%s)", inserted, contact.uid)
            raise BugException("Contact insert did not affect exactly 1 row")

        fetched = self.find_by_key(contact.require_addressbook_key, contact.require_key)
        if fetched is None:
            raise BugException(f"Contact key={contact.key} was inserted but could not be fetched back")
        return fetched

    def update(self, contact: CardContact) -> None:
        """Update an existing contact. contact.db_id must be set."""
        if contact.db_id is None:
            raise BugException("RepositoryContact.update called with contact.db_id=None")

        contact.updated_at = datetime.now(timezone.utc)
        update_cols = (
            tbl.COL_CT_UID.name,
            tbl.COL_CT_KIND.name,
            tbl.COL_CT_LAST_NAME.name,
            tbl.COL_CT_FIRST_NAME.name,
            tbl.COL_CT_ORGANIZATION.name,
            tbl.COL_CT_DISPLAY_NAME.name,
            tbl.COL_CT_SEARCH_VECTOR.name,
            tbl.COL_CT_CONTACT_DATA.name,
            tbl.COL_CT_UPDATED_AT.name,
        )
        values = [
            contact.uid,
            contact.kind.value,
            contact.last_name,
            contact.first_name,
            contact.organization,
            contact.display_name,
            FullTextValue(RepositoryContact._build_search_vector(contact)),
            _serializer.serialize(contact),
            contact.updated_at,
        ]

        updated = self._db.update_in_table(
            table_name=tbl.TABLE_CONTACT.name,
            column_tuple=update_cols,
            values_list=values,
            condition=EqualCondition(tbl.COL_ID.name, contact.db_id),
        )

        if updated == 0:
            logger_contact.error("Contact db_id=%s not found on update", contact.db_id)
            raise RequestException(error=err.ERROR_CONTACT_NOT_FOUND)

    def find_by_key(self, addressbook_key: str, key: str) -> CardContact | None:
        """Return a single contact by key within the given address book, or None."""
        condition = AndCondition(
            AndCondition(
                EqualCondition(tbl.COL_CT_KEY.name, key),
                EqualCondition(tbl.COL_CT_ADDRESSBOOK_KEY.name, addressbook_key),
            ),
            EqualCondition(tbl.COL_CT_IS_DELETED.name, False),
        )
        # pylint: disable=duplicate-code
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_CONTACT,
            columns=tbl.TABLE_CONTACT.columns,
            condition=condition,
            limit=1,
        ))
        # pylint: enable=duplicate-code
        if not rows:
            return None
        return self._row_to_contact(rows[0])

    def find_by_uid(self, addressbook_key: str, uid: str) -> CardContact | None:
        """Return a single contact by vCard UID within the given address book, or None."""
        condition = AndCondition(
            AndCondition(
                EqualCondition(tbl.COL_CT_UID.name, uid),
                EqualCondition(tbl.COL_CT_ADDRESSBOOK_KEY.name, addressbook_key),
            ),
            EqualCondition(tbl.COL_CT_IS_DELETED.name, False),
        )
        # pylint: disable=duplicate-code
        rows = list(self._db.select_from_table(
            table=tbl.TABLE_CONTACT,
            columns=tbl.TABLE_CONTACT.columns,
            condition=condition,
            limit=1,
        ))
        # pylint: enable=duplicate-code
        if not rows:
            return None
        return self._row_to_contact(rows[0])

    @staticmethod
    def _listing_conditions(
        base: Condition, search: str | None, categories: list[str] | None,
    ) -> tuple[Condition, FullTextCondition | None]:
        """Add the optional search and label filters to the base condition of a listing.

        :param base: Address book and is_deleted condition.
        :param search: Optional full-text query, matched against the search_vector column.
        :param categories: Optional labels: a contact is kept when its CATEGORIES hold at least one of
            them (contact_data -> categories, compared without case). None means no label filter.
        :return: The whole condition, and the full-text condition used to rank by relevance (or None).
        """
        condition: Condition = base
        search_condition = FullTextCondition(tbl.COL_CT_SEARCH_VECTOR.name, strip_accents(search)) if search else None
        if search_condition is not None:
            condition = AndCondition(condition, search_condition)
        if categories is not None:
            condition = AndCondition(condition, JsonArrayContainsAnyCondition(
                tbl.COL_CT_CONTACT_DATA.name, categories, json_key=CATEGORIES_KEY, ignore_case=True))
        return condition, search_condition

    @staticmethod
    def _in_addressbook(addressbook_key: str) -> Condition:
        """A condition matching the non-deleted rows of one address book."""
        return AndCondition(
            EqualCondition(tbl.COL_CT_ADDRESSBOOK_KEY.name, addressbook_key),
            EqualCondition(tbl.COL_CT_IS_DELETED.name, False),
        )

    def find_by_addressbook(  # pylint: disable=too-many-arguments
        self,
        addressbook_key: str,
        search: str | None = None,
        offset: int = 0,
        limit: int = 0,
        sort_by: str = tbl.COL_CT_DISPLAY_NAME.name,
        order: Order = Order.ASC,
        categories: list[str] | None = None,
    ) -> list[CardContact]:
        """Return non-deleted contacts of an address book, paginated and sorted.

        When search is provided, a full-text filter is applied against the search_vector column
        (token match via the database full-text index, not a substring match) and results are
        ordered by relevance first, then by sort_by as a tiebreaker. When categories is provided,
        only the contacts carrying at least one of these labels are kept.
        """
        condition, search_condition = self._listing_conditions(
            self._in_addressbook(addressbook_key), search, categories)
        rows = self._db.select_from_table(
            table=tbl.TABLE_CONTACT,
            columns=tbl.TABLE_CONTACT.columns,
            condition=condition,
            offset=offset,
            limit=limit,
            sort_by=sort_by,
            order=order,
            rank_by=search_condition,
        )
        return [self._row_to_contact(row) for row in rows]

    def count_by_addressbook(
        self, addressbook_key: str, search: str | None = None, categories: list[str] | None = None,
    ) -> int:
        """Return the number of non-deleted contacts in an address book (for pagination total)."""
        condition, _ = self._listing_conditions(self._in_addressbook(addressbook_key), search, categories)
        rows = self._db.select_from_table(
            table=tbl.TABLE_CONTACT,
            columns=[tbl.COL_CT_KEY],
            condition=condition,
        )
        return sum(1 for _ in rows)

    @staticmethod
    def _in_addressbooks(addressbook_keys: list[str]) -> Condition:
        """A condition matching the non-deleted rows whose addressbook_key is any of the given keys."""
        condition: Condition = EqualCondition(tbl.COL_CT_ADDRESSBOOK_KEY.name, addressbook_keys[0])
        for key in addressbook_keys[1:]:
            condition = OrCondition(condition, EqualCondition(tbl.COL_CT_ADDRESSBOOK_KEY.name, key))
        return AndCondition(condition, EqualCondition(tbl.COL_CT_IS_DELETED.name, False))

    def find_by_addressbooks(  # pylint: disable=too-many-arguments
        self, addressbook_keys: list[str], search: str | None = None, offset: int = 0, limit: int = 0,
        sort_by: str = tbl.COL_CT_DISPLAY_NAME.name, order: Order = Order.ASC,
        categories: list[str] | None = None,
    ) -> list[CardContact]:
        """Transverse listing: non-deleted contacts across several books, paginated and sorted at the DB level."""
        if not addressbook_keys:
            return []
        condition, search_condition = self._listing_conditions(
            self._in_addressbooks(addressbook_keys), search, categories)
        rows = self._db.select_from_table(
            table=tbl.TABLE_CONTACT, columns=tbl.TABLE_CONTACT.columns, condition=condition,
            offset=offset, limit=limit, sort_by=sort_by, order=order, rank_by=search_condition,
        )
        return [self._row_to_contact(row) for row in rows]

    def count_by_addressbooks(
        self, addressbook_keys: list[str], search: str | None = None, categories: list[str] | None = None,
    ) -> int:
        """Return the number of non-deleted contacts across several books (transverse pagination total)."""
        if not addressbook_keys:
            return 0
        condition, _ = self._listing_conditions(self._in_addressbooks(addressbook_keys), search, categories)
        rows = self._db.select_from_table(
            table=tbl.TABLE_CONTACT, columns=[tbl.COL_CT_KEY], condition=condition,
        )
        return sum(1 for _ in rows)

    def delete_by_key(self, addressbook_key: str, key: str, hard_delete: bool = False) -> None:
        """Soft-delete (or hard-delete) a single contact row by its opaque key."""
        condition = AndCondition(
            EqualCondition(tbl.COL_CT_KEY.name, key),
            EqualCondition(tbl.COL_CT_ADDRESSBOOK_KEY.name, addressbook_key),
        )
        if hard_delete:
            self._db.delete_row_in_table(table_name=tbl.TABLE_CONTACT.name, condition=condition)
        else:
            now: datetime = datetime.now(timezone.utc)
            self._db.update_in_table(
                table_name=tbl.TABLE_CONTACT.name,
                column_tuple=(tbl.COL_CT_IS_DELETED.name, tbl.COL_CT_UPDATED_AT.name),
                values_list=[True, now],
                condition=condition,
            )

    def delete_all(self, addressbook_key: str, hard_delete: bool = False) -> None:
        """Remove all contacts of an address book, physically or as tombstones.

        Hard delete physically removes the rows. Soft delete (the default) marks every contact
        is_deleted and detaches it from the book by clearing addressbook_key, so the book row can
        be dropped while the contact tombstones survive for CardDAV sync reports.
        """
        condition = EqualCondition(tbl.COL_CT_ADDRESSBOOK_KEY.name, addressbook_key)
        if hard_delete:
            self._db.delete_row_in_table(table_name=tbl.TABLE_CONTACT.name, condition=condition)
        else:
            now: datetime = datetime.now(timezone.utc)
            self._db.update_in_table(
                table_name=tbl.TABLE_CONTACT.name,
                column_tuple=(tbl.COL_CT_IS_DELETED.name, tbl.COL_CT_ADDRESSBOOK_KEY.name, tbl.COL_CT_UPDATED_AT.name),
                values_list=[True, None, now],
                condition=condition,
            )

    def purge_deleted(self) -> int:
        """Physically remove every soft-deleted contact row (is_deleted = True).

        Returns the number of rows deleted. Covers both individually deleted contacts and the
        tombstones detached from a deleted address book (addressbook_key NULL), once they are no
        longer needed for CardDAV sync reports. Reclaims DB space.
        """
        return self._db.delete_row_in_table(
            table_name=tbl.TABLE_CONTACT.name,
            condition=EqualCondition(tbl.COL_CT_IS_DELETED.name, True),
        )

    def all_keys(self) -> set[str]:
        """Return the opaque keys of every contact row still present (used for orphan detection)."""
        rows = self._db.select_from_table(
            table=tbl.TABLE_CONTACT,
            columns=[tbl.COL_CT_KEY],
            condition=TrueCondition(),
        )
        return {row[0] for row in rows}

    def all_photo_values(self) -> set[str]:
        """Return every photo value referenced across all contacts (used to detect orphan media blobs).

        Photos live in the JSON blob, so this scans contact_data and reads each contact's photos
        through the deserializer rather than the raw blob layout; the caller filters the storage
        references out of the returned set.
        """
        rows = self._db.select_from_table(
            table=tbl.TABLE_CONTACT,
            columns=[tbl.COL_CT_CONTACT_DATA],
            condition=TrueCondition(),
        )
        values: set[str] = set()
        for (data,) in rows:
            if data:
                values.update(_deserializer.deserialize(data).photos)
        return values

"""Unit tests for RepositoryContact pure helpers (search vector + row mapping)."""
from unittest.mock import MagicMock

from app.config.db import tables as tbl
from app.module.contact.model.CardContact import CardContact
from app.module.contact.model.CardEmail import CardEmail
from app.module.contact.model.enums.CardKind import CardKind
from app.module.contact.repository.RepositoryContact import RepositoryContact
from app.module.contact.serializer.CardContactSerializerDict import CardContactSerializerDict
from app.utils.db.Condition import OrCondition

_COLS = tuple(col.name for col in tbl.ALL_CT_COL)
_serializer = CardContactSerializerDict()


def _row(blob, **overrides):
    base = {name: None for name in _COLS}
    base.update(id=1, key="ct-k", addressbook_key="ab-k", uid="u1", kind="individual",
                last_name="Doe", first_name="John", organization=None, display_name="John Doe",
                is_deleted=False, search_vector="", contact_data=blob)
    base.update(overrides)
    return tuple(base[name] for name in _COLS)


# ========== _build_search_vector ==========

def test_build_search_vector_includes_names_org_and_emails():
    contact = CardContact(display_name="Joel Foo", organization="Acme", nickname="Jojo",
                          emails=[CardEmail(value="joel@acme.com")])
    vector = RepositoryContact._build_search_vector(contact)
    for token in ("joel", "foo", "acme", "jojo", "joel@acme.com"):
        assert token in vector


def test_build_search_vector_strips_accents():
    vector = RepositoryContact._build_search_vector(CardContact(display_name="Joël"))
    assert "joel" in vector


# ========== _row_to_contact ==========

def test_row_to_contact_rebuilds_from_blob_and_overrides_relational():
    blob = _serializer.serialize(CardContact(
        uid="u1", display_name="John Doe", first_name="John", last_name="Doe",
        kind=CardKind.INDIVIDUAL, emails=[CardEmail(value="john@x.com", types=["work"])],
    ))
    contact = RepositoryContact._row_to_contact(_row(blob, key="ct-k", last_name="Override"))
    # Content fields come from the blob...
    assert contact.emails == [CardEmail(value="john@x.com", types=["work"])]
    # ...relational columns are authoritative.
    assert contact.key == "ct-k"
    assert contact.db_id == 1
    assert contact.addressbook_key == "ab-k"
    assert contact.last_name == "Override"


# ========== delete_all ==========

def test_delete_all_soft_tombstones_and_detaches():
    db = MagicMock()
    RepositoryContact(db).delete_all("ab-k", hard_delete=False)
    db.delete_row_in_table.assert_not_called()
    kwargs = db.update_in_table.call_args.kwargs
    cols, vals = kwargs["column_tuple"], kwargs["values_list"]
    assert vals[cols.index(tbl.COL_CT_IS_DELETED.name)] is True
    assert vals[cols.index(tbl.COL_CT_ADDRESSBOOK_KEY.name)] is None  # detached from the deleted book


def test_delete_all_hard_physically_removes():
    db = MagicMock()
    RepositoryContact(db).delete_all("ab-k", hard_delete=True)
    db.delete_row_in_table.assert_called_once()
    db.update_in_table.assert_not_called()


# ========== transverse listing (find/count_by_addressbooks) ==========

def test_find_by_addressbooks_empty_keys_skips_query():
    db = MagicMock()
    repo = RepositoryContact(db)
    assert repo.find_by_addressbooks([]) == []
    assert repo.count_by_addressbooks([]) == 0
    db.select_from_table.assert_not_called()  # no SQL for a user with no books


def test_find_by_addressbooks_queries_once_paginated():
    db = MagicMock()
    db.select_from_table.return_value = iter([])
    RepositoryContact(db).find_by_addressbooks(["a", "b", "c"], search="x", offset=5, limit=10)
    kwargs = db.select_from_table.call_args.kwargs
    assert kwargs["offset"] == 5 and kwargs["limit"] == 10  # DB-level pagination, single query
    db.select_from_table.assert_called_once()


# ========== all_photo_values ==========

def test_all_photo_values_collects_through_deserializer():
    db = MagicMock()
    db.select_from_table.return_value = [
        (_serializer.serialize(CardContact(display_name="A", photos=["ref1", "ref2"])),),
        (_serializer.serialize(CardContact(display_name="B", photos=["ref2", "ref3"])),),
        (None,),  # rows with no blob are skipped
    ]
    assert RepositoryContact(db).all_photo_values() == {"ref1", "ref2", "ref3"}


# ========== object_name ==========

def test_row_to_contact_reads_the_object_name():
    blob = _serializer.serialize(CardContact(uid="u1", display_name="John Doe"))
    assert RepositoryContact._row_to_contact(_row(blob, object_name="u1.vcf")).object_name == "u1.vcf"


def test_insert_writes_the_object_name():
    db = MagicMock()
    db.insert_in_table.return_value = 1
    db.select_from_table.return_value = [_row(_serializer.serialize(CardContact(uid="u1", display_name="John")))]
    RepositoryContact(db).insert(CardContact(uid="u1", display_name="John", addressbook_key="ab-k",
                                             object_name="card.vcf"))
    kwargs = db.insert_in_table.call_args.kwargs
    assert kwargs["values_tuple"][0][kwargs["column_tuple"].index(tbl.COL_CT_OBJECT_NAME.name)] == "card.vcf"


def test_find_by_addressbook_of_object_names():
    db = MagicMock()
    db.select_from_table.return_value = []
    RepositoryContact(db).find_by_addressbook("ab-k", object_names=["a.vcf", "b.vcf"])
    by_names = db.select_from_table.call_args.kwargs["condition"].conditions[1]
    assert isinstance(by_names, OrCondition)
    assert [(c.param_name, c.param_value) for c in by_names.conditions] == [
        ("object_name", "a.vcf"),
        ("object_name", "b.vcf"),
    ]


def test_find_by_addressbook_without_object_name_reads_nothing():
    db = MagicMock()
    assert RepositoryContact(db).find_by_addressbook("ab-k", object_names=[]) == []
    db.select_from_table.assert_not_called()


def test_find_by_addressbook_of_object_names_by_batches(monkeypatch):
    monkeypatch.setattr(RepositoryContact, "_VALUES_PER_READ", 2)
    db = MagicMock()
    db.select_from_table.return_value = []
    RepositoryContact(db).find_by_addressbook("ab-k", object_names=["a.vcf", "b.vcf", "c.vcf"])
    by_names = [call.kwargs["condition"].conditions[1] for call in db.select_from_table.call_args_list]
    assert [[c.param_value for c in by_names[0].conditions], by_names[1].param_value] == [["a.vcf", "b.vcf"], "c.vcf"]

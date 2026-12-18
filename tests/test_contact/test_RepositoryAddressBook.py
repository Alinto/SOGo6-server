"""Unit tests for RepositoryAddressBook row mapping and writes of the ctag."""
from app.config.db import tables as tbl
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.enums.CardSourceType import CardSourceType
from app.module.contact.repository.RepositoryAddressBook import RepositoryAddressBook
from app.utils.db.Condition import IsNullCondition

_COLS = tuple(col.name for col in tbl.ALL_AB_COL)


def _row(**overrides):
    base = {name: None for name in _COLS}
    base.update(id=1, key="ab-k", user_uid="alice@example.com", is_default=True,
                source_type="local", name="Personal", description="d", ctag=3, sync_config=None)
    base.update(overrides)
    return tuple(base[name] for name in _COLS)


def test_row_to_addressbook_maps_fields():
    book = RepositoryAddressBook._row_to_addressbook(_row())
    assert book.id == 1
    assert book.key == "ab-k"
    assert book.user_uid == "alice@example.com"
    assert book.is_default is True
    assert book.source_type == CardSourceType.LOCAL
    assert book.name == "Personal"
    assert book.ctag == 3


def test_row_to_addressbook_carddav_source():
    book = RepositoryAddressBook._row_to_addressbook(_row(source_type="carddav"))
    assert book.source_type == CardSourceType.CARDDAV


# ========== increment_ctag and update ==========


class FakeDb:
    def __init__(self, ctags, updated=0):
        self.ctags = ctags
        self.updated = updated
        self.updates = []

    def select_from_table(self, table, columns, condition, limit=0):
        return iter([(self.ctags[condition.param_value],)] if condition.param_value in self.ctags else [])

    def update_in_table(self, table_name, column_tuple, values_list, condition):
        self.updates.append((column_tuple, values_list, condition))
        return self.updated


def test_increment_ctag_on_condition_of_the_value_read():
    db = FakeDb({"ab-k": 4})
    RepositoryAddressBook(db).increment_ctag("ab-k")
    [(columns, values, condition)] = db.updates
    assert columns == ("ctag", "updated_at")
    assert values[0] == 5
    assert repr(condition) == "AndCondition(EqualCondition(key == 'ab-k') AND EqualCondition(ctag == 4))"


def test_increment_ctag_never_set():
    db = FakeDb({"ab-k": None})
    RepositoryAddressBook(db).increment_ctag("ab-k")
    [(_, values, condition)] = db.updates
    assert values[0] == 1
    assert isinstance(condition.conditions[1], IsNullCondition)


def test_increment_ctag_of_an_unknown_addressbook():
    db = FakeDb({})
    RepositoryAddressBook(db).increment_ctag("ab-k")
    assert not db.updates


def test_update_leaves_the_ctag():
    db = FakeDb({}, updated=1)
    book = CardAddressBook(user_uid="u", name="Personal", key="ab-k", id=1, source_type=CardSourceType.LOCAL, ctag=0)
    RepositoryAddressBook(db).update(book)
    [(columns, _, _)] = db.updates
    assert "ctag" not in columns

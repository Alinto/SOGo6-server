"""
ClientSQLUserSource: columns named in the SELECT, and their cache per process
"""
from collections import OrderedDict
from typing import Any

import pytest

from app.manager.db import ClientSQLUserSource as module_us
from app.manager.db.ClientSQLUserSource import ClientSQLUserSource, clear_columns_cache
from app.utils import errors as err
from app.utils import exceptions as exc
from app.utils.db.Condition import EqualCondition, TrueCondition

# Physical order of the table, and the order INFORMATION_SCHEMA may give without ORDER BY
TABLE_ORDER = ["uid", "mail", "password", "cn", "ou", "kind", "multibooking"]
SHUFFLED_ORDER = ["multibooking", "mail", "password", "uid", "ou", "kind", "cn"]
ROOM = {"uid": "room@example.org", "mail": "room@example.org", "password": "secret", "cn": "Room",
        "ou": "example.org", "kind": "location", "multibooking": 2}


class FakeSQL:
    """
    SQL client answering like a database: get_table_info in a given order, rows of a SELECT in the order
    of the columns asked (the physical order for SELECT *)
    """
    def __init__(self, info_order: list[str], rows: list[dict[str, Any]]):
        self.info_order = info_order
        self.rows = rows
        self.info_calls = 0
        self.selects: list[dict[str, Any]] = []

    def get_table_info(self, table_name: str) -> OrderedDict | None:
        self.info_calls += 1
        if not self.info_order:
            return None
        return OrderedDict((name, "text") for name in self.info_order)

    def select_from_table(self, table, columns, condition, limit=0, offset=0, sort_by=None, order=None):
        self.selects.append({"columns": [c.name for c in columns], "sort_by": sort_by, "limit": limit})
        names = [c.name for c in columns] or TABLE_ORDER
        for row in self.rows:
            yield tuple(row[name] for name in names)

    def count_row_in_table(self, table_name, condition):
        return len(self.rows)


@pytest.fixture(autouse=True)
def empty_cache():
    clear_columns_cache()
    yield
    clear_columns_cache()


def make_client(monkeypatch, fake: FakeSQL, extra_fields: list[str] | None = None, table: str = "sogo_users"
                ) -> ClientSQLUserSource:
    monkeypatch.setattr(module_us, "import_and_instantiate_manager", lambda **_: fake)
    return ClientSQLUserSource(db_type="postgresql", db_param={"db_host": "db", "db_port": 5432, "db_name": "sogo"},
                               db_table=table, db_uid="uid", db_mails=["mail"], db_cn="cn", db_pwd="password",
                               db_ou="ou", db_pwd_algo="plain", db_search=[], db_extra_fields=extra_fields)


def test_shuffled_columns_still_map(monkeypatch):
    """INFORMATION_SCHEMA order differs from the table: every value stays under its column"""
    fake = FakeSQL(SHUFFLED_ORDER, [ROOM])
    client = make_client(monkeypatch, fake, ["kind", "multibooking"])

    user = client.get_user_info("room@example.org", EqualCondition("uid", "room@example.org"), "", "", "")
    assert user["uid"] == ["room@example.org"]
    assert user["cn"] == ["Room"]
    assert user["multibooking"] == [2]
    assert fake.selects[0]["columns"] == SHUFFLED_ORDER

    found = list(client.search_user("", TrueCondition(), 10, 0, "cn", "asc", "", "", ""))
    assert found[0] == {"total": 1}
    assert found[1]["kind"] == ["location"]
    assert fake.selects[1]["sort_by"] == "cn"

    ok, _, info = client.check_login("room@example.org", "secret", "example.org")
    assert ok and info["uid"] == ["room@example.org"]
    assert client.check_login("room@example.org", "wrong", "example.org")[0] is False


def test_unknown_sort_field_skipped(monkeypatch):
    fake = FakeSQL(TABLE_ORDER, [ROOM])
    client = make_client(monkeypatch, fake)
    list(client.search_user("", TrueCondition(), 10, 0, "nope", "asc", "", "", "", with_total=False))
    assert fake.selects[0]["sort_by"] is None


def test_columns_cached_between_clients(monkeypatch):
    """A client lives for one call: the columns are kept for the next clients of the same table"""
    fake = FakeSQL(TABLE_ORDER, [ROOM])
    make_client(monkeypatch, fake).get_user_info("x", TrueCondition(), "", "", "")
    make_client(monkeypatch, fake).get_user_info("x", TrueCondition(), "", "", "")
    assert fake.info_calls == 1
    make_client(monkeypatch, fake, table="other_users").get_user_info("x", TrueCondition(), "", "", "")
    assert fake.info_calls == 2


def test_new_settings_field_reads_again_once(monkeypatch):
    """A field named by the settings and never looked for: read again once, not at every call"""
    fake = FakeSQL(["uid", "mail", "password", "cn", "ou"], [])
    make_client(monkeypatch, fake).get_table_columns()
    assert fake.info_calls == 1

    # The admin adds the column and sets US_FIELD_KIND, no restart
    fake.info_order = TABLE_ORDER
    assert "kind" in make_client(monkeypatch, fake, ["kind"]).get_table_columns()
    assert fake.info_calls == 2

    # A field missing from the table is not looked for at every call
    make_client(monkeypatch, fake, ["missing"]).get_table_columns()
    make_client(monkeypatch, fake, ["missing"]).get_table_columns()
    assert fake.info_calls == 3


def test_columns_read_again_after_ttl(monkeypatch):
    fake = FakeSQL(TABLE_ORDER, [])
    client = make_client(monkeypatch, fake)
    now = [1000.0]
    monkeypatch.setattr(module_us.time, "monotonic", lambda: now[0])
    client.get_table_columns()
    now[0] += module_us.COLUMNS_CACHE_TTL - 1
    client.get_table_columns()
    assert fake.info_calls == 1
    now[0] += 2
    client.get_table_columns()
    assert fake.info_calls == 2


def test_missing_table(monkeypatch):
    fake = FakeSQL([], [])
    client = make_client(monkeypatch, fake)
    with pytest.raises(exc.AggravatedException):
        client.get_user_info("x", TrueCondition(), "", "", "")
    with pytest.raises(exc.AggravatedException):
        next(client.search_user("", TrueCondition(), 10, 0, "", "asc", "", "", ""))
    # Not cached: the table may be created later
    assert module_us._columns_cache == {}  # pylint: disable=protected-access


# ---- password change

class FakeWritableSQL(FakeSQL):
    """FakeSQL recording the updates"""
    def __init__(self, rows, updated: int | Exception = 1):
        super().__init__(TABLE_ORDER, rows)
        self.updated = updated
        self.updates: list[tuple] = []

    def update_in_table(self, table_name, column_tuple, values_list, condition, secret=False):
        self.updates.append((table_name, column_tuple, values_list, condition, secret))
        if isinstance(self.updated, Exception):
            raise self.updated
        return self.updated


def change_error(client, old="secret", new="new") -> tuple:
    with pytest.raises(exc.PasswordChangeException) as e:
        client.change_password("room@example.org", old, new, "example.org")
    return e.value.error, e.value.data


def test_change_password(monkeypatch):
    fake = FakeWritableSQL([ROOM])
    client = make_client(monkeypatch, fake)
    client.prepend_pwd_scheme = True
    client.db_filter = EqualCondition("ou", "example.org")
    client.change_password("room@example.org", "secret", "new", "example.org")
    [(table, columns, values, condition, secret)] = fake.updates
    assert (table, columns, values, secret) == ("sogo_users", ("password",), ["{PLAIN}new"], True)
    # The filter, and the value read before, are in the condition
    user_condition, stored = condition.conditions
    assert [c.param_name for c in user_condition.conditions] == ["uid", "ou"]
    assert (stored.param_name, stored.param_value) == ("password", "secret")


@pytest.mark.parametrize("updated, error", [
    (0, err.ERROR_PWD_CHANGE_FAILED), (RuntimeError("lost"), err.ERROR_PWD_CHANGE_UNCERTAIN),
])
def test_change_password_not_written(monkeypatch, updated, error):
    assert change_error(make_client(monkeypatch, FakeWritableSQL([ROOM], updated)))[0] is error


def test_change_password_refused_before_writing(monkeypatch):
    fake = FakeWritableSQL([ROOM])
    client = make_client(monkeypatch, fake)
    assert change_error(client, old="wrong")[0] is err.ERROR_PWD_WRONG_CURRENT
    assert change_error(make_client(monkeypatch, FakeWritableSQL([])))[0] is err.ERROR_PWD_WRONG_CURRENT
    monkeypatch.setattr(client, "_check_password", lambda *_: True)
    client.pwd_algo = "crypt"
    assert change_error(client)[0] is err.ERROR_PWD_ALGO_NOT_WRITABLE
    client.pwd_algo = "blf-crypt"
    assert change_error(client, new="x" * 73) == (err.ERROR_PWD_POLICY, {"violations": ["len_max_bytes"]})
    assert not fake.updates

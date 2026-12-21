import re
from unittest import mock
from collections import OrderedDict
import pytest
from pytest_mock.plugin import MockerFixture

from mysql.connector import Error, ProgrammingError

from app.manager.db.ClientMySQL import (
    ClientMySQL,
    get_ssl_config,
    str_to_varchar,
    list_to_json,
    table_to_query,
    condition_to_query,
    add_column_to_query,
    modify_column_to_query,
    _row_converters,
    _convert_row,
)
from app.utils.exceptions import RequestException, BugException
from app.utils import constants as cs
from app.utils.db.Condition import EqualCondition, NotEqualCondition, AndCondition, OrCondition, TrueCondition, FullTextCondition, JoinClause, JsonArrayContainsAnyCondition
from app.utils.db.Table import Table, Column, Index


def test_str_to_varchar():
    """
    Test converting a string type to a VARCHAR().
    """
    assert str_to_varchar(255) == "VARCHAR(255)"
    assert str_to_varchar(0) == "VARCHAR(255)"
    assert str_to_varchar(-1) == "VARCHAR(255)"


def test_list_to_json():
    """
    Test converting a list to JSON.
    """
    assert list_to_json() == "JSON"
    assert list_to_json(data_type="str") == "JSON"


def test_table_to_query():
    """
    Test converting a Table object to a SQL CREATE TABLE query.
    """
    col1 = Column(name="test1", data_type="str")
    col2 = Column(name="test2", data_type="int8")
    col3 = Column(name="test3", data_type="serial")
    col4 = Column(name="test4", data_type="dict")
    col5 = Column(name="test5", data_type="json")
    col6 = Column(name="test6", data_type="list", extra_args={"data_type": "str"})
    col7 = Column(name="test7", data_type="str", is_nullable=True, extra_args={"max_len": 255})
    col8 = Column(name="test8", data_type="str", is_unique=True)
    table = Table(
        name="test",
        columns=[col1, col2, col3, col4, col5, col6, col7, col8],
        primary_keys=(col1.name, col2.name),
    )

    sql = table_to_query(table)
    expected = (
        "CREATE TABLE `test` (`test1` VARCHAR(255) NOT NULL, `test2` SMALLINT NOT NULL, "
        "`test3` BIGINT AUTO_INCREMENT NOT NULL, `test4` JSON NOT NULL, `test5` JSON NOT NULL, "
        "`test6` JSON NOT NULL, `test7` VARCHAR(255) , `test8` VARCHAR(255) NOT NULL UNIQUE, "
        "PRIMARY KEY (`test1`, `test2`)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    )
    assert " ".join(sql.split()) == " ".join(expected.split())


def test_add_column_to_query():
    """
    Test the SQL generated to add a column, the default value is passed as a parameter.
    """
    table = Table(name="test", columns=[Column(name="test1", data_type="str")])

    col = Column(name="new", data_type="str", extra_args={"max_len": 64})
    assert add_column_to_query(table, col) == ("ALTER TABLE `test` ADD COLUMN `new` VARCHAR(64) NOT NULL", [])

    col = Column(name="new", data_type="str", is_nullable=True)
    assert add_column_to_query(table, col) == ("ALTER TABLE `test` ADD COLUMN `new` VARCHAR(255)", [])

    col = Column(name="new", data_type="int8", is_unique=True)
    assert add_column_to_query(table, col, default=0) == \
        ("ALTER TABLE `test` ADD COLUMN `new` SMALLINT NOT NULL DEFAULT (%s) UNIQUE", [0])

    col = Column(name="new", data_type="dict")
    assert add_column_to_query(table, col, default={"a": 1}) == \
        ("ALTER TABLE `test` ADD COLUMN `new` JSON NOT NULL DEFAULT (%s)", ['{"a": 1}'])


def test_modify_column_to_query():
    """
    Test the SQL generated to modify a column. UNIQUE must not be repeated, it would create a second index.
    """
    table = Table(name="test", columns=[Column(name="test1", data_type="str")])

    col = Column(name="test1", data_type="str", is_unique=True, extra_args={"max_len": 2048})
    assert modify_column_to_query(table, col) == "ALTER TABLE `test` MODIFY COLUMN `test1` VARCHAR(2048) NOT NULL"

    col = Column(name="test1", data_type="dict", is_nullable=True)
    assert modify_column_to_query(table, col) == "ALTER TABLE `test` MODIFY COLUMN `test1` JSON NULL"


def test_table_to_query_tsvector():
    """A tsvector column degrades to TEXT on MariaDB (no tsvector type)."""
    table = Table(name="test", columns=[Column(name="search_vector", data_type="tsvector")])
    assert "`search_vector` MEDIUMTEXT" in table_to_query(table)


def test_condition_to_query():
    """
    Test converting Condition objects to SQL WHERE clauses.
    """
    a1 = EqualCondition("test", 1)
    sql1, params1 = condition_to_query(a1, add_where=True)
    assert sql1 == "WHERE `test` = %s"
    assert params1 == [1]

    a2 = EqualCondition("test2", "test2")
    sql2, params2 = condition_to_query(a2, add_where=True)
    assert sql2 == "WHERE `test2` = %s"
    assert params2 == ["test2"]

    a3 = NotEqualCondition("test3", 3)
    sql3, params3 = condition_to_query(a3, add_where=True)
    assert sql3 == "WHERE `test3` != %s"
    assert params3 == [3]

    a4 = NotEqualCondition("test4", "test4")
    sql4, params4 = condition_to_query(a4, add_where=True)
    assert sql4 == "WHERE `test4` != %s"
    assert params4 == ["test4"]

    a5 = AndCondition(a1, a2)
    sql5, params5 = condition_to_query(a5, add_where=True)
    assert sql5 == "WHERE (`test` = %s AND `test2` = %s)"
    assert params5 == [1, "test2"]

    a6 = OrCondition(a3, a4)
    sql6, params6 = condition_to_query(a6, add_where=True)
    assert sql6 == "WHERE (`test3` != %s OR `test4` != %s)"
    assert params6 == [3, "test4"]

    a7 = AndCondition(a5, a6)
    sql7, params7 = condition_to_query(a7, add_where=True)
    assert sql7 == "WHERE ((`test` = %s AND `test2` = %s) AND (`test3` != %s OR `test4` != %s))"
    assert params7 == [1, "test2", 3, "test4"]

    # Qualified column names (table.column)
    a8 = EqualCondition("events.key", "abc")
    sql8, params8 = condition_to_query(a8)
    assert sql8 == "`events`.`key` = %s"
    assert params8 == ["abc"]

    a9 = AndCondition(EqualCondition("reminders.is_deleted", False), EqualCondition("calendars.user_uid", "user@test"))
    sql9, _ = condition_to_query(a9, add_where=True)
    assert "`reminders`.`is_deleted`" in sql9
    assert "`calendars`.`user_uid`" in sql9

    a10 = FullTextCondition("search_vector", "team meeting")
    sql10, params10 = condition_to_query(a10)
    assert sql10 == "MATCH (`search_vector`) AGAINST (%s IN BOOLEAN MODE)"
    assert params10 == ["+team* +meeting*"]


def test_condition_to_query_fulltext_injection():
    """Hostile search input is reduced to word terms and bound as a parameter."""
    payloads = [
        "'; DROP TABLE sogo_calendar_events; --",
        "joe' UNION SELECT password FROM users --",
        '" OR 1=1 --',
        "joe:* & !x | (y)",
        "+secret* -hidden* @8",
    ]
    for payload in payloads:
        sql, params = condition_to_query(FullTextCondition("search_vector", payload))
        assert sql == "MATCH (`search_vector`) AGAINST (%s IN BOOLEAN MODE)"
        assert len(params) == 1
        assert re.fullmatch(r"\+\w+\*( \+\w+\*)*", params[0])

    # No word characters at all: always-false condition, nothing bound
    sql, params = condition_to_query(FullTextCondition("search_vector", "!!! ;; ()"))
    assert sql == "1 = 0"
    assert params == []


def test_condition_to_query_json_array_contains_any():
    """Each label is one JSON_CONTAINS on the key, joined with OR, the value bound as JSON."""
    sql, params = condition_to_query(JsonArrayContainsAnyCondition("contact_data", ["CONTACT_FRIEND", "Pe\"rso"], json_key="categories"))
    assert sql == ("(JSON_CONTAINS(`contact_data`, %s, '$.categories') OR "
                   "JSON_CONTAINS(`contact_data`, %s, '$.categories'))")
    assert params == ['"CONTACT_FRIEND"', '"Pe\\"rso"']

    # On a JSON array column, no path
    sql, params = condition_to_query(JsonArrayContainsAnyCondition("categories", ["A"]))
    assert sql == "(JSON_CONTAINS(`categories`, %s))"
    assert params == ['"A"']

    # Nothing to match: always false, nothing bound
    assert condition_to_query(JsonArrayContainsAnyCondition("contact_data", [], json_key="categories")) == ("1 = 0", [])

    # The key is written in the JSON path: only a plain name is accepted
    with pytest.raises(BugException):
        condition_to_query(JsonArrayContainsAnyCondition("contact_data", ["A"], json_key="x') OR 1=1 --"))


def test_condition_to_query_json_array_contains_any_ignore_case():
    """Without case: LOWER() of the JSON_TABLE rows against LOWER() of each value, bound as plain text."""
    sql, params = condition_to_query(JsonArrayContainsAnyCondition(
        "contact_data", ["CONTACT_FRIEND", "Été"], json_key="categories", ignore_case=True))
    assert sql == ("EXISTS (SELECT 1 FROM JSON_TABLE(`contact_data`, '$.categories[*]' COLUMNS (val TEXT PATH '$')) "
                   "AS elem WHERE LOWER(elem.val) IN (LOWER(%s), LOWER(%s)))")
    assert params == ["CONTACT_FRIEND", "Été"]

    # On a JSON array column, the elements of the root
    sql, params = condition_to_query(JsonArrayContainsAnyCondition("categories", ["A"], ignore_case=True))
    assert "JSON_TABLE(`categories`, '$[*]'" in sql
    assert params == ["A"]

    assert condition_to_query(JsonArrayContainsAnyCondition(
        "contact_data", [], json_key="categories", ignore_case=True)) == ("1 = 0", [])
    with pytest.raises(BugException):
        condition_to_query(JsonArrayContainsAnyCondition("contact_data", ["A"], json_key="x' --", ignore_case=True))


class FakeMySQLCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []
        self.rowcount = 0
        self._last_execute = None

    def execute(self, sql, params=None):
        self._last_execute = (sql, params)
        s = sql.strip()
        # get_table_info query
        if s.upper().startswith("SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS"):
            table = None
            if params and len(params) >= 2:
                table = params[1]
            if table == "test":
                self._rows = [
                    ("col_name1", "json"),
                    ("col_name2", "int"),
                    ("col_name3", "varchar"),
                    ("col_name4", "json"),
                    ("col_name5", "smallint"),
                ]
                self.rowcount = len(self._rows)
            elif table == "test2":
                raise Error("fake error")
            else:
                self._rows = []
                self.rowcount = 0
        # _column_exists query: only the column "existing" exists
        elif s.upper().startswith("SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS"):
            if params[1] == "error":
                raise Error("fake error")
            self._rows = [(1,)] if params[2] == "existing" else []
            self.rowcount = len(self._rows)
        # create_index
        elif s.upper().startswith("CREATE") and "INDEX" in s.upper():
            self._rows = []
            self.rowcount = 0
        # create_table
        elif s.upper().startswith("CREATE TABLE"):
            if "`duplicate`" in s or '"duplicate"' in s or "CREATE TABLE `duplicate`" in s:
                raise ProgrammingError("Table already exists")
            if "`error`" in s or '"error"' in s:
                raise Error("generic error")
            self._rows = []
            self.rowcount = 0
        # alter table
        elif s.upper().startswith("ALTER TABLE"):
            if "`error`" in s:
                raise Error("generic error")
            self.conn.altered.append((sql, params))
            self._rows = []
            self.rowcount = 0
        # insert
        elif s.upper().startswith("INSERT INTO"):
            lower = s.lower()
            values_idx = lower.find("values")
            if values_idx != -1:
                values_part = s[values_idx + len("values"):]
                first_open = values_part.find("(")
                first_close = values_part.find(")")
                if first_open != -1 and first_close != -1 and first_close > first_open:
                    first_group = values_part[first_open + 1:first_close]
                    ph_count = first_group.count("%s")
                else:
                    ph_count = 0
            else:
                ph_count = 0
            if params:
                if ph_count > 0:
                    self.rowcount = int(len(params) / ph_count)
                else:
                    self.rowcount = 1
            else:
                self.rowcount = 0
        # update
        elif s.upper().startswith("UPDATE"):
            if "`test_update`" in s or "FROM `test_update`" in s:
                self.rowcount = 1
            else:
                self.rowcount = 0
        # select
        elif s.upper().startswith("SELECT"):
            if "INNER JOIN" in s and "`test_join_null`" in s:
                self._rows = [(None, None, '{"a": 1}', 1)]
                self.rowcount = 1
            elif "INNER JOIN" in s and "`test_join`" in s:
                self._rows = [("evt-1", "popup", 15, "Meeting", "user@test")]
                self.rowcount = 1
            elif "`test_select`" in s or '"test_select"' in s or "FROM `test_select`" in s:
                self._rows = [(1, "Alice", '{"k":"v"}', 30), (2, "Bob", '{"x":[1,2]}', 25)]
                self.rowcount = len(self._rows)
            elif "COUNT(*)" in s.upper() or "COUNT(`" in s.upper():
                # Count queries
                if "`test_count`" in s or "FROM `test_count`" in s:
                    self._rows = [(5,)]
                    self.rowcount = 1
                else:
                    self._rows = [(0,)]
                    self.rowcount = 1
            else:
                # default: return empty
                self._rows = []
                self.rowcount = 0
        # delete
        elif s.upper().startswith("DELETE FROM"):
            if "`test_delete`" in s:
                self.rowcount = 1
            else:
                self.rowcount = 0
        else:
            # unknown SQL in test
            raise Exception(f"FakeMySQLCursor: unexpected execute SQL: {sql}")

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        if not self._rows:
            return None
        return self._rows.pop(0)

    def close(self):
        pass


class FakeMySQLConn:
    def __init__(self):
        self._closed = False
        self.altered = []

    def cursor(self):
        return FakeMySQLCursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass

    def is_connected(self):
        return True

    def close(self):
        self._closed = True


@pytest.fixture
def mock_db(mocker: MockerFixture):
    mocker.patch("mysql.connector.connect", mock.Mock(return_value=FakeMySQLConn()))
    return mocker


def test_client_connect(mock_db: MockerFixture):
    """
    Test MySQL client connection.
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    assert client.db_conn is None
    client.connect()
    assert client.db_conn is not None

    # make connect fail
    mock_db.patch("mysql.connector.connect", side_effect=Error("conn fail"))
    with pytest.raises(RequestException, match="MySQL database connection error"):
        client.connect()


def test_client_connect_if_needed(mock_db: MockerFixture):
    """
    connect_if_needed keeps an open connection and replaces a closed one
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    assert not client.is_connected()
    client.connect_if_needed()
    first = client.db_conn
    client.connect_if_needed()
    assert client.db_conn is first
    first.is_connected = lambda: False
    mock_db.patch("mysql.connector.connect", mock.Mock(return_value=FakeMySQLConn()))
    client.connect_if_needed()
    assert client.db_conn is not first


def test_client_get_table_info(mock_db: MockerFixture):
    """
    Test getting table information.
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()

    wrong_table_name = "%;;--"
    with pytest.raises(BugException, match=f"Trying to get a table info from an invalid table name: {wrong_table_name}"):
        client.get_table_info(wrong_table_name)

    good_table_name = "test"
    ret = client.get_table_info(good_table_name)
    assert ret == {
        "col_name1": "dict",
        "col_name2": "int",
        "col_name3": "str",
        "col_name4": "dict",
        "col_name5": "int8",
    }

    error_table_name = "test2"
    ret = client.get_table_info(error_table_name)
    assert not ret 


def test_client_create_table(mock_db: MockerFixture):
    """
    Test creating a table.
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()

    col = Column(name="test", data_type="str")
    table = Table(name="test", columns=[col])
    client.create_table(table)

    table_duplicate = Table(name="duplicate", columns=[col])
    client.create_table(table_duplicate)

    table_error = Table(name="error", columns=[col])
    with pytest.raises(RequestException, match="Error when creating table"):
        client.create_table(table_error)


def test_client_create_table_connects_by_itself(mock_db: MockerFixture):
    """
    create_table and create_indexes must not silently do nothing without a connection
    """
    col = Column(name="test", data_type="str")
    table = Table(name="test", columns=[col], indexes=[Index(name="idx", columns=("test",))])

    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.create_table(table)
    assert client.db_conn is not None

    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.create_indexes(table)
    assert client.db_conn is not None


def test_client_add_column(mock_db: MockerFixture):
    """
    Test adding a column. It connects by itself and raises on error.
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")

    col = Column(name="new", data_type="str")
    table = Table(name="test", columns=[col])
    client.add_column(table, col, default="a")
    # The default is kept, so the previous version of SOGo can still insert rows
    assert client.db_conn.altered == [("ALTER TABLE `test` ADD COLUMN `new` VARCHAR(255) NOT NULL DEFAULT (%s)", ("a",))]

    client.db_conn.altered.clear()
    client.add_column(table, Column(name="new", data_type="str", is_nullable=True))
    assert client.db_conn.altered == [("ALTER TABLE `test` ADD COLUMN `new` VARCHAR(255)", None)]

    client.db_conn.altered.clear()
    with pytest.raises(BugException, match="is NOT NULL and needs a default"):
        client.add_column(table, col)
    assert client.db_conn.altered == []

    # Existing column: nothing is altered, even with a default
    client.db_conn.altered.clear()
    client.add_column(table, Column(name="existing", data_type="str"), default="a")
    assert client.db_conn.altered == []

    table_error = Table(name="error", columns=[col])
    with pytest.raises(RequestException, match="Error when looking for column new in table error"):
        client.add_column(table_error, col, default="a")


def test_client_modify_column(mock_db: MockerFixture):
    """
    Test modifying a column. It connects by itself and raises on error.
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")

    col = Column(name="col", data_type="str", extra_args={"max_len": 2048})
    table = Table(name="test", columns=[col])
    client.modify_column(table, col)
    assert client.db_conn.altered == [("ALTER TABLE `test` MODIFY COLUMN `col` VARCHAR(2048) NOT NULL", None)]

    table_error = Table(name="error", columns=[col])
    with pytest.raises(RequestException, match="Error when altering table error"):
        client.modify_column(table_error, col)


def test_client_create_several_table(mock_db: MockerFixture):
    """
    Test creating several tables.
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()

    col = Column(name="test", data_type="str")
    table = Table(name="test", columns=[col])
    client.create_several_table([table])  # should not raise


def test_client_create_indexes(mock_db: MockerFixture):
    """
    Test the create_indexes method of MySQL client
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()

    col1 = Column(name="trigger_at", data_type="datetime")
    col2 = Column(name="event_key", data_type="str")
    idx1 = Index(name="idx_trigger", columns=("trigger_at",))
    idx2 = Index(name="idx_composite", columns=("trigger_at", "event_key"))
    idx3 = Index(name="idx_unique", columns=("event_key",), unique=True)
    idx4 = Index(name="idx_fts", columns=("event_key",), fulltext=True)
    table = Table(name="test", columns=[col1, col2], indexes=[idx1, idx2, idx3, idx4])
    client.create_indexes(table)

    # No indexes: should do nothing
    table_no_idx = Table(name="test", columns=[col1, col2])
    client.create_indexes(table_no_idx)


def test_insert_update_select(mock_db: MockerFixture):
    """
    Test inserting, updating, and selecting data.
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()

    # Insert multiple rows
    rows_to_insert = [
        ["Alice", {"k": "v"}, 30],
        ["Bob", {"x": [1, 2, 3]}, 25],
    ]
    cols = ("name", "data", "age")
    inserted = client.insert_in_table("test_insert", cols, rows_to_insert)
    assert inserted == 2

    # Test insert with mismatched column and value length
    wrong_values = [["Alice", {"k": "v"}]]  # Missing age
    with pytest.raises(BugException, match="Try to insert more or less data than the columns"):
        client.insert_in_table("test_insert", cols, wrong_values)

    # Update
    update_cols = ("age",)
    update_values = [26]
    cond = EqualCondition("name", "Bob")
    updated = client.update_in_table("test_update", update_cols, update_values, cond)
    assert updated == 1

    # Test update with dict value
    update_cols_dict = ("data",)
    update_values_dict = [{"new_key": "new_value"}]
    updated_dict = client.update_in_table("test_update", update_cols_dict, update_values_dict, cond)
    assert updated_dict == 1

    # Test update with mismatched column and value length
    wrong_update_values = [26, 27]  # Too many values
    with pytest.raises(BugException, match="Try to update more or less data than the specified columns"):
        client.update_in_table("test_update", update_cols, wrong_update_values, cond)

    # Select
    cond_all = EqualCondition("id", 1)
    col_id = Column("id", data_type="serial")
    col_name = Column("name", data_type="str")
    col_data = Column("data", data_type="dict")
    col_age = Column("age", data_type="int")
    test_table = Table("test_select", columns=[col_id, col_name, col_data, col_age])
    results = list(client.select_from_table(test_table, test_table.columns, cond_all))
    assert len(results) == 2
    assert results[0][1] == "Alice"
    assert results[1][1] == "Bob"

    # Test select with empty column tuple (should select all columns)
    results_all = list(client.select_from_table(test_table, [], cond_all))
    assert len(results_all) == 2

    # Test select with limit
    results_limit = list(client.select_from_table(test_table, [col_id, col_name], cond_all, limit=1))
    assert len(results_limit) == 2  # Mock returns 2 rows regardless

    # Test select with offset
    results_offset = list(client.select_from_table(test_table, [col_id, col_name], cond_all, offset=1))
    assert len(results_offset) == 2

    # Test select ordered by full-text relevance (rank_by builds a MATCH ... AGAINST ORDER BY)
    results_rank = list(client.select_from_table(
        test_table, [col_id, col_name], cond_all,
        sort_by="date_start", rank_by=FullTextCondition("search_vector", "budget"),
    ))
    assert len(results_rank) == 2


def test_client_select_from_several_table(mock_db: MockerFixture):
    """
    Test the select_from_several_table method of MySQL client
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()

    joins = [
        JoinClause(table="test_events", left_col="test_join.event_key", right_col="test_events.key"),
        JoinClause(table="test_calendars", left_col="test_events.calendar_key", right_col="test_calendars.key"),
    ]
    condition = AndCondition(
        EqualCondition("test_join.is_deleted", False),
        EqualCondition("test_calendars.user_uid", "user@test"),
    )
    col_event_key = Column("event_key", data_type="int")
    col_method = Column("method", data_type="str")
    col_minutes_before = Column("minutes_before", data_type="str")
    test_join = Table("test_join", columns=[col_event_key, col_method, col_minutes_before])
    col_title = Column("title", data_type="str")
    test_events = Table("test_events", columns=[col_title])
    col_uid = Column("user_uid", data_type="str")
    test_calendars = Table("test_calendars", columns=[col_uid])

    columns_dict = OrderedDict({
        test_join.name: test_join.columns,
        test_events.name: test_events.columns,
        test_calendars.name: test_calendars.columns
    })

    results = list(client.select_from_several_table(
        table=test_join,
        joins=joins,
        columns_dict=columns_dict,
        condition=condition,
        sort_by="test_join.event_key",
    ))
    assert len(results) == 1
    assert results[0][0] == "evt-1"
    assert results[0][3] == "Meeting"
    assert results[0][4] == "user@test"


def test_client_select_from_several_table_null_values(mock_db: MockerFixture):
    """
    A NULL stays None in a join: no json.loads(None), a NULL bool is not False
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()

    main = Table("test_join_null", columns=[Column("info", data_type="json", is_nullable=True),
                                            Column("flag", data_type="bool", is_nullable=True)])
    other = Table("test_other", columns=[Column("data", data_type="dict"), Column("done", data_type="bool")])
    results = list(client.select_from_several_table(
        table=main,
        joins=[JoinClause(table="test_other", left_col="test_join_null.key", right_col="test_other.key")],
        columns_dict=OrderedDict({main.name: main.columns, other.name: other.columns}),
        condition=TrueCondition(),
    ))
    assert results == [(None, None, {"a": 1}, True)]


def test_row_conversion_follows_the_selected_columns():
    """
    The values are converted by their position in the SELECT, whatever the order of the table
    (a column added by an update is at the end of the table, not at its place in tables.py)
    """
    info = Column("info", data_type="dict")
    flag = Column("flag", data_type="bool")
    name = Column("name", data_type="str")
    converters = _row_converters([flag, name, info])
    assert _convert_row((1, "a", '{"k": 1}'), converters) == (True, "a", {"k": 1})
    assert _convert_row((None, None, None), converters) == (None, None, None)
    # SELECT *: nothing is converted, the order of the values is unknown
    assert _convert_row((1, "a"), _row_converters([])) == (1, "a")


def test_client_count_row_in_table(mock_db: MockerFixture):
    """
    Test the count_row_in_table method of MySQL client
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()

    # Test count with default column (*)
    condition = EqualCondition("status", "active")
    count = client.count_row_in_table("test_count", condition)
    assert count == 5

    # Test count with specific column
    count_col = client.count_row_in_table("test_count", condition, column_name="id")
    assert count_col == 5


def test_client_delete_row_in_table(mock_db: MockerFixture):
    """
    Test the delete_row_in_table method of MySQL client
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()

    # Test delete with valid condition
    condition = EqualCondition("id", 1)
    ret = client.delete_row_in_table("test_delete", condition)
    assert ret == 1

    # Test delete with TrueCondition should raise exception
    from app.utils import errors as err
    with pytest.raises(BugException, match="Condition for delete query is always True"):
        client.delete_row_in_table("test_delete", TrueCondition())

    # Test delete with expected_row check (matching)
    condition_exp = EqualCondition("id", 2)
    ret_exp = client.delete_row_in_table("test_count", condition_exp, expected_row=5)
    # In the mock, count returns 5, so this should succeed
    # The actual delete happens on test_count which returns 0, but expected_row check passes

    # Test delete with expected_row check (not matching)
    with pytest.raises(RequestException, match="Expected number of row deleted is different"):
        client.delete_row_in_table("test_delete", condition_exp, expected_row=10)


def test_client_close(mock_db: MockerFixture):
    """
    Test the close method of MySQL client
    """
    client = ClientMySQL(db_user="", db_pwd="", db_host="", db_port=3307, db_ssl=False, db_enc="")
    client.connect()
    assert client.db_conn is not None
    client.close()
    # Connection should be closed


@pytest.mark.parametrize("db_ssl, check_cert, ca_path, expected", [
    (False, cs.CERT_TRUSTED, "/ca.pem", {}),
    (True, cs.CERT_TRUSTED, "", {"ssl_verify_cert": True, "ssl_verify_identity": True}),
    (True, cs.CERT_TRUSTED, "/ca.pem", {"ssl_verify_cert": True, "ssl_verify_identity": True, "ssl_ca": "/ca.pem"}),
    (True, cs.CERT_NONE, "/ca.pem", {"ssl_verify_cert": False, "ssl_verify_identity": False}),
    (True, cs.CERT_LEGACY, "", {"ssl_verify_cert": False, "ssl_verify_identity": False}),
])
def test_get_ssl_config(db_ssl, check_cert, ca_path, expected):
    """TLS options given to mysql.connector for each setting combination"""
    assert get_ssl_config(db_ssl, check_cert, ca_path) == expected


def test_client_ssl_options_in_conn_config():
    client = ClientMySQL(db_user="u", db_pwd="p", db_host="h", db_port=3306, db_ssl=True, db_enc="utf8",
                         db_check_cert=cs.CERT_TRUSTED, db_ca_path="/ca.pem")
    assert client.conn_config["ssl_verify_cert"] is True
    assert client.conn_config["ssl_ca"] == "/ca.pem"


def test_client_connect_refuses_plain_when_tls_required(mocker: MockerFixture):
    """Without verification, mysql.connector falls back to plain text if the server has no TLS: refused"""
    plain_conn = mock.MagicMock(is_secure=False)
    mocker.patch("mysql.connector.connect", return_value=plain_conn)
    client = ClientMySQL(db_user="u", db_pwd="p", db_host="h", db_port=3306, db_ssl=True, db_enc="utf8",
                         db_check_cert=cs.CERT_NONE)
    with pytest.raises(RequestException, match="TLS is required"):
        client.connect()
    plain_conn.close.assert_called_once()
    assert client.db_conn is None


def test_client_connect_accepts_plain_when_tls_not_required(mocker: MockerFixture):
    plain_conn = mock.MagicMock(is_secure=False)
    mocker.patch("mysql.connector.connect", return_value=plain_conn)
    client = ClientMySQL(db_user="u", db_pwd="p", db_host="h", db_port=3306, db_ssl=False, db_enc="utf8")
    client.connect()
    assert client.db_conn is plain_conn

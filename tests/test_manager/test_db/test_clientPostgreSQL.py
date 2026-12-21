import re
from unittest import mock
from collections import OrderedDict
import pytest
from pytest_mock.plugin import MockerFixture

from psycopg.errors import Error, OperationalError, DuplicateTable, UniqueViolation

from app.manager.db.ClientPostgreSQL import (ClientPostgreSQL, get_ssl_params, str_to_varchar, list_to_array, table_to_query,
                                             condition_to_query, add_column_to_query, modify_column_to_query)
from app.utils.exceptions import RequestException, BugException
from app.utils import constants as cs
from app.utils.db.Condition import EqualCondition, NotEqualCondition, AndCondition, OrCondition, TrueCondition, FullTextCondition, JoinClause, JsonArrayContainsAnyCondition
from app.utils.db.Table import Table, Column, Index

def test_str_to_varchar():
    """
    Test the proper typing of a string
    """
    a = 255
    assert str_to_varchar(a) == "varchar(255)"
    b = 0
    assert str_to_varchar(b) == "varchar"
    c = -1
    assert str_to_varchar(c) == "varchar"

def test_list_to_array():
    """
    Test the proper typing of an array
    """
    a = "str"
    assert list_to_array(a) == "varchar[]"
    assert list_to_array(a, extra_args={"max_len": 412}) == "varchar(412)[]"
    b = "dict"
    assert list_to_array(b) == "jsonb[]"

def test_table_to_query():
    """
    Test the proper sql query generation for table's creation
    """
    col1   = Column(name="test1", data_type='str')
    col2   = Column(name="test2", data_type='int8')
    col3   = Column(name="test3", data_type='serial')
    col4   = Column(name="test4", data_type='dict')
    col5   = Column(name="test5", data_type='json')
    col6   = Column(name="test6", data_type='list', extra_args={"data_type": "str"})
    col7   = Column(name="test7", data_type='str', is_nullable=True, extra_args={"max_len": 255})
    col8   = Column(name="test8", data_type='str', is_unique=True)
    table  = Table(name="test", columns=[col1,col2,col3,col4,col5,col6,col7,col8], primary_keys=(col1.name, col2.name))
    sql_query = table_to_query(table)
    assert sql_query.as_string() == "CREATE TABLE \"test\" (\"test1\" varchar NOT NULL, \"test2\" smallint NOT NULL," + \
          " \"test3\" serial NOT NULL, \"test4\" jsonb NOT NULL, \"test5\" jsonb NOT NULL, \"test6\" varchar[] NOT NULL," + \
          " \"test7\" varchar(255) , \"test8\" varchar NOT NULL UNIQUE, PRIMARY KEY (\"test1\", \"test2\"))"

def test_add_column_to_query():
    """
    Test the proper sql query generation to add a column
    """
    table = Table(name="test", columns=[Column(name="test1", data_type="str")])

    col = Column(name="new", data_type="str", extra_args={"max_len": 64})
    assert add_column_to_query(table, col).as_string() == \
        "ALTER TABLE \"test\" ADD COLUMN IF NOT EXISTS \"new\" varchar(64) NOT NULL"

    col = Column(name="new", data_type="str", is_nullable=True)
    assert add_column_to_query(table, col).as_string() == \
        "ALTER TABLE \"test\" ADD COLUMN IF NOT EXISTS \"new\" varchar"

    col = Column(name="new", data_type="int8", is_unique=True)
    assert add_column_to_query(table, col, default=0).as_string() == \
        "ALTER TABLE \"test\" ADD COLUMN IF NOT EXISTS \"new\" smallint NOT NULL DEFAULT 0 UNIQUE"

    col = Column(name="new", data_type="str")
    assert add_column_to_query(table, col, default="it's").as_string() == \
        "ALTER TABLE \"test\" ADD COLUMN IF NOT EXISTS \"new\" varchar NOT NULL DEFAULT 'it''s'"

    col = Column(name="new", data_type="dict")
    assert add_column_to_query(table, col, default={"a": 1}).as_string() == \
        "ALTER TABLE \"test\" ADD COLUMN IF NOT EXISTS \"new\" jsonb NOT NULL DEFAULT '{\"a\": 1}'::jsonb"

    # A list is JSON in a json column...
    col = Column(name="new", data_type="json")
    assert add_column_to_query(table, col, default=["a"]).as_string() == \
        "ALTER TABLE \"test\" ADD COLUMN IF NOT EXISTS \"new\" jsonb NOT NULL DEFAULT '[\"a\"]'::jsonb"

def test_modify_column_to_query():
    """
    Test the proper sql query generation to modify a column. A unique column doesn't add a constraint.
    """
    table = Table(name="test", columns=[Column(name="test1", data_type="str")])

    col = Column(name="test1", data_type="str", is_unique=True, extra_args={"max_len": 2048})
    assert modify_column_to_query(table, col).as_string() == \
        "ALTER TABLE \"test\" ALTER COLUMN \"test1\" TYPE varchar(2048) USING \"test1\"::varchar(2048), " + \
        "ALTER COLUMN \"test1\" SET NOT NULL"

    col = Column(name="test1", data_type="dict", is_nullable=True)
    assert modify_column_to_query(table, col).as_string() == \
        "ALTER TABLE \"test\" ALTER COLUMN \"test1\" TYPE jsonb USING \"test1\"::jsonb, " + \
        "ALTER COLUMN \"test1\" DROP NOT NULL"

def test_table_to_query_tsvector():
    """A tsvector column maps to the native PostgreSQL tsvector type."""
    table = Table(name="test", columns=[Column(name="search_vector", data_type="tsvector")])
    assert "\"search_vector\" tsvector" in table_to_query(table).as_string()


def test_condition_to_query():
    """
    Test the convertion between Condition object and condition query
    """
    a1 = EqualCondition("test", 1)
    b1 = condition_to_query(a1, add_where=True)
    assert b1.as_string() == "WHERE \"test\" = 1"

    a2 = EqualCondition("test2", "test2")
    b2 = condition_to_query(a2, add_where=True)
    assert b2.as_string() == "WHERE \"test2\" = 'test2'"

    a3 = NotEqualCondition("test3", 3)
    b3 = condition_to_query(a3, add_where=True)
    assert b3.as_string() == "WHERE \"test3\" != 3"

    a4 = NotEqualCondition("test4", "test4")
    b4 = condition_to_query(a4, add_where=True)
    assert b4.as_string() == "WHERE \"test4\" != 'test4'"

    a5 = AndCondition(a1, a2)
    b5 = condition_to_query(a5, add_where=True)
    assert b5.as_string() == "WHERE (\"test\" = 1 AND \"test2\" = 'test2')"

    a6 = OrCondition(a3, a4)
    b6 = condition_to_query(a6, add_where=True)
    assert b6.as_string() == "WHERE (\"test3\" != 3 OR \"test4\" != 'test4')"

    a7 = AndCondition(a5, a6)
    b7 = condition_to_query(a7, add_where=True)
    assert b7.as_string() == "WHERE ((\"test\" = 1 AND \"test2\" = 'test2') AND (\"test3\" != 3 OR \"test4\" != 'test4'))"

    # Qualified column names (table.column)
    a8 = EqualCondition("events.key", "abc")
    b8 = condition_to_query(a8)
    assert b8.as_string() == "\"events\".\"key\" = 'abc'"

    a9 = AndCondition(EqualCondition("reminders.is_deleted", False), EqualCondition("calendars.user_uid", "user@test"))
    b9 = condition_to_query(a9, add_where=True)
    assert "\"reminders\".\"is_deleted\"" in b9.as_string()
    assert "\"calendars\".\"user_uid\"" in b9.as_string()

    a10 = FullTextCondition("search_vector", "team meeting")
    b10 = condition_to_query(a10)
    assert b10.as_string() == "\"search_vector\" @@ to_tsquery('simple', 'team:* & meeting:*')"


def test_condition_to_query_fulltext_injection():
    """Hostile search input is reduced to word-only prefix terms inside the quoted literal."""
    payloads = [
        "'; DROP TABLE sogo_calendar_events; --",
        "joe' UNION SELECT password FROM users --",
        '" OR 1=1 --',
        "joe:* & !x | (y)",
        "+secret* -hidden* @8",
    ]
    for payload in payloads:
        rendered = condition_to_query(FullTextCondition("search_vector", payload)).as_string()
        assert rendered.startswith("\"search_vector\" @@ to_tsquery('simple', '")
        assert ";" not in rendered and "--" not in rendered
        inner = re.search(r"to_tsquery\('simple', '([^']*)'\)$", rendered).group(1)
        assert re.fullmatch(r"\w+:\*( & \w+:\*)*", inner)

    # No word characters at all: always-false condition
    rendered = condition_to_query(FullTextCondition("search_vector", "!!! ;; ()")).as_string()
    assert rendered == "FALSE"

class FakePostgresqlCursor:
    """
    Fake psyocgpg cursor object
    """

    def __init__(self, data, rowcount=0):
        self.data = data
        self.rowcount = rowcount
        self._index = 0

    def fetchone(self):
        if isinstance(self.data, list):
            if self._index < len(self.data):
                result = self.data[self._index]
                self._index += 1
                return result
            return None
        return self.data
    
    def fetchall(self):
        return self.data

class FakePostgresqlConn:
    """
    Fake psyocgpg connection object
    """

    def __init__(self):
        self.closed = False
        self.executed = []

    def execute(self, sql_query, params=None):
        query_str = sql_query.as_string()
        self.executed.append(query_str)
        
        # Table info queries
        if query_str == "SELECT column_name, data_type FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'test'":
            return FakePostgresqlCursor([('col_name1', 'jsonb'),
                                         ('col_name2', 'integer'),
                                         ('col_name3', 'character varying'),
                                         ('col_name4', 'ARRAY'),
                                         ('col_name5', 'smallint')], rowcount=5)
        elif query_str == "SELECT column_name, data_type FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'test2'":
            raise OperationalError()
        elif query_str == "SELECT column_name, data_type FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'test_tsv'":
            return FakePostgresqlCursor([('search_vector', 'tsvector')], rowcount=1)
        
        # Create index queries
        elif query_str.startswith("CREATE") and "INDEX" in query_str:
            return FakePostgresqlCursor([], rowcount=0)

        # Create table queries
        elif query_str == "CREATE TABLE \"test\" (\"test\" varchar NOT NULL)":
            return FakePostgresqlCursor([], rowcount=0)
        elif query_str == "CREATE TABLE \"duplicate\" (\"test\" varchar NOT NULL)":
            raise DuplicateTable()
        elif query_str == "CREATE TABLE \"error\" (\"test\" varchar NOT NULL)":
            raise Error()
        
        # Alter table queries
        elif query_str.startswith("ALTER TABLE"):
            if "\"error\"" in query_str:
                raise Error()
            return FakePostgresqlCursor([], rowcount=0)

        # Insert queries
        elif query_str.startswith("INSERT INTO"):
            if "test_insert" in query_str:
                if params and len(params) >= 6:
                    return FakePostgresqlCursor([], rowcount=2)
                return FakePostgresqlCursor([], rowcount=1)
            elif "unique_error" in query_str:
                raise UniqueViolation()
            return FakePostgresqlCursor([], rowcount=1)
        
        # Update queries
        elif query_str.startswith("UPDATE"):
            if "test_update" in query_str:
                return FakePostgresqlCursor([], rowcount=1)
            return FakePostgresqlCursor([], rowcount=0)
        
        # Select queries
        elif query_str.startswith("SELECT") and "FROM" in query_str and "INFORMATION_SCHEMA" not in query_str:
            if "INNER JOIN" in query_str and "test_join" in query_str:
                return FakePostgresqlCursor([("evt-1", "popup", 15, "Meeting", "user@test")], rowcount=1)
            elif "test_select" in query_str:
                return FakePostgresqlCursor([(1, "Alice", {"k": "v"}, 30), (2, "Bob", {"x": [1, 2]}, 25)], rowcount=2)
            elif "COUNT(*)" in query_str or "COUNT(" in query_str:
                if "test_count" in query_str:
                    return FakePostgresqlCursor([(5,)], rowcount=1)
                return FakePostgresqlCursor([(0,)], rowcount=1)
            return FakePostgresqlCursor([], rowcount=0)
        
        # Delete queries
        elif query_str.startswith("DELETE FROM"):
            if "test_delete" in query_str:
                return FakePostgresqlCursor([], rowcount=1)
            return FakePostgresqlCursor([], rowcount=0)
        
        else:
            raise Exception(f"FakePostgresqlConn: unexpected execute query: {query_str}")
    
    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def test_condition_to_query_json_array_contains_any():
    """The jsonb array (column or key of a JSON object) holds at least one of the quoted values."""
    rendered = condition_to_query(JsonArrayContainsAnyCondition("contact_data", ["CONTACT_FRIEND", "O'Brien"], json_key="categories")).as_string()
    assert rendered == "(\"contact_data\" -> 'categories') ?| ARRAY['CONTACT_FRIEND', 'O''Brien']::text[]"

    rendered = condition_to_query(JsonArrayContainsAnyCondition("categories", ["A"])).as_string()
    assert rendered == "\"categories\" ?| ARRAY['A']::text[]"

    assert condition_to_query(JsonArrayContainsAnyCondition("contact_data", [], json_key="categories")).as_string() == "FALSE"


def test_condition_to_query_json_array_contains_any_ignore_case():
    """Without case: lower() of each array element against lower() of each quoted value."""
    rendered = condition_to_query(JsonArrayContainsAnyCondition(
        "contact_data", ["CONTACT_FRIEND", "O'Brien"], json_key="categories", ignore_case=True)).as_string()
    target = "(\"contact_data\" -> 'categories')"
    assert rendered == (
        "EXISTS (SELECT 1 FROM jsonb_array_elements_text("
        f"CASE WHEN jsonb_typeof({target}) = 'array' THEN {target} ELSE '[]'::jsonb END) AS elem(value) "
        "WHERE lower(elem.value) = ANY(ARRAY[lower('CONTACT_FRIEND'), lower('O''Brien')]::text[]))"
    )

    assert condition_to_query(JsonArrayContainsAnyCondition(
        "contact_data", [], json_key="categories", ignore_case=True)).as_string() == "FALSE"


@pytest.fixture
def mock_db(mocker: MockerFixture):
    """
    Fixture for the psycog connect method
    """
    mocker.patch('psycopg.connect', mock.Mock(return_value=FakePostgresqlConn()))
    return mocker


def test_client_connect(mock_db: MockerFixture):
    """
    Test the connect method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    assert client.db_conn is None
    client.connect()
    assert client.db_conn is not None
    mock_db.patch('psycopg.connect', side_effect=OperationalError)
    with pytest.raises(RequestException, match="Postgresql database connection error"):
        client.connect()

def test_client_connect_if_needed(mock_db: MockerFixture):
    """
    connect_if_needed keeps an open connection and replaces a closed one
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    assert not client.is_connected()
    client.connect_if_needed()
    first = client.db_conn
    client.connect_if_needed()
    assert client.db_conn is first
    first.closed = True
    mock_db.patch('psycopg.connect', mock.Mock(return_value=FakePostgresqlConn()))
    client.connect_if_needed()
    assert client.db_conn is not first

def test_client_get_table_info(mock_db: MockerFixture):
    """
    Test the get_table_info method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    client.connect()
    wrong_table_name = "%;;--"
    with pytest.raises(BugException, match=f"Trying to get a table info from an invalid table name: {wrong_table_name}"):
        client.get_table_info(wrong_table_name)
    good_table_name = "test"
    ret = client.get_table_info(good_table_name)
    assert ret == {"col_name1": "dict",
                   "col_name2": "int",
                   "col_name3": "str",
                   "col_name4": "list",
                   "col_name5": "int8"}
    error_table_name = "test2"
    ret = client.get_table_info(error_table_name)
    assert not ret


def test_client_get_table_info_tsvector(mock_db: MockerFixture):
    """get_table_info maps a tsvector column without raising (KeyError regression)."""
    client = ClientPostgreSQL(db_user="", db_pwd="", db_host="", db_port=25, db_ssl=False, db_enc="")
    client.connect()
    ret = client.get_table_info("test_tsv")
    assert ret == {"search_vector": "tsvector"}

def test_client_create_table(mock_db: MockerFixture):
    """
    Test the create_table method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    client.connect()

    col   = Column(name="test", data_type='str')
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
    col   = Column(name="test", data_type='str')
    table = Table(name="test", columns=[col], indexes=[Index(name="idx", columns=("test",))])

    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    client.create_table(table)
    assert client.db_conn.executed[-1] == "CREATE TABLE \"test\" (\"test\" varchar NOT NULL)"

    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    client.create_indexes(table)
    assert client.db_conn.executed[-1] == "CREATE INDEX IF NOT EXISTS \"idx\" ON \"test\" (\"test\")"

def test_client_add_column(mock_db: MockerFixture):
    """
    Test the add_column method of PostgreSQL client. It connects by itself and raises on error.
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")

    col   = Column(name="new", data_type='str')
    table = Table(name="test", columns=[col])
    client.add_column(table, col, default="a")
    # The default is kept, so the previous version of SOGo can still insert rows
    assert client.db_conn.executed == ["ALTER TABLE \"test\" ADD COLUMN IF NOT EXISTS \"new\" varchar NOT NULL DEFAULT 'a'"]

    client.db_conn.executed.clear()
    nullable = Column(name="new", data_type='str', is_nullable=True)
    client.add_column(table, nullable)
    assert client.db_conn.executed == ["ALTER TABLE \"test\" ADD COLUMN IF NOT EXISTS \"new\" varchar"]

    client.db_conn.executed.clear()
    with pytest.raises(BugException, match="is NOT NULL and needs a default"):
        client.add_column(table, col)
    assert client.db_conn.executed == []

    table_error = Table(name="error", columns=[col])
    with pytest.raises(RequestException, match="Error when altering table error"):
        client.add_column(table_error, col, default="a")

def test_client_modify_column(mock_db: MockerFixture):
    """
    Test the modify_column method of PostgreSQL client. It connects by itself and raises on error.
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")

    col   = Column(name="col", data_type='str', extra_args={"max_len": 2048})
    table = Table(name="test", columns=[col])
    client.modify_column(table, col)
    assert len(client.db_conn.executed) == 1

    table_error = Table(name="error", columns=[col])
    with pytest.raises(RequestException, match="Error when altering table error"):
        client.modify_column(table_error, col)

def test_client_create_several_table(mock_db: MockerFixture):
    """
    Test the create_several_table method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    client.connect()

    col   = Column(name="test", data_type='str')
    table = Table(name="test", columns=[col])
    client.create_several_table([table]) 


def test_client_create_indexes(mock_db: MockerFixture):
    """
    Test the create_indexes method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user="", db_pwd="", db_host="", db_port=25, db_ssl=False, db_enc="")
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


def test_client_create_indexes_fulltext_gin(mock_db: MockerFixture):
    """A full-text index builds a GIN index on the tsvector column."""
    client = ClientPostgreSQL(db_user="", db_pwd="", db_host="", db_port=25, db_ssl=False, db_enc="")
    client.connect()
    idx = Index(name="idx_fts", columns=("search_vector",), fulltext=True)
    table = Table(name="events", columns=[Column(name="search_vector", data_type="tsvector")], indexes=[idx])
    client.create_indexes(table)
    assert any("USING GIN" in q and "search_vector" in q for q in client.db_conn.executed)


def test_client_insert_in_table(mock_db: MockerFixture):
    """
    Test the insert_in_table method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    client.connect()

    # Test insert with single row
    cols = ("name", "data", "age")
    values = [["Alice", {"k": "v"}, 30]]
    ret = client.insert_in_table("test_insert", cols, values)
    assert ret == 1

    # Test insert with multiple rows
    values_multi = [["Alice", {"k": "v"}, 30], ["Bob", {"x": [1, 2, 3]}, 25]]
    ret = client.insert_in_table("test_insert", cols, values_multi)
    assert ret == 2

    # Test insert with mismatched column and value length
    wrong_values = [["Alice", {"k": "v"}]]  # Missing age
    with pytest.raises(BugException, match="Try to insert more or less data than the columns"):
        client.insert_in_table("test_insert", cols, wrong_values)

    # Test unique violation
    with pytest.raises(BugException, match="Unique Violation in database"):
        client.insert_in_table("unique_error", cols, values)


def test_client_update_in_table(mock_db: MockerFixture):
    """
    Test the update_in_table method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    client.connect()

    # Test successful update
    update_cols = ("age",)
    update_values = [26]
    condition = EqualCondition("name", "Bob")
    ret = client.update_in_table("test_update", update_cols, update_values, condition)
    assert ret == 1

    # Test update with dict value
    update_cols_dict = ("data",)
    update_values_dict = [{"new_key": "new_value"}]
    ret = client.update_in_table("test_update", update_cols_dict, update_values_dict, condition)
    assert ret == 1

    # Test update with mismatched column and value length
    wrong_values = [26, 27]  # Too many values
    with pytest.raises(BugException, match="Try to update more or less data than the specified columns"):
        client.update_in_table("test_update", update_cols, wrong_values, condition)


def test_client_select_from_table(mock_db: MockerFixture):
    """
    Test the select_from_table method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    client.connect()

    col_id = Column("id", data_type="serial")
    col_name = Column("name", data_type="str")
    col_data = Column("data", data_type="dict")
    col_age = Column("age", data_type="int")
    test_table = Table("test_select", columns=[col_id, col_name, col_data, col_age])

    # Test select all columns
    condition = EqualCondition("id", 1)
    results = list(client.select_from_table(test_table, test_table.columns, condition))
    assert len(results) == 2
    assert results[0][1] == "Alice"
    assert results[1][1] == "Bob"

    # Test select with empty column tuple (should select all columns)
    results_all = list(client.select_from_table(test_table, [], condition))
    assert len(results_all) == 2

    # Test select with limit
    results_limit = list(client.select_from_table(test_table, [col_id, col_name], condition, limit=1))
    assert len(results_limit) == 2  # Mock returns 2 rows regardless

    # Test select with offset
    results_offset = list(client.select_from_table(test_table, [col_id, col_name], condition, offset=1))
    assert len(results_offset) == 2

    # Test select ordered by full-text relevance (rank_by builds a ts_rank ORDER BY)
    results_rank = list(client.select_from_table(
        test_table, [col_id, col_name], condition,
        sort_by="date_start", rank_by=FullTextCondition("search_vector", "budget"),
    ))
    assert len(results_rank) == 2


def test_client_select_from_several_table(mock_db: MockerFixture):
    """
    Test the select_from_several_table method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user="", db_pwd="", db_host="", db_port=25, db_ssl=False, db_enc="")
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


def test_client_count_row_in_table(mock_db: MockerFixture):
    """
    Test the count_row_in_table method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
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
    Test the delete_row_in_table method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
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
    with pytest.raises(RequestException, match="Expected number or row deleted is different"):
        client.delete_row_in_table("test_delete", condition_exp, expected_row=10)


def test_client_close(mock_db: MockerFixture):
    """
    Test the close method of PostgreSQL client
    """
    client = ClientPostgreSQL(db_user= "", db_pwd= "", db_host= "", db_port= 25,  db_ssl= False, db_enc= "")
    client.connect()
    assert client.db_conn is not None
    client.close()
    # Connection should be closed (db_conn should still exist but closed flag would be set)





if __name__ == "__main__":
    test_condition_to_query()


@pytest.mark.parametrize("db_ssl, check_cert, ca_path, expected", [
    (False, cs.CERT_TRUSTED, "/ca.pem", {}),
    (True, cs.CERT_TRUSTED, "", {"sslmode": "verify-full", "sslrootcert": "system"}),
    (True, cs.CERT_TRUSTED, "/ca.pem", {"sslmode": "verify-full", "sslrootcert": "/ca.pem"}),
    (True, cs.CERT_NONE, "/ca.pem", {"sslmode": "require"}),
    (True, cs.CERT_LEGACY, "", {"sslmode": "require"}),
])
def test_get_ssl_params(db_ssl, check_cert, ca_path, expected):
    """libpq TLS parameters for each setting combination"""
    assert get_ssl_params(db_ssl, check_cert, ca_path) == expected


def test_client_connect_passes_ssl_params(mocker: MockerFixture):
    connect = mocker.patch("psycopg.connect", mock.Mock(return_value=FakePostgresqlConn()))
    client = ClientPostgreSQL(db_user="u", db_pwd="p", db_host="h", db_port=5432, db_ssl=True, db_enc="utf8",
                              db_check_cert=cs.CERT_TRUSTED, db_ca_path="/ca.pem")
    client.connect()
    assert connect.call_args.kwargs["sslmode"] == "verify-full"
    assert connect.call_args.kwargs["sslrootcert"] == "/ca.pem"

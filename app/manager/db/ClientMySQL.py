from __future__ import annotations
from typing import Any, Generator, cast, Callable

from collections import OrderedDict
import re
import json

import mysql.connector
from mysql.connector import Error, ProgrammingError  # pylint: disable=no-name-in-module
from mysql.connector.constants import ClientFlag

from app.utils.db.Table import Table, Column, REX_VALID_NAMES
from app.utils.db.Condition import (Condition, EqualCondition, NotEqualCondition, AndCondition, OrCondition,
                                    TrueCondition, LessOrEqualCondition, GreaterOrEqualCondition,
                                    IsNullCondition, IsNotNullCondition, LikeCondition, NotLikeCondition, FullTextCondition,
                                    JsonArrayContainsAnyCondition, JoinClause, Order)
from app.utils.db.FullTextValue import FullTextValue
from app.utils import errors as err
from app.utils.exceptions import RequestException, BugException
from app.utils.logger.logger import logger, logger_sql
from app.utils import constants as cs
from .ClientSQL import ClientSQL


def get_ssl_config(db_ssl: bool, check_cert: str, ca_path: str) -> dict[str, str | bool]:
    """
    Return the mysql-connector TLS options for these settings.

    * db_ssl False: no option, the connector default applies (TLS if the server offers it, not verified).
    * db_ssl True: TLS is used. With trusted, the certificate and the hostname are verified against
      the system CAs plus ca_path. Without verification the connector falls back to plain text if the
      server has no TLS: ClientMySQL.connect refuses that case.

    :param db_ssl: TLS is required
    :type db_ssl: bool
    :param check_cert: one of cs.CERT_OPTIONS
    :type check_cert: str
    :param ca_path: CA bundle used with trusted, added to the system CAs
    :type ca_path: str
    :return: options to add to the mysql.connector.connect configuration
    :rtype: dict[str, str | bool]
    """
    if not db_ssl:
        return {}
    trusted = check_cert == cs.CERT_TRUSTED
    config: dict[str, str | bool] = {"ssl_verify_cert": trusted, "ssl_verify_identity": trusted}
    if trusted and ca_path:
        config["ssl_ca"] = ca_path
    return config


def str_to_varchar(max_len: int = 0) -> str:
    """
    Convert a string type to a VARCHAR()
    """
    if max_len <= 0:
        return "VARCHAR(255)"
    return f"VARCHAR({max_len})"


def list_to_json(data_type: str | None = None, extra_args: dict | None = None) -> str:
    """
    MySQL does not have a native array type similar to PostgreSQL arrays.
    We'll store lists as JSON.

    Signature intentionally accepts (data_type, extra_args) to mirror PostgreSQL
    list_to_array signature so table_to_query can call with kwargs like {"data_type": "str"}.
    """
    return "JSON"


data_type_sogo_to_mysql: dict[str, Any] = {
    "dict":     "JSON",
    "json":     "JSON",
    "str":      str_to_varchar,
    "list":     list_to_json,
    "serial":   "BIGINT AUTO_INCREMENT",
    "int8":     "SMALLINT",
    "bool":     "TINYINT(1)",
    "datetime": "DATETIME",
    "int":      "BIGINT",   # FK to serial (BIGINT AUTO_INCREMENT) in MySQL
    "text":     "MEDIUMTEXT",
    "tsvector": "MEDIUMTEXT",  # no tsvector type on MariaDB; full-text search uses a FULLTEXT index on TEXT
    "bytes":    "LONGBLOB",
}

data_type_mysql_to_sogo: dict[str, str] = {
    "json":       "dict",
    "varchar":    "str",
    "char":       "str",
    "text":       "text",
    "longtext":   "json",
    "mediumtext": "text",
    "int": "int",
    "integer": "int",
    "bigint": "int",
    "smallint":   "int8",
    "tinyint(1)": "bool",
    "datetime":   "datetime",
    "tinyint": "int",
    "longblob":   "bytes",
    "mediumblob": "bytes",
    "blob":       "bytes",
}


def column_to_type(column: Column) -> str:
    """
    Return the mysql data type of a column
    """
    data_type = data_type_sogo_to_mysql[column.data_type]
    if isinstance(data_type, str):
        return data_type
    if callable(data_type):
        if column.extra_args is None:
            return data_type()
        return data_type(**column.extra_args)
    raise BugException("Invalid data type mapping for mysql")


def table_to_query(table: Table) -> str:
    """
    Return the SQL string to create a table in MySQL
    """
    if not isinstance(table, Table):
        logger_sql.error("Try generate a table without the class Table")
        raise BugException(f": {__name__} Try generate a table without the class Table")

    sql_all_column: list[str] = []
    for column in table.columns:
        sql_column = f"`{column.name}` {column_to_type(column)}"

        if not column.is_nullable:
            sql_column += " NOT NULL"
        else:
            # for testing clarity
            sql_column += " "

        if column.is_unique:
            sql_column += " UNIQUE"

        sql_all_column.append(sql_column)

    if table.primary_keys:
        pk = ", ".join(f"`{p}`" for p in table.primary_keys)
        sql_all_column.append(f"PRIMARY KEY ({pk})")

    sql_query = f"CREATE TABLE `{table.name}` ({', '.join(sql_all_column)}) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    return sql_query


def add_column_to_query(table: Table, column: Column, default: Any = None) -> tuple[str, list[Any]]:
    """
    Return the SQL string to add a column to a table in MySQL/MariaDB, and its parameters

    Works on both MySQL and MariaDB:
    * no "ADD COLUMN IF NOT EXISTS", it is MariaDB only: the caller checks the column first;
    * the default is an expression "DEFAULT (value)": MySQL refuses a literal default on
      JSON/TEXT/BLOB columns (MySQL 8.0.13+, MariaDB 10.2+).
    """
    params: list[Any] = []
    sql_column = f"`{column.name}` {column_to_type(column)}"

    if not column.is_nullable:
        sql_column += " NOT NULL"

    if default is not None:
        sql_column += " DEFAULT (%s)"
        params.append(json.dumps(default) if isinstance(default, (dict, list)) else default)

    if column.is_unique:
        sql_column += " UNIQUE"

    return f"ALTER TABLE `{table.name}` ADD COLUMN {sql_column}", params


def modify_column_to_query(table: Table, column: Column) -> str:
    """
    Return the SQL string to change the type and the nullability of a column in MySQL

    UNIQUE is left out on purpose: the existing index is kept, repeating it would create a second one.
    """
    nullability = "NULL" if column.is_nullable else "NOT NULL"
    return f"ALTER TABLE `{table.name}` MODIFY COLUMN `{column.name}` {column_to_type(column)} {nullability}"


def _col_ref(name: str) -> str:
    """Build a backtick-quoted column reference, supporting qualified names (table.column).

    Each component is validated against REX_VALID_NAMES to prevent SQL injection.
    """
    parts: list[str] = name.split(".", 1) if "." in name else [name]
    for part in parts:
        if not re.match(REX_VALID_NAMES, part):
            raise BugException(f"Invalid column/table name component: {part}")
    if len(parts) == 2:
        return f"`{parts[0]}`.`{parts[1]}`"
    return f"`{parts[0]}`"


def _row_converters(columns: list[Column]) -> dict[int, Callable[[Any], Any]]:
    """
    Return, by position in the SELECT, the function converting a MySQL value to its python type.
    The positions are those of the selected columns, not of the table: no conversion for SELECT *.
    """
    converters: dict[int, Callable[[Any], Any]] = {}
    for idx, col in enumerate(columns):
        if col.data_type in {"json", "dict", "list"}:
            converters[idx] = json.loads
        elif col.data_type == "bool":
            converters[idx] = bool
    return converters


def _convert_row(record: tuple[Any, ...], converters: dict[int, Callable[[Any], Any]]) -> tuple[Any, ...]:
    """
    Convert the values of a row, a NULL stays None
    """
    if not converters:
        return record
    values = list(record)
    for idx, conv in converters.items():
        if values[idx] is not None:
            values[idx] = conv(values[idx])
    return tuple(values)


def _boolean_prefix(terms: list[str]) -> str:
    """Boolean-mode search string requiring each term as a prefix (joe -> +joe*)."""
    return " ".join(f"+{term}*" for term in terms)


def _json_array_contains_any(condition: JsonArrayContainsAnyCondition, params: list[Any]) -> str:
    """Render JSON_CONTAINS(column, value[, '$.key']) for each value, joined with OR.

    Each value is passed as a JSON-encoded parameter; the key is checked against REX_VALID_NAMES
    since it is written in the JSON path.

    With ignore_case, JSON_CONTAINS (case-sensitive) is replaced by an EXISTS over the JSON_TABLE rows
    of the array, comparing LOWER() of both sides. JSON_TABLE decodes the stored JSON, whose non-ASCII
    characters are escaped (json.dumps), so LOWER() sees the real characters.
    """
    if not condition.values:
        return "1 = 0"
    if condition.json_key is not None and not re.match(REX_VALID_NAMES, condition.json_key):
        raise BugException(f"Invalid JSON key: {condition.json_key}")
    column: str = _col_ref(condition.param_name)
    if condition.ignore_case:
        array_path: str = f"$.{condition.json_key}[*]" if condition.json_key is not None else "$[*]"
        placeholders: str = ", ".join("LOWER(%s)" for _ in condition.values)
        params.extend(condition.values)
        return (f"EXISTS (SELECT 1 FROM JSON_TABLE({column}, '{array_path}' COLUMNS (val TEXT PATH '$')) AS elem "
                f"WHERE LOWER(elem.val) IN ({placeholders}))")
    path: str = f", '$.{condition.json_key}'" if condition.json_key is not None else ""
    parts: list[str] = []
    for value in condition.values:
        parts.append(f"JSON_CONTAINS({column}, %s{path})")
        params.append(json.dumps(value))
    return "(" + " OR ".join(parts) + ")"


def condition_to_query(condition: Condition, add_where: bool = False) -> tuple[str, list[Any]]:  # pylint: disable=too-many-statements
    """
    Convert Condition objects into a SQL WHERE fragment and a list of parameter values.

    Returns: (sql_fragment, params)
    Example: ("WHERE (`col1` = %s AND `col2` != %s)", [val1, val2])
    """
    params: list[Any] = []

    if isinstance(condition, EqualCondition):
        sql_condition = f"{_col_ref(condition.param_name)} = %s"
        params.append(condition.param_value)
    elif isinstance(condition, NotEqualCondition):
        sql_condition = f"{_col_ref(condition.param_name)} != %s"
        params.append(condition.param_value)
    elif isinstance(condition, AndCondition):
        sql_condition = "("
        first = True
        for cond in condition.conditions:
            cond_sql, cond_params = condition_to_query(cond)
            if cond_sql.strip().upper().startswith("WHERE "):
                cond_sql = cond_sql.strip()[6:]
            if first:
                sql_condition += f"{cond_sql}"
                first = False
            else:
                sql_condition += f" AND {cond_sql}"
            params.extend(cond_params)
        sql_condition += ")"
    elif isinstance(condition, OrCondition):
        sql_condition = "("
        first = True
        for cond in condition.conditions:
            cond_sql, cond_params = condition_to_query(cond)
            if cond_sql.strip().upper().startswith("WHERE "):
                cond_sql = cond_sql.strip()[6:]
            if first:
                sql_condition += f"{cond_sql}"
                first = False
            else:
                sql_condition += f" OR {cond_sql}"
            params.extend(cond_params)
        sql_condition += ")"
    elif isinstance(condition, LessOrEqualCondition):
        sql_condition = f"{_col_ref(condition.param_name)} <= %s"
        params.append(condition.param_value)
    elif isinstance(condition, GreaterOrEqualCondition):
        sql_condition = f"{_col_ref(condition.param_name)} >= %s"
        params.append(condition.param_value)
    elif isinstance(condition, IsNullCondition):
        sql_condition = f"{_col_ref(condition.param_name)} IS NULL"
    elif isinstance(condition, IsNotNullCondition):
        sql_condition = f"{_col_ref(condition.param_name)} IS NOT NULL"
    elif isinstance(condition, LikeCondition):
        sql_condition = f"{_col_ref(condition.param_name)} LIKE %s"
        params.append(condition.pattern)
    elif isinstance(condition, NotLikeCondition):
        sql_condition = f"{_col_ref(condition.param_name)} NOT LIKE %s"
        params.append(condition.pattern)
    elif isinstance(condition, FullTextCondition):
        terms = condition.terms()
        if not terms:
            sql_condition = "1 = 0"
        else:
            sql_condition = f"MATCH ({_col_ref(condition.param_name)}) AGAINST (%s IN BOOLEAN MODE)"
            params.append(_boolean_prefix(terms))
    elif isinstance(condition, JsonArrayContainsAnyCondition):
        sql_condition = _json_array_contains_any(condition, params)
    elif isinstance(condition, TrueCondition):
        sql_condition = "1 = 1"
    else:
        logger_sql.error("Unknown Condition type %s", type(condition))
        raise BugException("Unknown Condition type")

    if add_where:
        sql_condition = "WHERE " + sql_condition

    return sql_condition, params


class ClientMySQL(ClientSQL):
    """
    MySQL implementation of ClientSQL
    """

    def __init__(self, db_user: str, db_pwd: str, db_host: str, db_port: int, db_ssl: bool, db_enc: str, db_name: str = "sogo",
                 db_check_cert: str = cs.CERT_TRUSTED, db_ca_path: str = ""):
        """
        Init the MySQL client.
        TLS options: see get_ssl_config.
        """
        self.safe_conn_string: str = f"mysql://SOGO_P_DB_USER:SOGO_P_DB_PWD@{db_host}:{db_port}/{db_name}?charset={db_enc}"
        self.conn_config = {
            "user": db_user,
            "password": db_pwd,
            "host": db_host,
            "port": db_port,
            "database": db_name,
            "connection_timeout": 5,
            "use_pure": True,
            "charset": db_enc,
            # rowcount of UPDATE = rows matched, not rows changed (as PostgreSQL): an UPDATE
            # writing the same value must not look like "no row found"
            "client_flags": [ClientFlag.FOUND_ROWS],
            # Unbuffered cursors: a select generator closed before its last row (caller error,
            # early stop) must discard the unread rows, not raise "Unread result found" on close
            # and leave them on the connection for the next query
            "consume_results": True,
            **get_ssl_config(db_ssl, db_check_cert, db_ca_path),
        }
        self.require_tls = db_ssl
        self.db_conn: Any = None

    def connect(self) -> None:
        """
        Connect to the MySQL database and check if this is OK.
        """
        try:
            self.db_conn = mysql.connector.connect(**self.conn_config)
        except Error as e:
            logger.error("Cannot connect to %s reason: %s", self.safe_conn_string, repr(e))
            raise RequestException("MySQL database connection error") from e

        # Without ssl_verify_cert the connector silently falls back to a plain connection
        # when the server has no TLS: refuse it when TLS is required.
        if self.require_tls and not self.db_conn.is_secure:
            self.db_conn.close()
            self.db_conn = None
            logger.error("Cannot connect to %s reason: TLS is required but the server does not support it", self.safe_conn_string)
            raise RequestException("MySQL database connection error: TLS is required but the server does not support it")

    def is_connected(self) -> bool:
        """
        Return True if the client has an open connection to the database
        """
        return self.db_conn is not None and bool(self.db_conn.is_connected())

    def get_table_info(self, table_name: str) -> OrderedDict | None:
        """
        Return None if the table was not found.
        If found, return a dict as {"column_name": "data_type", ...}
        """
        if not re.match(REX_VALID_NAMES, table_name):
            logger_sql.error("Trying to get a table info from an invalid table name: %s", table_name)
            raise BugException(f"Trying to get a table info from an invalid table name: {table_name}")

        if self.db_conn is None or not self.db_conn.is_connected():
            self.connect()

        ret = OrderedDict()
        sql_query = "SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s"

        params = cast(tuple[str, str], (str(self.conn_config["database"]), str(table_name)))

        logger_sql.info("QUERY COMMAND: %s -- params=%s", sql_query, params)

        if self.db_conn is not None:
            cursor = self.db_conn.cursor()
            try:
                cursor.execute(sql_query, params)
                all_record = cursor.fetchall()
                logger_sql.info("QUERY RESULT: %s", all_record)
            except Error as e:
                logger_sql.error("Error when fetching table info: %s", e)
                all_record = []
            finally:
                cursor.close()

            for col_name, data_type in all_record:
                data_type_lower = str(data_type).lower()
                ret[col_name] = data_type_mysql_to_sogo[data_type_lower]

        return ret

    def create_table(self, table: Table) -> None:
        """
        Create a table in MySQL. Table should already be sql-exploit free (names validated).
        """
        if self.db_conn is None or not self.db_conn.is_connected():
            self.connect()

        sql_query = table_to_query(table)
        logger_sql.info("QUERY: %s", sql_query)

        if self.db_conn is not None:
            cursor = self.db_conn.cursor()
            try:
                cursor.execute(sql_query)
                self.db_conn.commit()
            except ProgrammingError as e:
                if "already exists" in str(e).lower():
                    logger_sql.warning("Attempted to create a table that already exist %s, the schema may be different", table.name)
                else:
                    logger_sql.error("Error when creating table %s: %s", table.name, e)
                    self.db_conn.rollback()
                    raise RequestException("Error when creating table") from e
            except Error as e:
                logger_sql.error("Error when creating table %s: %s", table.name, e)
                self.db_conn.rollback()
                raise RequestException("Error when creating table") from e
            finally:
                cursor.close()

    def create_indexes(self, table: Table) -> None:
        """Create all indexes defined on the table. Existing indexes are silently skipped."""
        if not table.index:
            return
        if self.db_conn is None or not self.db_conn.is_connected():
            self.connect()
        for idx in table.index:
            cols = ", ".join(f"`{c}`" for c in idx.columns)
            if idx.fulltext:
                sql_query = f"CREATE FULLTEXT INDEX `{idx.name}` ON `{table.name}` ({cols})"
            else:
                unique_kw = "UNIQUE " if idx.unique else ""
                sql_query = f"CREATE {unique_kw}INDEX `{idx.name}` ON `{table.name}` ({cols})"
            logger_sql.info("QUERY INDEX: %s", sql_query)
            if self.db_conn is not None:
                cursor = self.db_conn.cursor()
                try:
                    cursor.execute(sql_query)
                    self.db_conn.commit()
                except ProgrammingError as e:
                    if "duplicate" in str(e).lower() or "exists" in str(e).lower():
                        logger_sql.info("Index %s already exists on %s, skipping", idx.name, table.name)
                    else:
                        logger_sql.error("Error creating index %s on %s: %s", idx.name, table.name, e)
                except Error as e:
                    logger_sql.error("Error creating index %s on %s: %s", idx.name, table.name, e)
                finally:
                    cursor.close()

    def create_several_table(self, table_list: list[Table]) -> None:
        """
        Create several tables and their indexes
        """
        if self.db_conn is None or not self.db_conn.is_connected():
            self.connect()

        for table in table_list:
            self.create_table(table)
            self.create_indexes(table)

    def _alter_table(self, table: Table, sql_query: str, params: list[Any] | None = None) -> None:
        """
        Execute a query altering a table
        """
        if self.db_conn is None or not self.db_conn.is_connected():
            self.connect()

        logger_sql.info("QUERY: %s -- params=%s", sql_query, params)

        if self.db_conn is not None:
            cursor = self.db_conn.cursor()
            try:
                cursor.execute(sql_query, tuple(params) if params else None)
                self.db_conn.commit()
            except Error as e:
                logger_sql.error("Error when altering table %s: %s", table.name, e)
                self.db_conn.rollback()
                raise RequestException(f"Error when altering table {table.name}") from e
            finally:
                cursor.close()

    def _column_exists(self, table: Table, column: Column) -> bool:
        """
        Return True if the column exists in the table

        :raises RequestException: if the database could not be queried
        """
        if self.db_conn is None or not self.db_conn.is_connected():
            self.connect()

        sql_query = ("SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS "
                     "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND COLUMN_NAME = %s")
        params = (str(self.conn_config["database"]), table.name, column.name)
        logger_sql.info("QUERY COMMAND: %s -- params=%s", sql_query, params)

        cursor = self.db_conn.cursor()
        try:
            cursor.execute(sql_query, params)
            return bool(cursor.fetchall())
        except Error as e:
            logger_sql.error("Error when looking for column %s in table %s: %s", column.name, table.name, e)
            raise RequestException(f"Error when looking for column {column.name} in table {table.name}") from e
        finally:
            cursor.close()

    def add_column(self, table: Table, column: Column, default: Any = None) -> None:
        """
        Add a column at the end of an existing table. Does nothing if the column already exists.

        A NOT NULL column needs a default, which is kept (see ClientSQL.add_column).
        """
        if not column.is_nullable and default is None:
            raise BugException(f"Column {column.name} added to table {table.name} is NOT NULL and needs a default")
        if self._column_exists(table, column):
            logger_sql.info("Column %s already exists in table %s, not added", column.name, table.name)
            return
        sql_query, params = add_column_to_query(table, column, default)
        self._alter_table(table, sql_query, params)

    def modify_column(self, table: Table, column: Column) -> None:
        """
        Change the type and the nullability of an existing column to match the given Column.
        Only to widen a column (see ClientSQL.modify_column).

        Column.is_unique is ignored: existing unique constraints are kept and none is added.
        """
        self._alter_table(table, modify_column_to_query(table, column))

    def insert_in_table(self, table_name: str, column_tuple: tuple[str, ...], values_tuple: list[list[Any]]) -> int:
        """
        Insert one or more rows into a table
        """
        ret = 0
        if self.db_conn and not self.db_conn.is_connected():
            self.connect()

        insert_len = len(column_tuple)
        sql_all_values: list[Any] = []
        placeholders_per_row = "(" + ", ".join(["%s"] * insert_len) + ")"
        sql_all_placeholder = []

        for values in values_tuple:
            if (value_len := len(values)) != insert_len:
                logger_sql.error("Try to insert more or less data than the columns. Column size: %s, data_size: %s", insert_len, value_len)
                raise BugException(f"Try to insert more or less data than the columns. Column size: {insert_len}, data_size: {value_len}")
            for idx, value in enumerate(values):
                if isinstance(value, FullTextValue):
                    values[idx] = value.text
                elif isinstance(value, dict) or isinstance(value, list):
                    values[idx] = json.dumps(value)
            sql_all_placeholder.append(placeholders_per_row)
            sql_all_values.extend(values)

        columns_sql = ", ".join(f"`{c}`" for c in column_tuple)
        sql_query = f"INSERT INTO `{table_name}` ({columns_sql}) VALUES {', '.join(sql_all_placeholder)}"

        logger_sql.info("QUERY COMMAND: %s -- params=%s", sql_query, sql_all_values)

        if self.db_conn is not None:
            cursor = self.db_conn.cursor()
            try:
                cursor.execute(sql_query, tuple(sql_all_values))
                ret = cursor.rowcount or 0
                if ret == 0:
                    logger_sql.info("QUERY RESULT: None inserted")
                else:
                    logger_sql.info("QUERY RESULT: inserted %s rows", ret)
                self.db_conn.commit()
            except Error as e:
                logger_sql.error("Error (%s) when inserting table %s: %s", type(e), table_name, e)
                self.db_conn.rollback()
            finally:
                cursor.close()

        return ret

    def update_in_table(self, table_name: str, column_tuple: tuple, values_list: list, condition: Condition) -> int:
        """
        Update rows in a table
        """
        ret = 0
        if self.db_conn and not self.db_conn.is_connected():
            self.connect()

        # Check column len and values len
        insert_len = len(column_tuple)
        if (value_len := len(values_list)) != insert_len:
            logger_sql.error("Try to update more or less data than the specified columns. Column size: %s, data_size: %s", insert_len, value_len)
            raise BugException(f"Try to update more or less data than the specified columns. Column size: {insert_len}, data_size: {value_len}")

        # Prepare set expressions and convert dict/list to json strings
        set_parts = []
        params: list[Any] = []
        for idx, col in enumerate(column_tuple):
            val = values_list[idx]
            if isinstance(val, FullTextValue):
                val = val.text
            elif isinstance(val, dict) or isinstance(val, list):
                val = json.dumps(val)
            set_parts.append(f"`{col}` = %s")
            params.append(val)

        cond_sql, cond_params = condition_to_query(condition, add_where=True)
        params.extend(cond_params)

        # Create and execute the query
        sql_query = f"UPDATE `{table_name}` SET {', '.join(set_parts)} {cond_sql}"

        if self.db_conn is not None:
            logger_sql.info("QUERY COMMAND: %s -- params=%s", sql_query, params)
            cursor = self.db_conn.cursor()
            try:
                cursor.execute(sql_query, tuple(params))
                ret = cursor.rowcount or 0
                if ret == 0:
                    logger_sql.info("QUERY RESULT: None updated")
                else:
                    logger_sql.info("QUERY RESULT: updated %s rows", ret)
                self.db_conn.commit()
            except Error as e:
                logger_sql.error("Error (%s) when updating table %s: %s", type(e), table_name, e)
                self.db_conn.rollback()
            finally:
                cursor.close()

        return ret

    def select_from_table(self, table: Table, columns: list[Column], condition: Condition,
                          offset: int = 0, limit: int = 0,
                          sort_by: str | None = None, order: Order = Order.ASC,
                          rank_by: FullTextCondition | None = None) -> Generator[tuple[Any, ...], None, None]:
        """
        Select values from a table under conditions

        offset = 0 means no offset
        limit = 0 means no limit (all rows)

        :param table_name: Name of the table
        :type table_name: str
        :param column_tuple: tuple of the column name to select
        :type column_tuple: tuple[str, ...]
        :param condition: Condition on the query
        :type condition: Condition
        :param offset: Number of rows to skip, defaults to 0
        :type offset: int
        :param limit: Maximum number of rows to return, defaults to 0 (no limit)
        :type limit: int
        :param sort_by: Column name to sort by, defaults to None
        :type sort_by: str | None
        :param order: Sort direction (ASC or DESC), defaults to Order.ASC
        :type order: Order
        :yield: A generator, each item is a tuple with the values corresponding to the column_tuple param
        :rtype: Generator[tuple[Any, ...], None, None]
        """
        if self.db_conn and not self.db_conn.is_connected():
            self.connect()
        if len(columns) == 0:
            columns_sql = "*"
        else:
            columns_sql = ", ".join(f"`{c.name}`" for c in columns)

        cond_sql, params = condition_to_query(condition, add_where=True)

        # Build ORDER BY clause. rank_by (full-text relevance) takes precedence; sort_by is
        # kept as a secondary, stable tiebreaker. The rank placeholder is appended after the
        # WHERE params since ORDER BY follows WHERE in the statement.
        order_terms = []
        if rank_by is not None:
            rank_terms = rank_by.terms()
            if rank_terms:
                order_terms.append(f"MATCH ({_col_ref(rank_by.param_name)}) AGAINST (%s IN BOOLEAN MODE) DESC")
                params.append(_boolean_prefix(rank_terms))
        if sort_by:
            order_terms.append(f"{_col_ref(sort_by)} {'ASC' if order == Order.ASC else 'DESC'}")
        order_clause = f" ORDER BY {', '.join(order_terms)}" if order_terms else ""

        # Build LIMIT and OFFSET clauses
        limit_clause = ""
        if limit > 0:
            limit_clause = f" LIMIT {limit}"

        offset_clause = ""
        if offset > 0:
            offset_clause = f" OFFSET {offset}"

        sql_query = f"SELECT {columns_sql} FROM `{table.name}` {cond_sql}{order_clause}{limit_clause}{offset_clause}"

        logger_sql.info("QUERY COMMAND: %s -- params=%s", sql_query, params)

        if self.db_conn is not None:
            cursor = self.db_conn.cursor()
            # Unbuffered cursor: rowcount is -1 until every row is read, so count while reading.
            # Logged in finally to also cover a caller that stops before the last row.
            rows_fetched = 0
            try:
                cursor.execute(sql_query, tuple(params))
                converters = _row_converters(columns)
                while (record := cursor.fetchone()) is not None:
                    rows_fetched += 1
                    yield _convert_row(record, converters)
            except Error as e:
                logger_sql.error("Error when selecting table %s: %s", table.name, e)
            finally:
                if rows_fetched == 0:
                    logger_sql.info("QUERY RESULT: empty")
                else:
                    logger_sql.info("QUERY RESULT: fetch %s rows", rows_fetched)
                cursor.close()

    def select_from_several_table(  # pylint: disable=too-many-locals
        self,
        table: Table,
        joins: list[JoinClause],
        columns_dict: OrderedDict[str, list[Column]],
        condition: Condition,
        sort_by: str | None = None,
        order: Order = Order.ASC,
        limit: int = 0,
    ) -> Generator[tuple[Any, ...], None, None]:
        """Select values from several tables using INNER JOIN.

        Column names and condition param_names may be qualified (table.column).
        """
        if self.db_conn and not self.db_conn.is_connected():
            self.connect()

        join_parts: list[str] = []
        for j in joins:
            if not re.match(REX_VALID_NAMES, j.table):
                raise BugException(f"Invalid JOIN table name: {j.table}")
            join_parts.append(f" INNER JOIN `{j.table}` ON {_col_ref(j.left_col)} = {_col_ref(j.right_col)}")

        cond_sql, params = condition_to_query(condition, add_where=True)
        order_clause = f" ORDER BY {_col_ref(sort_by)} {'ASC' if order == Order.ASC else 'DESC'}" if sort_by else ""
        limit_clause = f" LIMIT {limit}" if limit > 0 else ""

        # Qualified names (table.column) for the join; a dotted name is not a valid Column name
        qualified_names: list[str] = [
            f"{table_name}.{col.name}" for table_name, columns in columns_dict.items() for col in columns
        ]
        # Same order as qualified_names: the row converters go by position and data_type
        selected_columns: list[Column] = [col for columns in columns_dict.values() for col in columns]

        sql_query = (f"SELECT {', '.join(_col_ref(name) for name in qualified_names)} "
                     f"FROM `{table.name}`{''.join(join_parts)} {cond_sql}{order_clause}{limit_clause}")

        logger_sql.info("QUERY JOIN: %s -- params=%s", sql_query, params)

        if self.db_conn is not None:
            cursor = self.db_conn.cursor()
            # Unbuffered cursor: rowcount is -1 until every row is read, so count while reading
            rows_fetched = 0
            try:
                cursor.execute(sql_query, tuple(params))
                converters = _row_converters(selected_columns)
                while (record := cursor.fetchone()) is not None:
                    rows_fetched += 1
                    yield _convert_row(record, converters)
            except Error as e:
                logger_sql.error("Error in select_from_several_table: %s", e)
            finally:
                if rows_fetched == 0:
                    logger_sql.info("QUERY JOIN RESULT: empty")
                else:
                    logger_sql.info("QUERY JOIN RESULT: fetch %s rows", rows_fetched)
                cursor.close()

    def count_row_in_table(self, table_name: str, condition: Condition, column_name: str = "*") -> int:
        """
        Count rows in a table under conditions

        :param table_name: Name of the table
        :type table_name: str
        :param condition: Condition on the query
        :type condition: Condition
        :param column_name: Name of the column, or "*" by default
        :type column_name: str
        :return: A number indicates the number of rows of the result
        :rtype: int
        """
        if self.db_conn and not self.db_conn.is_connected():
            self.connect()

        if column_name == "*":
            count_query = "COUNT(*)"
        else:
            count_query = f"COUNT(`{column_name}`)"

        cond_sql, params = condition_to_query(condition, add_where=True)
        sql_query = f"SELECT {count_query} FROM `{table_name}` {cond_sql}"

        logger_sql.info("QUERY COMMAND: %s -- params=%s", sql_query, params)

        count_ret = 0
        if self.db_conn is not None:
            cursor = self.db_conn.cursor()
            try:
                cursor.execute(sql_query, tuple(params))
                record = cursor.fetchone()
                if record:
                    count_ret = record[0]
                logger_sql.info("QUERY RESULT: COUNT: %s rows", count_ret)
            except Error as e:
                logger_sql.error("Error when counting rows in table %s: %s", table_name, e)
            finally:
                cursor.close()

        return count_ret

    def delete_row_in_table(self, table_name: str, condition: Condition, expected_row: int = 0) -> int:
        """
        Delete rows in a table.

        Condition cannot be of type TrueCondition

        Set expected_row to a value greater than 0 to check beforehand with a COUNT if your condition
        returns the expected number of rows. 0 or negative values will not trigger any check.

        Example:
        If you're sure that only one row will be deleted, set expected_row=1 and this method
        will check before the delete query if, indeed, only 1 row will be deleted.

        :param table_name: Name of the table
        :type table_name: str
        :param condition: Condition for the query
        :type condition: Condition
        :param expected_row: Expected number of rows to be deleted, defaults to 0
        :type expected_row: int, optional
        :raises BugException: raise if the condition is of type TrueCondition
        :raises RequestException: raise if the expected number of rows doesn't match
        :return: number of rows deleted
        :rtype: int
        """
        if isinstance(condition, TrueCondition):
            raise BugException("Condition for delete query is always True", err.ERROR_QUERY_DELETION_CONDITION)

        if self.db_conn and not self.db_conn.is_connected():
            self.connect()

        if expected_row > 0:
            # First count the rows to be deleted and check if it matches
            row_affected = self.count_row_in_table(table_name, condition)
            if expected_row != row_affected:
                raise RequestException(f"Expected number of row deleted is different! expected: {expected_row}, real {row_affected}", err.ERROR_QUERY_DELETION_ROWS)

        cond_sql, params = condition_to_query(condition, add_where=True)
        sql_query = f"DELETE FROM `{table_name}` {cond_sql}"

        logger_sql.info("QUERY COMMAND: %s -- params=%s", sql_query, params)

        count_ret = 0
        if self.db_conn is not None:
            cursor = self.db_conn.cursor()
            try:
                cursor.execute(sql_query, tuple(params))
                count_ret = cursor.rowcount or 0
                if count_ret == 0:
                    logger_sql.info("QUERY RESULT: None deleted")
                else:
                    logger_sql.info("QUERY RESULT: deleted %s rows", count_ret)
                self.db_conn.commit()
            except Error as e:
                logger_sql.error("Error when deleting rows from table %s: %s", table_name, e)
                self.db_conn.rollback()
            finally:
                cursor.close()

        return count_ret

    def close(self) -> None:
        """
        Close the connection to the database 
        """
        if self.db_conn is not None and self.db_conn.is_connected():
            try:
                self.db_conn.close()
            except Error as e:
                logger_sql.error("Error while closing mysql connection: %s", e)

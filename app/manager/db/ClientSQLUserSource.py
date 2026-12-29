
from __future__ import annotations
from typing import TYPE_CHECKING, Any, Generator, NamedTuple
import time

from app.utils.db.Table import Table, Column
from app.manager.user_source.ClientUserSource import ClientUserSource
from app.utils import constants as cs
from app.utils import errors as err
from app.utils import exceptions as exc
from app.utils.db import Condition
from app.utils.maths.crypto_common import check_password, load_sym_key
from app.utils.module.importManager import import_and_instantiate_manager
from app.utils.logger.logger import logger_sql
from app.utils.strings import SecretString


if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL

DB_MAPPING = {
    "postgresql": "ClientPostgreSQL",
    "mysql": "ClientMySQL"
}

# Columns of the user source tables, shared by the clients of a process (a client lives for one call).
# Read again after COLUMNS_CACHE_TTL seconds (a column dropped or added in the table), or at once when
# a field named by the settings was not among the fields checked at the last read (a setting just changed).
COLUMNS_CACHE_TTL = 300

class _TableColumns(NamedTuple):
    read_at: float              # time.monotonic() of the read
    columns: tuple[str, ...]    # columns of the table, in the order given by the database (any order)
    checked: frozenset[str]     # fields known to be in the table or not: the columns and the fields looked for

_columns_cache: dict[tuple[str, ...], _TableColumns] = {}

def clear_columns_cache() -> None:
    """
    Forget the columns read for every user source table (tests, or a table known to have changed).
    """
    _columns_cache.clear()

def parse_db_user_record(record: dict[str, Any]) -> dict[str, list[str]]:
    """
    Db record return values as string, or int. Just transform them into strings

    :param record: _description_
    :type record: tuple[str, dict[str, list[bytes]]]
    :rtype: _type_
    """
    user_dict: dict[str, list[str]] = {}
    for attribute, values in record.items():
        user_dict[attribute] = [values]
    return user_dict

class ClientSQLUserSource(ClientUserSource):
    """
    Client for User Sources that use sql protocol (Mariadb, Postgresql...)
    """
    def __init__(self, db_type: str, db_param: dict,
                    db_table: str,
                    db_uid: str,
                    db_mails: list[str],
                    db_cn: str,
                    db_pwd: str,
                    db_ou: str,
                    db_pwd_algo:str,
                    db_search:list[str],
                    db_filter: Condition.Condition|None = None,
                    db_sim_key_type: str = "",
                    db_sim_key_value: str = "",
                    db_extra_fields: list[str] | None = None):
        """
        db_sim_key_type / db_sim_key_value: key of the sym-aes-128-cbc password algorithm
        (US_SIM_KEY_TYPE / US_SIM_KEY_VALUE, see load_sym_key). Empty for the other algorithms.
        db_extra_fields: other fields named by the settings (resource kind, bookings, extra info): the
        cached columns of the table are read again when one of them was not looked for yet.
        """
        super().__init__()
        self.client_sql: ClientSQL = import_and_instantiate_manager(
            module_path="app.manager.db",
            module_and_class_name=DB_MAPPING[db_type],
            module_args=db_param,
        )
        self.db_table = db_table
        self.uid_field = db_uid
        self.cn_field = db_cn
        self.mail_fields = db_mails
        self.pwd_field = db_pwd
        self.ou_field = db_ou
        self.pwd_algo = db_pwd_algo
        self.db_filter = db_filter
        self.db_search = db_search
        self.sim_key_type = db_sim_key_type
        self.sim_key_value = db_sim_key_value
        self.columns_cache_key: tuple[str, ...] = (db_type, str(db_param.get("db_host", "")),
                                                   str(db_param.get("db_port", "")),
                                                   str(db_param.get("db_name", "")), db_table)
        self.settings_fields: frozenset[str] = frozenset(
            field for field in [db_uid, db_cn, db_pwd, db_ou, *db_mails, *(db_extra_fields or [])] if field)

    def connect(self) -> None:
        self.client_sql.connect()

    def get_table_columns(self) -> tuple[str, ...]:
        """
        Columns of the user source table, from the process cache or read in the database (see COLUMNS_CACHE_TTL).

        :raises AggravatedException: if the table does not exist
        :return: The column names
        :rtype: tuple[str, ...]
        """
        now = time.monotonic()
        cached = _columns_cache.get(self.columns_cache_key)
        fresh = cached is not None and now - cached.read_at < COLUMNS_CACHE_TTL
        if cached is not None and fresh and self.settings_fields <= cached.checked:
            return cached.columns
        table_info = self.client_sql.get_table_info(self.db_table)
        if not table_info:
            raise exc.AggravatedException(error=err.ERROR_US_DB_MISSING_TABLE)
        columns = tuple(table_info.keys())
        checked = frozenset(columns) | self.settings_fields
        if cached is not None and fresh:
            # Another user source on the same table may look for other fields
            checked |= cached.checked
        _columns_cache[self.columns_cache_key] = _TableColumns(read_at=now, columns=columns, checked=checked)
        return columns

    def _select_users(self, condition: Condition.Condition, limit: int = 0, offset: int = 0,
                      sort_by: str | None = None, order: Condition.Order = Condition.Order.ASC
                      ) -> Generator[dict[str, Any]]:
        """
        Select the users matching condition, each as {column: value}.
        The columns are named in the SELECT, so the values come back in this order, whatever the order
        in which the database lists the columns of the table (no ORDER BY in INFORMATION_SCHEMA).

        :param condition: WHERE condition
        :type condition: Condition.Condition
        :param limit: Maximum number of rows, 0 for all
        :type limit: int
        :param offset: Rows skipped
        :type offset: int
        :param sort_by: Column to sort by, ignored if not a column of the table
        :type sort_by: str | None
        :param order: Sort direction
        :type order: Condition.Order
        :raises AggravatedException: if the table does not exist
        :yield: The users found
        :rtype: Generator[dict[str, Any]]
        """
        columns_name = self.get_table_columns()
        # "str" type: values as the database returns them (no conversion by the MySQL client)
        columns = [Column(name, data_type="str") for name in columns_name]
        us_table = Table(self.db_table, columns=columns)
        sort_column: str | None = sort_by if sort_by in columns_name else None
        for record in self.client_sql.select_from_table(us_table, columns=columns, condition=condition, limit=limit,
                                                        offset=offset, sort_by=sort_column, order=order):
            yield dict(zip(columns_name, record))

    def check_login(self, username: str, password: str, domain:str, known_dn: str = "") -> tuple[bool, dict, dict[str, list[str]]]:
        """
        Check the credentials of a usermary

        Returns a tuple:
        * bool, True if the login has been successful
        * dict, Extra info for the login/passwword policy
        * dict, contact Info

        :param username: _description_
        :type username: str
        :param password: _description_
        :type password: str
        :param domain: _description_
        :type domain: str
        :return: _description_
        :rtype: tuple[bool, dict, dict[str, list[str]]]
        """
        # Create the condition
        cond: Condition.Condition = Condition.EqualCondition(self.uid_field, username)
        if self.db_filter:
            cond = Condition.AndCondition(cond, self.db_filter)

        # Get the password in the database
        ret = list(self._select_users(cond))

        size = len(ret)
        if size == 0:
            return False, {}, {}
        if size > 1:
            raise exc.AggravatedException("More than one user returns for the login", err.ERROR_US_NOT_UNIQUE_USER)

        user = ret[0]
        #Get encrypted password
        if not self.pwd_field in user:
            raise exc.AggravatedException(f"Column for password missingn {self.pwd_field}", err.ERROR_US_DB_MISSING_PWD)
        encrypted_password = user[self.pwd_field]

        sym_key: bytes | None = None
        if self.sim_key_type:
            try:
                sym_key = load_sym_key(self.sim_key_type, self.sim_key_value)
            except (OSError, ValueError) as e:
                raise exc.AggravatedException(f"Cannot load the sym-aes-128-cbc key of the user source: {e}",
                                              err.ERROR_CONFIG_ERROR) from e

        match = check_password(password, encrypted_password, self.pwd_algo, sym_key=sym_key)
        if match:
            return True, {}, parse_db_user_record(user)

        return False, {}, {}

    def search_user(self, search: str,
                    extra_condition: Condition.Condition,
                    limit:int,
                    offset:int,
                    sort:str,
                    order:str,
                    username:str,
                    domain:str,
                    password:str,
                    with_total: bool = True) -> Generator[dict[str, list[str]]]:
        """
        Search users for autocompletion, max 100 entries

        :param search: String to search
        :type search: str
        :param extra_condition: extra conditions for autocompletion
        :type extra_condition: Condition
        :param sort: Column to sort by, ignored if empty or not a column of the table
        :param order: "asc" or "desc"
        :param with_total: Run the COUNT for the first yield, else yield {"total": None}
        :return: infos of the user
        :rtype: dict[str, list[str]]
        """
        # Raises before the COUNT if the table does not exist
        self.get_table_columns()

        #Merge db_filter with extra condition
        if self.db_filter:
            extra_condition = Condition.AndCondition(self.db_filter, extra_condition)
        if with_total:
            yield {"total": self.client_sql.count_row_in_table(self.db_table, condition=extra_condition)}
        else:
            yield {"total": None}
        # Without ORDER BY, LIMIT returns any matching rows and pages are not stable. A sort field
        # missing from the table (source misconfigured) is skipped rather than failing the query.
        sort_order: Condition.Order = Condition.Order.DESC if order == "desc" else Condition.Order.ASC
        for user in self._select_users(extra_condition, limit=limit, offset=offset, sort_by=sort or None,
                                       order=sort_order):
            yield parse_db_user_record(user)

    def get_user_info(self, uid:str, extra_condition:Condition.Condition, username:str, domain:str, password:str) -> dict[str, list[str]]:
        """
        Get info for a user or an empty dict if the user is not found/does not exist

        :param uid: _description_
        :type uid: str
        :param extra_condition: _description_
        :type extra_condition: Condition
        :param username: _description_
        :type username: str
        :param domain: _description_
        :type domain: str
        :param password: _description_
        :type password: str
        :return: _description_
        :rtype: dict[str, list[str]]
        """
        #Merge db_filter with extra condition
        if self.db_filter:
            extra_condition = Condition.AndCondition(self.db_filter, extra_condition)
        raws = list(self._select_users(extra_condition))

        if (n := len(raws)) == 1:
            return parse_db_user_record(raws[0])
        elif n > 1:
            raise exc.AggravatedException(f"More than one user returns for the uid {uid}", err.ERROR_US_NOT_UNIQUE_USER)

        return {}

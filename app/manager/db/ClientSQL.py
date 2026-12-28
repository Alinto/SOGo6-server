from abc import abstractmethod, ABCMeta
from typing import Any, Generator

from collections import OrderedDict

from app.utils.logger.logger import logger
from app.utils.db.Table import Table, Column
from app.utils.db.Condition import Condition, FullTextCondition, JoinClause, Order

class ClientSQL(metaclass=ABCMeta):
    """
    Abstract class inherited by differents kind of sql client
    """
    def __init__(self) -> None:
        """
        It shouldn't raise any Exception as SOGo will instantiate the object but not necessarily use it right on spot
        """

    @abstractmethod
    def connect(self) -> None:
        """
        Connect to the database and check this is ok.
        """
        logger.error("Method 'connect' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def is_connected(self) -> bool:
        """
        Return True if the client has an open connection to the database
        """
        logger.error("Method 'is_connected' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    def connect_if_needed(self) -> None:
        """
        Connect to the database only if there is no open connection, so that the current one is not
        replaced without being closed
        """
        if not self.is_connected():
            self.connect()

    @abstractmethod
    def get_table_info(self, table_name: str) -> dict[str,str] | None:
        """
        Return None if the table was not found
        If found return a dict as {"column_name": "data_type", ...}
        """
        logger.error("Method 'get_table_info' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def create_table(self, table: Table) -> None:
        """
        Create a table
        """
        logger.error("Method 'create_table' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def create_indexes(self, table: Table) -> None:
        """Create all indexes defined on the table. Skips indexes that already exist."""
        raise NotImplementedError

    @abstractmethod
    def create_several_table(self, table_list : list[Table]) -> None:
        """
        Create several tables
        """
        logger.error("Method 'create_several_table' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def add_column(self, table: Table, column: Column, default: Any = None) -> None:
        """
        Add a column at the end of an existing table. Does nothing if the column already exists.

        A NOT NULL column needs a default value. The default fills the existing rows and is kept,
        so that the previous version of SOGo, which does not know the column, can still insert rows
        (updates only add, see app/update).

        :param table: Table to alter
        :type table: Table
        :param column: Column to add
        :type column: Column
        :param default: Default value of the column, None means no default
        :type default: Any, optional
        :raises BugException: raise if the column is NOT NULL without a default
        :raises RequestException: raise if the database refuses the alteration
        """
        logger.error("Method 'add_column' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def modify_column(self, table: Table, column: Column) -> None:
        """
        Change the type and the nullability of an existing column to match the given Column.

        Only to widen a column (longer VARCHAR, NOT NULL to NULL, int8 to int), so that the previous
        version of SOGo still works on it: narrowing is done manually by the administrator.
        Column.is_unique is ignored: existing unique constraints are kept and none is added.

        :param table: Table to alter
        :type table: Table
        :param column: New definition of the column, found by its name
        :type column: Column
        :raises RequestException: raise if the database refuses the alteration
        """
        logger.error("Method 'modify_column' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def select_from_table(self, table: Table, columns: list[Column], condition: Condition,
                          offset: int = 0, limit: int = 0,
                          sort_by: str | None = None, order: Order = Order.ASC,
                          rank_by: FullTextCondition | None = None, strict: bool = False) -> Generator[tuple[Any, ...]]:
        """
        select values from a table

        :param table: table to look for
        :type table: Table
        :param columns: List of the columns to fetch, the values come back in this order. An empty list
            means all columns (SELECT *): the values then follow the physical order of the table,
            which depends on its update history, and are not converted to python types
        :type columns: list[Column]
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
        :param rank_by: When set, order by full-text relevance of this match (most relevant
            first), with sort_by kept as a secondary tiebreaker. Defaults to None.
        :type rank_by: FullTextCondition | None
        :param strict: Raise if the query fails, instead of logging the error and returning no row
        :type strict: bool
        :raises RequestException: strict only, the query failed
        """
        logger.error("Method 'select_from_table' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def select_from_several_table(
        self,
        table: Table,
        joins: list[JoinClause],
        columns_dict: OrderedDict[str, list[Column]],
        condition: Condition,
        sort_by: str | None = None,
        order: Order = Order.ASC,
        limit: int = 0,
    ) -> Generator[tuple[Any, ...]]:
        """Select values from several tables using INNER JOIN.

        Column names and condition param_names support qualified names (table.column).

        :param table_name: The base table.
        :param joins: List of JoinClause describing each INNER JOIN.
        :param column_tuple: Columns to select (qualified names recommended).
        :param condition: WHERE condition (use qualified param_names for ambiguous columns).
        :param sort_by: Qualified column name to sort by.
        :param order: Sort direction (ASC or DESC), defaults to Order.ASC.
        :param limit: Maximum rows (0 = no limit).
        """
        logger.error("Method 'select_from_several_table' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def count_row_in_table(self, table_name: str, condition: Condition, column_name: str = "*") -> int:
        """
        count row in a table
        """
        logger.error("Method 'count_row_in_table' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError


    @abstractmethod
    def insert_in_table(self, table_name: str, column_tuple: tuple[str, ...], values_tuple: list[list[Any]]) -> int:
        """
        Insert one or more row into a table
        """
        logger.error("Method 'insert_in_table' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def update_in_table(self, table_name: str, column_tuple: tuple, values_list: list, condition: Condition) -> int:
        """
        Update rows in a table
        """
        logger.error("Method 'update_in_table' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def delete_row_in_table(self, table_name: str, condition: Condition, expected_row: int = 0) -> int:
        """
        Delete rows in a table.

        Conditon cannot be of type TrueCondition

        Set expected_row to a value greater than 0 to check beforehand with a COUNT if your condition
        returns the expecte number of rows. 0 or negative values will not trigger any check.

        Example:
        If you're sure that only one row will be deleted, set expected_row=1 and this method
        will check before the delete query if, indeed, only 1 row will be deleted.

        :param table_name: Name of the table
        :type table_name: str
        :param condition: Condition for the query
        :type condition: Condition
        :param expected_row: Expected number of rows to be deleted, defaults to 0
        :type expected_row: int, optional
        :raises BugRequest: raise if the condition is of type TrueCondition
        :raises RequestException: raise if the expected number of rows doesn't match
        :return: number of rows deleted
        :rtype: int
        """
        logger.error("Method 'delete_row_in_table' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        """
        Close the connection to the database
        """
        logger.error("Method 'close' of clientSQL must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

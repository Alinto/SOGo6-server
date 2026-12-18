from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.utils.db.Condition import AndCondition, EqualCondition, IsNullCondition

if TYPE_CHECKING:
    from app.manager.db.ClientSQL import ClientSQL
    from app.utils.db.Condition import Condition
    from app.utils.db.Table import Column, Table


class RowCounter:
    """Increments the counter of a row, as the ctag of a calendar or of an address book."""

    @staticmethod
    def increment(  # pylint: disable=too-many-arguments
        db: ClientSQL, table: Table, key_column: Column, key: str, counter_column: Column, updated_column: Column
    ) -> None:
        """Increment the counter of the row of a key, with its date of update only. The counter is read, then written
        incremented on condition that it did not change: the SQL builder cannot write counter = counter + 1. When the
        condition fails, another write incremented it in between: the counter changed either way, and two writes never
        give the same value. Nothing for a key without row."""
        rows: list[tuple] = list(
            db.select_from_table(
                table=table, columns=[counter_column], condition=EqualCondition(key_column.name, key), limit=1
            )
        )
        if not rows:
            return
        counter: int | None = rows[0][0]
        unchanged: Condition = (
            IsNullCondition(counter_column.name) if counter is None else EqualCondition(counter_column.name, counter)
        )
        db.update_in_table(
            table_name=table.name,
            column_tuple=(counter_column.name, updated_column.name),
            values_list=[(counter or 0) + 1, datetime.now(timezone.utc)],
            condition=AndCondition(EqualCondition(key_column.name, key), unchanged),
        )

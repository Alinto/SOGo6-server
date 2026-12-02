"""
The sogo6_mail_keys table is created at startup on an existing database.
"""
from unittest.mock import MagicMock

from app.config.db.tables import ALL_TABLES, TABLE_MAIL_KEYS, TABLES_CREATED_IF_MISSING
from app.module import ModuleInitSogo as init_module


def _db_with_tables(missing: set[str]) -> MagicMock:
    db = MagicMock()
    def table_info(name):
        if name in missing:
            return None
        table = next(t for t in ALL_TABLES if t.name == name)
        return {c.name: next(iter(c.data_type_check)) for c in table.columns}
    db.get_table_info.side_effect = table_info
    db.create_several_table.side_effect = lambda tables: missing.difference_update(t.name for t in tables)
    return db


def _run(monkeypatch, db) -> init_module.ModuleInitSogo:
    monkeypatch.setattr(init_module, "get_sogo6_database", lambda _settings: db)
    config = MagicMock()
    config.return_value.get_version.return_value = init_module.__version__
    monkeypatch.setattr(init_module, "ModuleAdminConfig", config)
    module = init_module.ModuleInitSogo(MagicMock())
    module.check_sogo_database()
    return module


def test_mail_keys_table_is_created_if_missing(monkeypatch):
    assert TABLE_MAIL_KEYS in TABLES_CREATED_IF_MISSING
    db = _db_with_tables({TABLE_MAIL_KEYS.name})
    module = _run(monkeypatch, db)
    assert module.errors == []
    assert module.first_init is False
    db.create_several_table.assert_called_once_with([TABLE_MAIL_KEYS])


def test_other_missing_table_is_still_an_error(monkeypatch):
    other = next(t for t in ALL_TABLES if t not in TABLES_CREATED_IF_MISSING and t.name != ALL_TABLES[0].name)
    db = _db_with_tables({other.name})
    module = _run(monkeypatch, db)
    assert any(other.name in e for e in module.errors)
    db.create_several_table.assert_not_called()


def test_nothing_created_when_all_tables_exist(monkeypatch):
    db = _db_with_tables(set())
    module = _run(monkeypatch, db)
    assert module.errors == [] and module.first_init is False
    db.create_several_table.assert_not_called()

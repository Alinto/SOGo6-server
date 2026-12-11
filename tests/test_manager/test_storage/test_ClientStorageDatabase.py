"""Unit tests for ClientStorageDatabase (managed media references over DbFileStorage).

The adapter builds its DbFileStorage internally, so the tests patch it with a mock and assert
delegation. They also cover the two connection modes: a provided (shared) db is reused and never
closed; without one, each operation opens and closes its own connection.
"""
from unittest.mock import MagicMock, patch

import pytest

from app.manager.storage.ClientStorage import ClientStorage
from app.manager.storage.ClientStorageDatabase import ClientStorageDatabase
from app.manager.storage.StorageSource import StorageSource
from app.utils import errors as err
from app.utils.exceptions import RequestException

_MOD = "app.manager.storage.ClientStorageDatabase"
_PREFIX = ClientStorage.REFERENCE_PREFIX


def _shared(storage, source=StorageSource.CONTACT):
    """Adapter reusing a provided (shared) connection; its internal DbFileStorage is `storage`."""
    return ClientStorageDatabase(MagicMock(), source, db=MagicMock())


def test_save_writes_and_returns_managed_reference():
    storage = MagicMock()
    with patch(f"{_MOD}.DbFileStorage", return_value=storage):
        ref = _shared(storage).save(b"\xff\xd8\xff", "image/jpeg")
    assert ClientStorage.is_reference(ref)
    key, data, content_type, source = storage.write.call_args.args
    assert ref == f"{_PREFIX}{key}"
    assert data == b"\xff\xd8\xff" and content_type == "image/jpeg"
    assert source == StorageSource.CONTACT


def test_save_refuses_a_type_not_allowed():
    storage = MagicMock()
    with patch(f"{_MOD}.DbFileStorage", return_value=storage):
        adapter = ClientStorageDatabase(
            MagicMock(), StorageSource.CONTACT, db=MagicMock(), allowed_types=frozenset({"image/png"}),
        )
        with pytest.raises(RequestException) as exc:
            adapter.save(b"<html>", "text/html")
    assert exc.value.error == err.ERROR_FILE_TYPE_NOT_ALLOWED
    storage.write.assert_not_called()


def test_load_reads_by_key():
    storage = MagicMock()
    storage.read.return_value = (b"png", "image/png")
    with patch(f"{_MOD}.DbFileStorage", return_value=storage):
        result = _shared(storage).load(f"{_PREFIX}abc")
    assert result == (b"png", "image/png")
    assert storage.read.call_args.args == ("abc", StorageSource.CONTACT)


def test_load_ignores_plain_uri():
    storage = MagicMock()
    with patch(f"{_MOD}.DbFileStorage", return_value=storage):
        assert _shared(storage).load("https://example.com/p.jpg") is None
    storage.read.assert_not_called()


def test_matches_delegates_to_storage_is_equal():
    storage = MagicMock()
    storage.is_equal.return_value = True
    with patch(f"{_MOD}.DbFileStorage", return_value=storage):
        assert _shared(storage).matches(f"{_PREFIX}abc", b"png") is True
    assert storage.is_equal.call_args.args == ("abc", b"png", StorageSource.CONTACT)


def test_matches_false_on_plain_uri():
    storage = MagicMock()
    with patch(f"{_MOD}.DbFileStorage", return_value=storage):
        assert _shared(storage).matches("https://example.com/p.jpg", b"png") is False
    storage.is_equal.assert_not_called()


def test_delete_targets_the_key():
    storage = MagicMock()
    with patch(f"{_MOD}.DbFileStorage", return_value=storage):
        _shared(storage).delete(f"{_PREFIX}abc")
    assert storage.delete.call_args.args == ("abc", StorageSource.CONTACT)


def test_purge_older_than_delegates_with_source():
    storage = MagicMock()
    storage.purge_older_than.return_value = 4
    with patch(f"{_MOD}.DbFileStorage", return_value=storage):
        removed = _shared(storage, StorageSource.AGENT).purge_older_than(3600)
    assert removed == 4
    assert storage.purge_older_than.call_args.args == (3600, StorageSource.AGENT)


# ========== Connection modes ==========

def test_shared_db_is_reused_and_never_closed():
    storage = MagicMock()
    db = MagicMock()
    with patch(f"{_MOD}.DbFileStorage", return_value=storage) as build_storage, \
         patch(f"{_MOD}.import_and_instantiate_manager") as connect:
        ClientStorageDatabase(MagicMock(), StorageSource.CONTACT, db=db).delete(f"{_PREFIX}abc")
    connect.assert_not_called()        # no new connection opened
    db.close.assert_not_called()       # the owner closes it, not the adapter
    assert build_storage.call_args.args == (db,)


# The setting is stored in lower case, whatever the case of the environment variable
@pytest.mark.parametrize("db_type, client", [("postgresql", "ClientPostgreSQL"), ("mysql", "ClientMySQL")])
def test_without_db_each_operation_opens_and_closes_its_own_connection(db_type, client):
    storage = MagicMock()
    storage.read.return_value = (b"png", "image/png")
    opened = MagicMock()
    with patch(f"{_MOD}.DbFileStorage", return_value=storage), \
         patch(f"{_MOD}.import_and_instantiate_manager", return_value=opened) as connect:
        adapter = ClientStorageDatabase(MagicMock(SOGO_P_DB_TYPE=db_type), StorageSource.AGENT)  # db=None
        result = adapter.load(f"{_PREFIX}abc")
    assert result == (b"png", "image/png")
    connect.assert_called_once()
    assert connect.call_args.kwargs["module_and_class_name"] == client
    opened.connect.assert_called_once()
    opened.close.assert_called_once()

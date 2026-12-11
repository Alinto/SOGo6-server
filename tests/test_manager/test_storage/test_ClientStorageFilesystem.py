"""Unit tests for ClientStorageFilesystem (managed media references over FilesystemFileStorage).

The adapter builds its FilesystemFileStorage from SOGO_P_STORAGE_PATH; the tests patch it with a mock and assert
delegation, then build the adapter as its consumers do, from SOGO_P_STORAGE_TYPE.
"""

from unittest.mock import MagicMock, patch

import pytest

from app.manager.storage.ClientStorage import ClientStorage
from app.manager.storage.ClientStorageFilesystem import ClientStorageFilesystem
from app.manager.storage.StorageSource import StorageSource
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.module.importManager import import_and_instantiate_manager

_MOD = "app.manager.storage.ClientStorageFilesystem"
_PREFIX = ClientStorage.REFERENCE_PREFIX


def _adapter(storage, source=StorageSource.CONTACT):
    with patch(f"{_MOD}.FilesystemFileStorage", return_value=storage) as built:
        adapter = ClientStorageFilesystem(MagicMock(SOGO_P_STORAGE_PATH="/srv/sogo/files"), source)
    assert built.call_args.args == ("/srv/sogo/files",)
    return adapter


def test_save_writes_and_returns_managed_reference():
    storage = MagicMock()
    ref = _adapter(storage).save(b"\xff\xd8\xff", "image/jpeg")
    assert ClientStorage.is_reference(ref)
    key, data, content_type, source = storage.write.call_args.args
    assert ref == f"{_PREFIX}{key}"
    assert data == b"\xff\xd8\xff" and content_type == "image/jpeg"
    assert source == StorageSource.CONTACT


def test_save_refuses_a_type_not_allowed():
    storage = MagicMock()
    with patch(f"{_MOD}.FilesystemFileStorage", return_value=storage):
        adapter = ClientStorageFilesystem(
            MagicMock(SOGO_P_STORAGE_PATH="/srv/sogo/files"),
            StorageSource.CONTACT,
            allowed_types=frozenset({"image/png"}),
        )
    with pytest.raises(RequestException) as exc:
        adapter.save(b"<html>", "text/html")
    assert exc.value.error == err.ERROR_FILE_TYPE_NOT_ALLOWED
    storage.write.assert_not_called()


def test_load_reads_by_key():
    storage = MagicMock()
    storage.read.return_value = (b"png", "image/png")
    assert _adapter(storage).load(f"{_PREFIX}abc") == (b"png", "image/png")
    assert storage.read.call_args.args == ("abc", StorageSource.CONTACT)


def test_load_ignores_plain_uri():
    storage = MagicMock()
    assert _adapter(storage).load("https://example.com/p.jpg") is None
    storage.read.assert_not_called()


def test_matches_delegates_to_storage_is_equal():
    storage = MagicMock()
    storage.is_equal.return_value = True
    assert _adapter(storage).matches(f"{_PREFIX}abc", b"png") is True
    assert storage.is_equal.call_args.args == ("abc", b"png", StorageSource.CONTACT)
    assert _adapter(storage).matches("https://example.com/p.jpg", b"png") is False


def test_delete_by_key():
    storage = MagicMock()
    adapter = _adapter(storage)
    adapter.delete(f"{_PREFIX}abc")
    adapter.delete("https://example.com/p.jpg")
    assert storage.delete.call_args_list[0].args == ("abc", StorageSource.CONTACT)
    assert storage.delete.call_count == 1


def test_purge_orphans_lists_the_references_of_the_source():
    storage = MagicMock()
    storage.all_keys.return_value = {"kept", "orphan"}
    assert _adapter(storage, StorageSource.AGENT).purge_orphans({f"{_PREFIX}kept"}) == 1
    assert storage.all_keys.call_args.args == (StorageSource.AGENT,)
    assert storage.delete.call_args.args == ("orphan", StorageSource.AGENT)


def test_purge_older_than_delegates():
    storage = MagicMock()
    storage.purge_older_than.return_value = 2
    assert _adapter(storage, StorageSource.AGENT).purge_older_than(60) == 2
    assert storage.purge_older_than.call_args.args == (60, StorageSource.AGENT)


def test_disk_failure_raised_as_unknown_error():
    storage = MagicMock()
    storage.write.side_effect = OSError("No space left on device")
    storage.read.side_effect = PermissionError("Permission denied")
    adapter = _adapter(storage)
    for operation in (lambda: adapter.save(b"png", "image/png"), lambda: adapter.load(f"{_PREFIX}abc")):
        with pytest.raises(RequestException) as ex:
            operation()
        assert ex.value.error == err.ERROR_UNKOWN


def test_built_from_the_storage_type(tmp_path):
    process_setting = MagicMock(SOGO_P_STORAGE_TYPE="filesystem", SOGO_P_STORAGE_PATH=str(tmp_path))
    store = import_and_instantiate_manager(
        module_path="app.manager.storage",
        module_and_class_name=f"ClientStorage{process_setting.SOGO_P_STORAGE_TYPE.capitalize()}",
        module_args={"process_setting": process_setting, "source": StorageSource.CONTACT, "db": MagicMock()},
    )
    ref = store.save(b"png", "image/png")
    assert store.load(ref) == (b"png", "image/png")

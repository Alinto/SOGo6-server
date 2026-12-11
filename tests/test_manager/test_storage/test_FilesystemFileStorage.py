"""Unit tests for FilesystemFileStorage (binary blob store over a directory), on a temporary directory."""

import os
import time
from unittest.mock import MagicMock, patch

import pytest

from app.manager.storage.FilesystemFileStorage import FilesystemFileStorage
from app.utils.exceptions import AggravatedException, BugException

KEY = "0b6f1c1e-6a4e-4f7e-9d43-2c1a7f0e5b11"


@pytest.fixture
def storage(tmp_path):
    return FilesystemFileStorage(str(tmp_path))


def _files(root):
    return sorted(
        os.path.relpath(os.path.join(folder, name), root) for folder, _, names in os.walk(root) for name in names
    )


def _key_folder(root, source):
    """Create the folder of KEY as the storage does, under a source folder private to the user."""
    (root / source).mkdir(mode=0o700)
    folder = root / source / KEY[:2]
    folder.mkdir()
    return folder


def test_write_then_read(storage):
    storage.write(KEY, b"\xff\xd8\xff", "image/jpeg", "contact")
    assert storage.read(KEY, "contact") == (b"\xff\xd8\xff", "image/jpeg")


def test_read_returns_none_when_absent(storage):
    assert storage.read(KEY, "contact") is None


def test_read_is_scoped_by_source(storage):
    storage.write(KEY, b"png", "image/png", "contact")
    assert storage.read(KEY, "agent") is None


def test_is_equal_compares_the_content(storage):
    storage.write(KEY, b"png", "image/png", "contact")
    assert storage.is_equal(KEY, b"png", "contact") is True
    assert storage.is_equal(KEY, b"other", "contact") is False
    assert storage.is_equal("missing", b"png", "contact") is False


def test_delete(storage):
    storage.write(KEY, b"png", "image/png", "contact")
    storage.delete(KEY, "contact")
    assert storage.read(KEY, "contact") is None
    storage.delete(KEY, "contact")


def test_all_keys_returns_the_keys_of_the_source(storage):
    storage.write("k1", b"a", "text/plain", "contact")
    storage.write("k2", b"b", "text/plain", "agent")
    assert storage.all_keys("contact") == {"k1"}
    assert storage.all_keys("calendar") == set()


def test_purge_older_than_deletes_by_source_and_age(storage):
    storage.write("k1", b"a", "text/plain", "agent")
    storage.write("k2", b"b", "text/plain", "contact")
    assert storage.purge_older_than(3600, "agent") == 0
    assert storage.purge_older_than(0, "agent") == 1
    assert storage.read("k1", "agent") is None
    assert storage.read("k2", "contact") == (b"b", "text/plain")


def test_files_readable_by_their_owner_only(storage, tmp_path):
    storage.write(KEY, b"png", "image/png", "contact")
    for name in _files(tmp_path):
        assert os.stat(tmp_path / name).st_mode & 0o077 == 0


def test_no_temporary_file_left(storage, tmp_path):
    storage.write(KEY, b"png", "image/png", "contact")
    assert _files(tmp_path) == [f"contact/0b/{KEY}", f"contact/0b/{KEY}.json"]


def test_blob_without_metadata_is_absent(storage, tmp_path):
    (_key_folder(tmp_path, "contact") / KEY).write_bytes(b"half")
    assert storage.read(KEY, "contact") is None
    assert storage.all_keys("contact") == set()


def test_failed_write_leaves_no_temporary_file(storage, tmp_path):
    with patch("app.manager.storage.FilesystemFileStorage.os.replace", side_effect=OSError("No space left on device")):
        with pytest.raises(OSError):
            storage.write(KEY, b"png", "image/png", "contact")
    assert _files(tmp_path) == []


def test_purge_older_than_deletes_the_leftovers_of_an_interrupted_write(storage, tmp_path):
    folder = _key_folder(tmp_path, "agent")
    for name in (".tmp-old", KEY, ".tmp-new"):
        (folder / name).write_bytes(b"half")
    two_hours_ago = time.time() - 7200
    for name in (".tmp-old", KEY):
        os.utime(folder / name, (two_hours_ago, two_hours_ago))
    assert storage.purge_older_than(3600, "agent") == 0
    assert _files(tmp_path) == ["agent/0b/.tmp-new"]


def test_purge_ignores_a_file_renamed_meanwhile(storage, tmp_path):
    folder = _key_folder(tmp_path, "agent")
    renamed = MagicMock(path=str(folder / ".tmp-x"))
    renamed.name = ".tmp-x"
    renamed.stat.side_effect = FileNotFoundError
    scandir = os.scandir
    with patch(
        "app.manager.storage.FilesystemFileStorage.os.scandir",
        side_effect=lambda path: [renamed] if path == str(folder) else scandir(path),
    ):
        assert storage.purge_older_than(0, "agent") == 0


@pytest.mark.parametrize("key", ["../evil", "a/b", "", "..", "k.json", "x" * 65])
def test_unsafe_key(storage, tmp_path, key):
    with pytest.raises(BugException):
        storage.write(key, b"x", "text/plain", "contact")
    assert storage.read(key, "contact") is None
    assert storage.is_equal(key, b"x", "contact") is False
    storage.delete(key, "contact")
    assert _files(tmp_path) == []


def test_unsafe_source(storage, tmp_path):
    with pytest.raises(BugException):
        storage.write(KEY, b"x", "text/plain", "../contact")
    assert storage.all_keys("..") == set()
    assert _files(tmp_path) == []


def test_root_must_be_an_existing_directory(tmp_path):
    (tmp_path / "file").write_bytes(b"")
    for root in (str(tmp_path / "missing"), str(tmp_path / "file"), "relative/folder", ""):
        with pytest.raises(AggravatedException):
            FilesystemFileStorage(root)


def test_source_folder_must_not_be_a_link(storage, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    (tmp_path / "contact").symlink_to(elsewhere)
    with pytest.raises(AggravatedException):
        storage.write(KEY, b"png", "image/png", "contact")
    with pytest.raises(AggravatedException):
        storage.read(KEY, "contact")
    assert os.listdir(elsewhere) == []


def test_source_folder_must_be_closed_to_the_others(storage, tmp_path):
    (tmp_path / "contact").mkdir()
    os.chmod(tmp_path / "contact", 0o755)
    with pytest.raises(AggravatedException):
        storage.write(KEY, b"png", "image/png", "contact")
    with pytest.raises(AggravatedException):
        storage.all_keys("contact")
    with pytest.raises(AggravatedException):
        storage.purge_older_than(0, "contact")
    assert _files(tmp_path) == []


def test_source_folder_must_belong_to_the_user(storage):
    storage.write(KEY, b"png", "image/png", "contact")
    with patch("app.manager.storage.FilesystemFileStorage.os.getuid", return_value=os.getuid() + 1):
        with pytest.raises(AggravatedException):
            storage.read(KEY, "contact")
        with pytest.raises(AggravatedException):
            storage.delete(KEY, "contact")
    assert storage.read(KEY, "contact") == (b"png", "image/png")

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import suppress
from datetime import datetime, timedelta, timezone

from app.utils.exceptions import AggravatedException, BugException

# A key or a source is one segment of a path: letters, digits, "_" and "-", never "." nor "/"
_SEGMENT: re.Pattern[str] = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_METADATA_SUFFIX: str = ".json"
_TEMPORARY_PREFIX: str = ".tmp-"


class FilesystemFileStorage:
    """Generic binary blob store in a folder (key -> raw bytes + MIME), the counterpart of DbFileStorage on a volume.

    A blob is the file <root>/<source>/<two first characters of its key>/<key>, beside <key>.json holding its MIME
    type, content hash and date of creation. Each file is written to a temporary file then renamed, the metadata
    last: a blob without metadata was not written whole and reads as absent. The root must already exist, so that
    a volume that is not mounted is refused instead of being replaced by a folder of the container, whose files
    the other instances would not see. The root may be open to every account (/tmp): each folder of a source must
    be private to the user of the process. Knows nothing about its callers.
    """

    def __init__(self, root: str) -> None:
        if not os.path.isabs(root) or not os.path.isdir(root):
            raise AggravatedException(f"File storage folder missing or not absolute: {root!r}")
        self._root: str = root

    @staticmethod
    def _hash(data: bytes) -> str:
        """Return the sha256 hex digest used to compare payloads without loading them."""
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def _is_segment(value: str) -> bool:
        """Return whether a key or a source can name a file or a folder without leaving its parent."""
        return _SEGMENT.fullmatch(value) is not None

    def write(self, key: str, data: bytes, content_type: str, source: str) -> None:
        """Persist a binary payload under a (fresh) key, with its owner source, MIME type and content hash.

        :raises BugException: for a key or a source that is not one segment of a path
        """
        if not self._is_segment(key) or not self._is_segment(source):
            raise BugException(f"Unsafe file storage key or source: {key!r}, {source!r}")
        os.makedirs(os.path.join(self._root, source), mode=0o700, exist_ok=True)
        self._source_folder(source)
        folder: str = self._folder(key, source)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        metadata: dict[str, str] = {
            "content_type": content_type,
            "content_hash": self._hash(data),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._write_file(path=os.path.join(folder, key), data=data)
        self._write_file(path=os.path.join(folder, key + _METADATA_SUFFIX), data=json.dumps(metadata).encode())

    @staticmethod
    def _write_file(path: str, data: bytes) -> None:
        """Write a file whole or not at all: a temporary file of its folder, readable by its owner only, synced to
        the disk then renamed over the path."""
        descriptor: int
        temporary: str
        descriptor, temporary = tempfile.mkstemp(dir=os.path.dirname(path), prefix=_TEMPORARY_PREFIX)
        try:
            with os.fdopen(descriptor, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(temporary)

    def is_equal(self, key: str, data: bytes, source: str) -> bool:
        """Return True when the payload stored under (key, source) has the same content as data, from the hash of
        its metadata: the blob itself is never read. False when the key is absent."""
        metadata: dict[str, str] | None = self._metadata(key, source)
        return metadata is not None and metadata["content_hash"] == self._hash(data)

    def read(self, key: str, source: str) -> tuple[bytes, str] | None:
        """Return the (bytes, content_type) stored under (key, source), or None when absent."""
        metadata: dict[str, str] | None = self._metadata(key, source)
        if metadata is None:
            return None
        try:
            with open(os.path.join(self._folder(key, source), key), "rb") as file:
                data: bytes = file.read()
        except FileNotFoundError:
            return None
        return data, metadata["content_type"]

    def delete(self, key: str, source: str) -> None:
        """Remove the payload stored under (key, source), its metadata first (no-op when absent)."""
        if not self._is_segment(key) or not self._is_segment(source) or self._source_folder(source) is None:
            return
        folder: str = self._folder(key, source)
        for name in (key + _METADATA_SUFFIX, key):
            with suppress(FileNotFoundError):
                os.unlink(os.path.join(folder, name))

    def all_keys(self, source: str) -> set[str]:
        """Return every key stored under `source` (used to detect blobs no owner references any more)."""
        keys: set[str] = set()
        source_folder: str | None = self._source_folder(source) if self._is_segment(source) else None
        if source_folder is None:
            return keys
        for folder in os.scandir(source_folder):
            if folder.is_dir():
                keys.update(
                    name.removesuffix(_METADATA_SUFFIX)
                    for name in os.listdir(folder.path)
                    if name.endswith(_METADATA_SUFFIX)
                )
        return keys

    def purge_older_than(self, max_age_seconds: int, source: str) -> int:
        """Delete `source` blobs older than `max_age_seconds` (by their date of creation), and the files of a write
        interrupted before it (see _purge_leftovers); return how many blobs were removed."""
        cutoff: datetime = datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)
        removed: int = 0
        for key in self.all_keys(source):
            metadata: dict[str, str] | None = self._metadata(key, source)
            if metadata is not None and datetime.fromisoformat(metadata["created_at"]) <= cutoff:
                self.delete(key, source)
                removed += 1
        self._purge_leftovers(source=source, cutoff=cutoff)
        return removed

    def _purge_leftovers(self, source: str, cutoff: datetime) -> None:
        """Delete the files a write interrupted (a worker killed...) left in the folders of `source`, last modified
        before cutoff: its temporary files, and a blob whose metadata was never written. A write in progress is
        younger than cutoff."""
        source_folder: str | None = self._source_folder(source) if self._is_segment(source) else None
        if source_folder is None:
            return
        for folder in os.scandir(source_folder):
            if not folder.is_dir():
                continue
            for entry in os.scandir(folder.path):
                leftover: bool = entry.name.startswith(_TEMPORARY_PREFIX) or (
                    not entry.name.endswith(_METADATA_SUFFIX) and not os.path.exists(entry.path + _METADATA_SUFFIX)
                )
                if not leftover:
                    continue
                # A write in progress renames its temporary file at any time
                with suppress(FileNotFoundError):
                    if entry.stat().st_mtime <= cutoff.timestamp():
                        os.unlink(entry.path)

    def _source_folder(self, source: str) -> str | None:
        """Return the folder of `source`, or None when it does not exist yet.

        Another account of the host could have created it first, or a link to a folder of its own, to read, remove
        or replace the files: the folder must be private to the user of the process, as the storage creates it.

        :raises AggravatedException: for a link, a folder of another user or one open to its group or the others
        """
        path: str = os.path.join(self._root, source)
        try:
            status: os.stat_result = os.lstat(path)
        except FileNotFoundError:
            return None
        if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.getuid() or status.st_mode & 0o077:
            raise AggravatedException(f"File storage folder not private to the user of the process: {path!r}")
        return path

    def _folder(self, key: str, source: str) -> str:
        """Return the folder of a blob: the one of its source, then the two first characters of its key."""
        return os.path.join(self._root, source, key[:2])

    def _metadata(self, key: str, source: str) -> dict[str, str] | None:
        """Return the metadata of the blob stored under (key, source), or None when absent or unsafe."""
        if not self._is_segment(key) or not self._is_segment(source) or self._source_folder(source) is None:
            return None
        try:
            with open(os.path.join(self._folder(key, source), key + _METADATA_SUFFIX), "rb") as file:
                metadata: dict[str, str] = json.load(file)
        except FileNotFoundError:
            return None
        return metadata

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.media.MediaType import MediaType
from app.utils.uri.DataUri import DataUri

if TYPE_CHECKING:
    from app.manager.storage.StorageSource import StorageSource


class ClientStorage(ABC):
    """Swappable store for inline binary files, kept behind opaque sogo:file:<key> references.

    The shared list-level policy (save_all/load_all/purge_orphans) offloads inline data URIs,
    deduplicates by content and reclaims orphans; subclasses implement the per-item primitives
    (_write/load/matches/delete) over a concrete backend (database or folder now, WebDAV later).
    Each instance is scoped to one owner source so co-located uses of the same store stay isolated,
    and stores only the media types its owner allows (every type when allowed_types is None).
    """

    REFERENCE_PREFIX: str = "sogo:file:"
    # Type stored for an inline payload whose bytes tell none, never the type the client declared
    UNKNOWN_CONTENT_TYPE: str = "application/octet-stream"

    def __init__(self, source: StorageSource, allowed_types: frozenset[str] | None = None) -> None:
        self._source: StorageSource = source
        self._allowed_types: frozenset[str] | None = allowed_types

    @staticmethod
    def is_reference(value: str) -> bool:
        """Return True when value is a managed reference rather than an external URI."""
        return value.startswith(ClientStorage.REFERENCE_PREFIX)

    @classmethod
    def make_reference(cls, key: str) -> str:
        """Return the managed reference of a key of the store."""
        return f"{cls.REFERENCE_PREFIX}{key}"

    @classmethod
    def reference_key(cls, ref: str) -> str:
        """Return the key of the store a managed reference names."""
        return ref[len(cls.REFERENCE_PREFIX):]

    def save_all(self, previous: list[str], incoming: list[str], max_size_bytes: int) -> list[str]:
        """Validate and offload a list of file values, returning their stored form.

        Each inline payload is saved under its sniffed type, never the caller-declared one, so a
        polyglot cannot be echoed back with an executable content type. An unchanged payload (matched
        by content) reuses its reference, an http(s) URI passes through. Nothing is deleted here:
        dropped references become orphans for purge_orphans, so save_all never mutates the store
        before the owning row is committed. A payload whose bytes tell no type is UNKNOWN_CONTENT_TYPE.

        :raises RequestException: ERROR_FILE_TOO_LARGE / ERROR_FILE_TYPE_NOT_ALLOWED.
        """
        decoded: dict[int, tuple[bytes, str]] = self._decode_inline(incoming, max_size_bytes)
        own_references: list[str] = [value for value in previous if self.is_reference(value)]
        reused: set[str] = set()
        stored: list[str] = []
        for index, value in enumerate(incoming):
            if self.is_reference(value):
                if value in own_references:
                    stored.append(value)
                    reused.add(value)
                continue
            if index not in decoded:
                stored.append(value)  # validated http(s) URI, kept as-is
                continue
            data, content_type = decoded[index]
            match: str | None = next(
                (ref for ref in own_references if ref not in reused and self.matches(ref, data)), None,
            )
            if match is not None:
                stored.append(match)
                reused.add(match)
            else:
                stored.append(self.save(data, content_type))
        return stored

    def _decode_inline(self, values: list[str], max_size_bytes: int) -> dict[int, tuple[bytes, str]]:
        """Decode and check each inline payload once (size + sniffed type), keyed by its index.

        References are skipped; any non-data value must be an http(s) URI - a malformed data URI or a
        non-http scheme (javascript:, data:text/html) is rejected so it can never be stored and echoed.
        """
        decoded: dict[int, tuple[bytes, str]] = {}
        for index, value in enumerate(values):
            if ClientStorage.is_reference(value):
                continue
            parsed: tuple[str, bytes] | None = DataUri.parse(value)
            if parsed is None:
                if not value.startswith(("http://", "https://")):
                    raise RequestException(error=err.ERROR_FILE_TYPE_NOT_ALLOWED)
                continue  # external http(s) URI, kept as-is
            data: bytes = parsed[1]
            if len(data) > max_size_bytes:
                raise RequestException(error=err.ERROR_FILE_TOO_LARGE)
            content_type: str = MediaType.get_content_type(data) or self.UNKNOWN_CONTENT_TYPE
            self._check_type(content_type)
            decoded[index] = (data, content_type)
        return decoded

    def load_all(self, values: list[str]) -> list[str]:
        """Turn managed references back into inline data URIs; pass URIs through.

        Outbound counterpart of save_all. A reference whose payload no longer loads (its blob was
        purged) is dropped rather than leaked.
        """
        loaded: list[str] = []
        for value in values:
            if not self.is_reference(value):
                loaded.append(value)
                continue
            payload: tuple[bytes, str] | None = self.load(value)
            if payload is not None:
                data, content_type = payload
                loaded.append(DataUri.build(content_type, data))
        return loaded

    def purge_orphans(self, referenced: set[str]) -> int:
        """Delete every stored payload whose reference is not in `referenced`; returns the count removed."""
        orphans: set[str] = self._all_references() - referenced
        for reference in orphans:
            self.delete(reference)
        return len(orphans)

    def save_text(self, text: str, content_type: str, encoding: str = "utf-8") -> str:
        """Encode text and store it, returning its managed reference.

        Writer pair of ``load_text``: callers offload a text document (an upload read back later by a
        worker job) without dealing with bytes themselves. The upload's tolerant decoding happens once,
        at the API read; everything stored here is written with a known ``encoding`` (utf-8 by default).
        """
        return self.save(text.encode(encoding), content_type)

    def load_text(self, ref: str, encoding: str = "utf-8") -> str:
        """Load a stored blob and decode it as text. Reader pair of ``save_text``.

        No charset guessing: the blob was written with a known encoding (``save_text``, utf-8 by default).

        :raises FileNotFoundError: the reference no longer resolves (blob purged or expired).
        """
        loaded: tuple[bytes, str] | None = self.load(ref)
        if loaded is None:
            raise FileNotFoundError(f"Blob missing or expired: {ref!r}")
        return loaded[0].decode(encoding)

    @abstractmethod
    def purge_older_than(self, max_age_seconds: int) -> int:
        """Delete this owner's blobs older than `max_age_seconds`; returns the count removed."""

    def save(self, data: bytes, content_type: str) -> str:
        """Persist a binary payload and return its managed reference.

        :raises RequestException: ERROR_FILE_TYPE_NOT_ALLOWED for a type the owner does not allow.
        """
        self._check_type(content_type)
        return self._write(data, content_type)

    def _check_type(self, content_type: str) -> None:
        """Refuse a media type missing from allowed_types, when the owner gave the list."""
        if self._allowed_types is not None and content_type not in self._allowed_types:
            raise RequestException(error=err.ERROR_FILE_TYPE_NOT_ALLOWED)

    @abstractmethod
    def _write(self, data: bytes, content_type: str) -> str:
        """Persist a binary payload whose type was checked and return its managed reference."""

    @abstractmethod
    def load(self, ref: str) -> tuple[bytes, str] | None:
        """Return the (bytes, content_type) behind a reference, or None when absent."""

    @abstractmethod
    def matches(self, ref: str, data: bytes) -> bool:
        """Return True when the payload behind a reference has the same content as data.

        Lets a caller detect an unchanged payload without loading it; a backend answers from a
        stored hash (database) or an entity tag (WebDAV) rather than fetching the bytes.
        """

    @abstractmethod
    def delete(self, ref: str) -> None:
        """Remove the payload behind a reference (no-op when absent)."""

    @abstractmethod
    def _all_references(self) -> set[str]:
        """Every reference currently stored (backend enumeration used by the orphan purge)."""

from __future__ import annotations

from typing import Callable, TypeVar, TYPE_CHECKING

from app.manager.storage.ClientStorage import ClientStorage
from app.manager.storage.FilesystemFileStorage import FilesystemFileStorage
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger
from app.utils.maths.sogo_hash import generate_uuid

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.db.ClientSQL import ClientSQL
    from app.manager.storage.StorageSource import StorageSource

T = TypeVar("T")


class ClientStorageFilesystem(ClientStorage):
    """ClientStorage backed by the folder of SOGO_P_STORAGE_PATH (FilesystemFileStorage), scoped to one owner source.

    Every instance serving the same users must see the same folder: on several hosts or pods, a volume shared in
    read and write (NFS...) mounted at this path by each of them (API, DAV, agent). ``db`` is accepted as for
    ClientStorageDatabase, whose callers give their connection, and not used.
    """

    def __init__(  # pylint: disable=unused-argument
        self,
        process_setting: ProcessSetting,
        source: StorageSource,
        db: ClientSQL | None = None,
        allowed_types: frozenset[str] | None = None,
    ) -> None:
        super().__init__(source, allowed_types)
        self._storage: FilesystemFileStorage = FilesystemFileStorage(process_setting.SOGO_P_STORAGE_PATH)

    def _write(self, data: bytes, content_type: str) -> str:
        key: str = generate_uuid()
        self._run(lambda storage: storage.write(key, data, content_type, self._source))
        return self._make_reference(key)

    def load(self, ref: str) -> tuple[bytes, str] | None:
        if not self.is_reference(ref):
            return None
        return self._run(lambda storage: storage.read(self._reference_key(ref), self._source))

    def matches(self, ref: str, data: bytes) -> bool:
        return self.is_reference(ref) and self._run(
            lambda storage: storage.is_equal(self._reference_key(ref), data, self._source)
        )

    def delete(self, ref: str) -> None:
        if self.is_reference(ref):
            self._run(lambda storage: storage.delete(self._reference_key(ref), self._source))

    def _all_references(self) -> set[str]:
        keys: set[str] = self._run(lambda storage: storage.all_keys(self._source))
        return {self._make_reference(key) for key in keys}

    def purge_older_than(self, max_age_seconds: int) -> int:
        return self._run(lambda storage: storage.purge_older_than(max_age_seconds, self._source))

    def _run(self, op: Callable[[FilesystemFileStorage], T]) -> T:
        """Run op on the folder store; a failure of the disk or of the volume (full, refused, not mounted...) is
        logged, then raised as an unknown error.

        :raises RequestException: ERROR_UNKOWN when the folder cannot be read or written
        """
        try:
            return op(self._storage)
        except OSError as exc:
            logger.error("File storage of %s failed: %s", self._source, exc)
            raise RequestException(error=err.ERROR_UNKOWN) from exc

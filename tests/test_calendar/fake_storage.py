"""In-memory file storage shared by the tests of the files of the events."""

from app.manager.storage.ClientStorage import ClientStorage
from app.manager.storage.StorageSource import StorageSource


class FakeStorage(ClientStorage):
    """In-memory ClientStorage. ``failing`` makes each write fail, ``failing_delete`` each deletion."""

    def __init__(self):
        super().__init__(StorageSource.CALENDAR)
        self.blobs = {}
        self._counter = 0
        self.failing = False
        self.failing_delete = False

    def _write(self, data, content_type):
        if self.failing:
            raise RuntimeError("disk full")
        self._counter += 1
        key = f"k{self._counter}"
        self.blobs[key] = (data, content_type)
        return self.make_reference(key)

    def load(self, ref):
        return self.blobs.get(self.reference_key(ref)) if self.is_reference(ref) else None

    def matches(self, ref, data):
        payload = self.load(ref)
        return payload is not None and payload[0] == data

    def delete(self, ref):
        if self.failing_delete:
            raise RuntimeError("storage unreachable")
        self.blobs.pop(self.reference_key(ref), None)

    def _all_references(self):
        return {self.make_reference(key) for key in self.blobs}

    def purge_older_than(self, max_age_seconds):
        return 0

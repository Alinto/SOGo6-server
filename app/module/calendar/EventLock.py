from __future__ import annotations
from typing import TYPE_CHECKING

from app.manager.cache.CacheLock import CacheLock

if TYPE_CHECKING:
    from app.manager.cache.ClientRedis import ClientRedis


class EventLock(CacheLock):
    """Lock of an event and of its copies in every calendar, by its UID (see CacheLock): the answers of its attendees,
    written into the copies of the organizer and of the other attendees, and the writes of a DAV client checking the
    entity tag of the object, hold it."""

    _PREFIX: str = "calendar_event_lock:"

    def __init__(self, cache: ClientRedis | None, uid: str) -> None:
        super().__init__(cache=cache, key=EventLock._PREFIX + uid)

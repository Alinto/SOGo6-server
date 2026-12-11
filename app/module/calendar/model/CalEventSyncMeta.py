from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.module.calendar.model.CalEventFile import CalEventFile
    from app.module.calendar.model.CalOrganizer import CalOrganizer


@dataclass
class CalEventSyncMeta:  # pylint: disable=too-many-instance-attributes
    """Lightweight metadata for sync diff - avoids loading full event blobs."""

    db_id: int
    key: str
    uid: str
    recurrence_id: datetime | None
    sequence: int
    updated_at: datetime | None
    object_name: str | None = None
    # Read only when asked for (RepositoryEvent.find_sync_metadata with_files): an import keeps the files of a row
    # it replaces when it has the same organizer
    files: list[CalEventFile] = field(default_factory=list)
    organizer: CalOrganizer | None = None

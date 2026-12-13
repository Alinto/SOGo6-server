from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.module.calendar.imip.ImipFile import ImipFile
    from app.module.calendar.model.CalEventFile import CalEventFile


@dataclass(frozen=True)
class ImipFiles:
    """The files of an event an invitation mail carries, and the ones it only names: beyond the size limit of the
    domain, or no longer stored."""

    attached: list[ImipFile] = field(default_factory=list)
    left_out: list[CalEventFile] = field(default_factory=list)

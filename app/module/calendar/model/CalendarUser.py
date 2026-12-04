from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.auth.User import User

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent


@dataclass
class CalendarUser:
    """Carries both the acting user and the calendar owner for shared calendar operations.

    For personal calendars (no sharing), user and owner are the same object.
    The module uses owner.mail for organizer fields and owner.uid for calendar lookups.
    """

    user: User
    owner: User

    def organizes(self, event: CalEvent) -> bool:
        """True when the owner of the calendar or the acting user is the organizer of the event."""
        return event.is_organized_by(self.owner.mail) or event.is_organized_by(self.user.mail)

    @classmethod
    def for_owner_uid(cls, user_uid: str | None) -> CalendarUser | None:
        """Build a self-acting CalendarUser for a calendar owner uid (acting user == owner).

        Used by the system reminder sweep, which has no request-bound acting user. Returns None
        when user_uid is empty.
        """
        if not user_uid:
            return None
        owner: User = User(uid=user_uid)
        return cls(user=owner, owner=owner)

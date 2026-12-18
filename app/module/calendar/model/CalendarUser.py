from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.auth.User import User
from app.utils.strings import lower_addresses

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
        """True when the owner of the calendar is the organizer of the event (see owner_organizes), or the acting user
        by its own address, whatever its case. A client writes as organizer the address it chose among the ones the
        server announces, aliases included (calendar-user-address-set, RFC 6638 section 2.4.1); the aliases of a
        delegate do not make it the organizer of the objects of the calendar it acts on (RFC 6638 section 3.1)."""
        return self.owner_organizes(event) or event.is_organized_by(self.user.mail)

    def owner_organizes(self, event: CalEvent) -> bool:
        """True when the owner of the calendar is the organizer of the event, by any of its addresses and whatever
        their case. Acting on its own calendar, the user counts its own addresses: the owner may be built from its uid
        alone, without its aliases."""
        if event.organizer is None:
            return False
        addresses: frozenset[str] = lower_addresses(self.owner.mail, *self.owner.extra_mail)
        if self.user.uid == self.owner.uid:
            addresses |= lower_addresses(self.user.mail, *self.user.extra_mail)
        return event.organizer.email.lower() in addresses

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

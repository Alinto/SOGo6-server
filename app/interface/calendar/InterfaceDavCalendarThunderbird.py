from __future__ import annotations

from typing import TYPE_CHECKING

from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent
    from app.module.calendar.model.CalendarUser import CalendarUser


class InterfaceDavCalendarThunderbird(InterfaceDavCalendar):
    """Serves the calendars to Thunderbird."""

    def create_event(self, calendar_name: str, object_name: str, body: str) -> None:
        """Thunderbird moves an event between two calendars of the user by creating it in the new one under the same
        name, with the changes made in moving it and its SEQUENCE kept, then deleting it from the old one
        (CalModifyTransaction). The event found under this name in another local calendar of the user is created as it
        is there, then replaced by the VCALENDAR received, the answers applied since kept (see update_event): its
        changes reach the attendees as by any PUT, with the REQUEST of a new revision, and its deletion from the old
        calendar cancels nothing (see CalendarSources.reaches_copies). The VCALENDAR refused as by a PUT of the object,
        the object created is deleted: the event stays in the calendar it leaves."""
        left: str | None = self._calendar_holding(calendar_name=calendar_name, object_name=object_name)
        if left is None:
            super().create_event(calendar_name=calendar_name, object_name=object_name, body=body)
            return
        with self.lock_event(calendar_name=left, object_name=object_name):
            self.get_event(calendar_name=left, object_name=object_name)
            super().create_event(
                calendar_name=calendar_name,
                object_name=object_name,
                body=self.get_event_ics(calendar_name=left, object_name=object_name),
            )
            # Read for update_event, which replaces an event found in the request
            self.get_event(calendar_name=calendar_name, object_name=object_name)
            try:
                self.update_event(calendar_name=calendar_name, object_name=object_name, body=body, keep_answers=True)
            except RequestException:
                self.delete_event(calendar_name=calendar_name, object_name=object_name, reply=False)
                raise

    def _calendar_holding(self, calendar_name: str, object_name: str) -> str | None:
        """Return the name of another local calendar of the user holding an event of this name, None when none does.
        The mirror of a subscription holds the events of another calendar."""
        key: str = self._require_calendar(calendar_name).require_key
        for calendar in self._owned_calendars or []:
            name: str = self._calendar_name(calendar)
            if (
                calendar.key != key
                and calendar.source_type == CalendarSourceType.LOCAL
                and self.get_event(calendar_name=name, object_name=object_name) is not None
            ):
                return name
        return None

    def answers_by_creation(self, calendar_name: str, object_name: str) -> bool:
        """Thunderbird answering the invitation of a mail adds it to the calendar when it has not read yet the copy the
        server delivered there: its creation of the copy of an invitation the user is invited to is its answer."""
        series: CalEvent = self._found_events(calendar_name=calendar_name, object_name=object_name)[0]
        calendar_user: CalendarUser = self._calendar_user_for(self._require_calendar(calendar_name))
        return series.organizer is not None and not calendar_user.organizes(series)

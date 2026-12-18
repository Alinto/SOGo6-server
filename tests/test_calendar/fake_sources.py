from app.utils import errors as err
from app.utils.exceptions import RequestException


class FakeSources:
    """The calendars of a user as ImipBuilder reads them: a single calendar holding ``events``, found by key."""

    def __init__(self, *events):
        self.events = list(events)
        # The UIDs of the meetings their client moves between two calendars of their organizer
        self.moved = []

    def require_event(self, user_uid, event_key):
        event = next((event for event in self.events if event.key == event_key), None)
        if event is None:
            raise RequestException(error=err.ERROR_CALENDAR_EVENT_NOT_FOUND)
        return self, event

    def get_master_event_by_uid(self, uid):
        return next((event for event in self.events if event.uid == uid and event.recurrence_id is None), None)

    def get_all_occurrences_by_uid(self, uid):
        return [event for event in self.events if event.uid == uid and event.recurrence_id is not None]

    def reaches_copies(self, calendar_user, event):
        return event.uid not in self.moved

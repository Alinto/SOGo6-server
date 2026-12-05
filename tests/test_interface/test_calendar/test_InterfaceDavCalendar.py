"""Unit tests for InterfaceDavCalendar - the module and the serializers of the properties are fakes."""

import logging
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app.auth.User import User
from app.interface.calendar import InterfaceDavCalendar as interface_module
from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalConferenceData import CalConferenceData
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.CalReminder import CalReminder
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.FreeBusyType import FreeBusyType
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.model.enums.ReminderMethod import ReminderMethod
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

_UTC = timezone.utc
DISPLAYNAME = "{DAV:}displayname"
GETETAG = "{DAV:}getetag"
TIMEZONE = "{urn:ietf:params:xml:ns:caldav}calendar-timezone"
USER = User("alice@example.org", "secret")
DEFAULT = CalCalendar(
    user_uid="alice@example.org",
    name="Personal",
    key="k-default",
    is_default=True,
    source_type=CalendarSourceType.LOCAL,
)
ICS = CalCalendar(
    user_uid="alice@example.org",
    name="Holidays",
    key="k-ics",
    timezone="Europe/Paris",
    source_type=CalendarSourceType.ICS,
)


def _row(key, uid, day, recurrence_id=None, recurring=False, component_type=ComponentType.EVENT):
    return CalEvent(
        key=key,
        object_name=f"{uid}.ics",
        uid=uid,
        title=key,
        component_type=component_type,
        date_start=datetime(2026, 11, day, 9, tzinfo=_UTC),
        date_end=datetime(2026, 11, day, 10, tzinfo=_UTC),
        recurrence_id=recurrence_id,
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY) if recurring else None,
    )


# A weekly meeting moved on its second week, a single event, an invitation to one occurrence only, a task
ROWS = [
    _row("k-moved", "weekly@example.org", 10, recurrence_id=datetime(2026, 11, 9, 9, tzinfo=_UTC)),
    _row("k-master", "weekly@example.org", 2, recurring=True),
    _row("k-single", "single@example.org", 3),
    _row("k-invited", "invited@example.org", 5, recurrence_id=datetime(2026, 11, 5, 9, tzinfo=_UTC)),
    _row("k-task", "task@example.org", 4, component_type=ComponentType.TASK),
]


class FakeModuleCalendar:
    def __init__(self, calendars):
        self.calendars = calendars
        self.users = []
        self.reads = []
        self.starts = []
        self.rows = None
        self.ended = set()
        self.free_busy = []
        self.deleted = []
        self.written = []
        self.error = None

    def get_all_owned_calendars(self, user):
        self.users.append(user)
        return self.calendars

    def get_freebusy(self, target_uid, start, end, prefs, calendar_key=None):
        self.free_busy.append((target_uid, start, end, prefs.busy_off_hours, calendar_key))
        return [CalFreeBusyPeriod(date_start=_at(1, 9), date_end=_at(1, 10), fb_type=FreeBusyType.BUSY)]

    def get_all_events(self, calendar_user, start, end, search, calendar_key=None, expand=True, object_names=None):
        return self._list(ComponentType.EVENT, calendar_user, start, end, calendar_key, expand, object_names)

    def get_all_tasks(self, calendar_user, start, end, search, calendar_key=None, expand=True, object_names=None):
        return self._list(ComponentType.TASK, calendar_user, start, end, calendar_key, expand, object_names)

    def delete_event(self, calendar_user, event_key):
        self.deleted.append(("event", calendar_user.user, event_key))

    def delete_task(self, calendar_user, task_key):
        self.deleted.append(("task", calendar_user.user, task_key))

    def create_event(self, calendar_user, calendar_key, event, organizer):
        self._write("create event", calendar_key, event, organizer)

    def create_task(self, calendar_user, calendar_key, task):
        self._write("create task", calendar_key, task)

    def update_event(self, calendar_user, event_key, event_update, organizer):
        self._write("update event", event_key, event_update, organizer)

    def set_attendance_status(self, calendar_user, event_key, status, sequence):
        self._write("answer", event_key, status, sequence)

    def update_task(self, calendar_user, task_key, task_update):
        self._write("update task", task_key, task_update)

    def _write(self, *written):
        if self.error is not None:
            raise RequestException(error=self.error)
        self.written.append(written)

    def _list(self, component_type, calendar_user, start, end, calendar_key, expand, object_names):
        self.reads.append((component_type, calendar_user, calendar_key, expand, object_names))
        self.starts.append(start)
        if object_names is None and start is not None and end is not None and end - start > timedelta(days=45):
            raise RequestException(error=err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE)
        rows = [
            row
            for row in self.rows or ROWS
            if calendar_key == "k-default"
            and not (start is not None and not expand and row.key in self.ended)
            and not (start is not None and not expand and not row.recurrence_rule and row.date_end < start)
            and row.component_type == component_type
            and (object_names is None or row.object_name in object_names)
        ]
        if not expand:
            return rows
        # A listing expands a master into its occurrences, which keep its recurrence rule
        instances = [replace(row, recurrence_id=row.date_start) if row.recurrence_rule else row for row in rows]
        return [instance for instance in instances if start <= instance.date_start <= end]


class FakeCalendarSerializer:
    def __init__(self):
        self.calendars = []

    def serialize(self, data):
        self.calendars.append(data)
        return {DISPLAYNAME: data.name}


class FakeEventsSerializer:
    def serialize(self, data):
        return {GETETAG: "+".join(row.key for row in data)}


@pytest.fixture
def interface(monkeypatch):
    module = FakeModuleCalendar([DEFAULT, ICS])
    monkeypatch.setattr(interface_module, "ModuleCalendar", lambda process_setting, cache: module)
    return InterfaceDavCalendar(
        process_setting=None,
        user=USER,
        cache=None,
        calendar_serializer=FakeCalendarSerializer(),
        events_serializer=FakeEventsSerializer(),
        default_calendar_name="personal",
    )


def _timezone(calendar):
    return CalCalendarTimezoneSerializerIcal().serialize(calendar)


# ========== Tests for get_all_calendars ==========


def test_get_all_calendars(interface):
    assert interface.get_all_calendars() == {
        "personal": {DISPLAYNAME: "Personal", TIMEZONE: _timezone(DEFAULT)},
        "k-ics": {DISPLAYNAME: "Holidays", TIMEZONE: _timezone(ICS)},
    }
    assert interface.module.users == [USER]


# ========== Tests for get_calendar ==========


@pytest.mark.parametrize("name, calendar", [("personal", DEFAULT), ("k-default", DEFAULT), ("k-ics", ICS)])
def test_get_calendar(interface, name, calendar):
    assert interface.get_calendar(name) == {DISPLAYNAME: calendar.name, TIMEZONE: _timezone(calendar)}
    assert interface._calendar_serializer.calendars == [calendar]


@pytest.mark.parametrize("name", ["unknown", "Personal"])
def test_get_calendar_unknown(interface, name):
    with pytest.raises(RequestException) as ex:
        interface.get_calendar(name)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


# ========== Tests for the events ==========


def _reads(interface):
    return [(read[0], read[3], read[4]) for read in interface.module.reads]


def test_get_all_events_one_per_object(interface):
    assert interface.get_all_events("personal") == {
        "weekly@example.org.ics": {GETETAG: "k-master+k-moved"},
        "single@example.org.ics": {GETETAG: "k-single"},
        "invited@example.org.ics": {GETETAG: "k-invited"},
        "task@example.org.ics": {GETETAG: "k-task"},
    }
    assert _reads(interface) == [(ComponentType.EVENT, False, None), (ComponentType.TASK, False, None)]
    calendar_user, key = interface.module.reads[0][1:3]
    assert (calendar_user.user, calendar_user.owner, key) == (USER, USER, "k-default")


def test_get_all_events_unknown_calendar(interface):
    with pytest.raises(RequestException) as ex:
        interface.get_all_events("unknown")
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


@pytest.mark.parametrize("calendar_name", ["personal", "k-default"])
def test_get_event_by_name(interface, calendar_name):
    assert interface.get_event(calendar_name=calendar_name, object_name="weekly@example.org.ics") == {
        GETETAG: "k-master+k-moved"
    }
    assert _reads(interface) == [
        (ComponentType.EVENT, False, ["weekly@example.org.ics"]),
        (ComponentType.TASK, False, ["weekly@example.org.ics"]),
    ]


def test_get_event_named_by_its_client(interface):
    interface.module.rows = [replace(row, object_name="Weekly.ics") for row in ROWS[:2]] + ROWS[2:]
    assert interface.get_event(calendar_name="personal", object_name="Weekly.ics") == {GETETAG: "k-master+k-moved"}
    assert interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics") is None
    assert "Weekly.ics" in interface.get_all_events("personal")


def test_get_all_events_of_names_by_batches(interface, monkeypatch):
    monkeypatch.setattr(InterfaceDavCalendar, "_VALUES_PER_READ", 3)
    # A name asked twice, in two batches, is read once
    object_names = [
        "weekly@example.org.ics",
        "task@example.org.ics",
        "k-moved.ics",
        "unknown.ics",
        "weekly@example.org.ics",
    ]
    events = interface.get_all_events(calendar_name="personal", object_names=object_names)
    assert events == {
        "task@example.org.ics": {GETETAG: "k-task"},
        "weekly@example.org.ics": {GETETAG: "k-master+k-moved"},
    }
    assert [read[2] for read in _reads(interface)[::2]] == [
        ["k-moved.ics", "task@example.org.ics", "unknown.ics"],
        ["weekly@example.org.ics"],
    ]


@pytest.mark.parametrize(
    "calendar_name, object_name",
    [("personal", "k-master.ics"), ("personal", "unknown.ics"), ("k-ics", "weekly@example.org.ics")],
)
def test_get_event_unknown(interface, calendar_name, object_name):
    assert interface.get_event(calendar_name=calendar_name, object_name=object_name) is None


def test_get_event_ics_from_the_rows_read(interface):
    interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics")
    reads = len(interface.module.reads)
    ics = interface.get_event_ics(calendar_name="personal", object_name="weekly@example.org.ics")
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 2
    assert len(interface.module.reads) == reads


def test_listed_events_read_at_once(interface):
    interface.get_all_events("personal")
    for object_name in (
        "weekly@example.org.ics",
        "single@example.org.ics",
        "invited@example.org.ics",
        "task@example.org.ics",
    ):
        interface.get_event_ics(calendar_name="personal", object_name=object_name)
    assert len(interface.module.reads) == 2
    assert interface.module.users == [USER]


def test_get_event_instances_ics_read_at_once(interface):
    interface.get_all_events(
        calendar_name="personal", object_names=["weekly@example.org.ics", "single@example.org.ics"]
    )
    reads = len(interface.module.reads)
    start, end = datetime(2026, 11, 1, tzinfo=_UTC), datetime(2026, 12, 1, tzinfo=_UTC)
    ics = interface.get_event_instances_ics(
        calendar_name="personal", object_name="weekly@example.org.ics", start=start, end=end
    )
    assert ics.count("BEGIN:VEVENT") == 2
    assert ics.count("RECURRENCE-ID") == 2
    assert "RRULE" not in ics
    assert interface.get_event_instances_ics(
        calendar_name="personal", object_name="single@example.org.ics", start=start, end=end
    )
    # One listing of the events and the tasks found
    assert _reads(interface)[reads:] == [
        (ComponentType.EVENT, True, ["single@example.org.ics", "weekly@example.org.ics"]),
        (ComponentType.TASK, True, ["single@example.org.ics", "weekly@example.org.ics"]),
    ]


def test_get_event_instances_ics_over_the_range_of_a_listing(interface):
    interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics")
    start = datetime(2026, 11, 1, tzinfo=_UTC)
    with pytest.raises(RequestException) as ex:
        interface.get_event_instances_ics(
            calendar_name="personal", object_name="weekly@example.org.ics", start=start, end=start + timedelta(days=46)
        )
    assert ex.value.error is err.ERROR_CALENDAR_DATE_RANGE_TOO_LARGE


def test_get_event_instances_ics_without_instance(interface):
    interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics")
    start, end = datetime(2027, 1, 1, tzinfo=_UTC), datetime(2027, 2, 1, tzinfo=_UTC)
    assert (
        interface.get_event_instances_ics(
            calendar_name="personal", object_name="weekly@example.org.ics", start=start, end=end
        )
        is None
    )


@pytest.mark.parametrize(
    "series_all_day, line",
    [(False, "RECURRENCE-ID:20261109T090000Z"), (True, "RECURRENCE-ID;VALUE=DATE:20261109")],
)
def test_get_event_instances_ics_recurrence_id_of_the_type_of_the_series(interface, monkeypatch, series_all_day, line):
    moved, master = ROWS[:2]
    rows = [replace(moved, all_day=not series_all_day), replace(master, all_day=series_all_day)]
    monkeypatch.setitem(globals(), "ROWS", rows)
    interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics")
    # The moved occurrence alone is in the range
    start, end = datetime(2026, 11, 9, tzinfo=_UTC), datetime(2026, 11, 12, tzinfo=_UTC)
    ics = interface.get_event_instances_ics(
        calendar_name="personal", object_name="weekly@example.org.ics", start=start, end=end
    )
    assert [row for row in ics.splitlines() if row.startswith("RECURRENCE-ID")] == [line]


def test_get_event_instances_ics_recurrence_id_without_series(interface, monkeypatch):
    # An invitation to two occurrences of a series, the first one all day: each has its own type
    first = replace(ROWS[3], all_day=True)
    second = _row("k-second", "invited@example.org", 6, recurrence_id=datetime(2026, 11, 6, 9, tzinfo=_UTC))
    monkeypatch.setitem(globals(), "ROWS", [first, second])
    interface.get_event(calendar_name="personal", object_name="invited@example.org.ics")
    start, end = datetime(2026, 11, 1, tzinfo=_UTC), datetime(2026, 12, 1, tzinfo=_UTC)
    ics = interface.get_event_instances_ics(
        calendar_name="personal", object_name="invited@example.org.ics", start=start, end=end
    )
    assert [row for row in ics.splitlines() if row.startswith("RECURRENCE-ID")] == [
        "RECURRENCE-ID;VALUE=DATE:20261105",
        "RECURRENCE-ID:20261106T090000Z",
    ]


def test_get_event_instances_ics_end_of_the_range_excluded(interface):
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    start, end = datetime(2026, 11, 1, tzinfo=_UTC), datetime(2026, 11, 3, 9, tzinfo=_UTC)
    assert (
        interface.get_event_instances_ics(
            calendar_name="personal", object_name="single@example.org.ics", start=start, end=end
        )
        is None
    )


@pytest.mark.parametrize(
    "date_start, date_end, component_type, overlaps",
    [
        ((11, 9, 23), (11, 10, 0), ComponentType.EVENT, False),
        ((11, 10, 9), (11, 10, 10), ComponentType.EVENT, True),
        ((11, 11, 0), (11, 11, 1), ComponentType.EVENT, False),
        ((11, 10, 0), (11, 10, 0), ComponentType.EVENT, True),
        # A task without due date overlaps the range only when it starts in it
        ((11, 9, 9), None, ComponentType.TASK, False),
        ((11, 10, 9), None, ComponentType.TASK, True),
        ((11, 1, 9), (11, 10, 0), ComponentType.TASK, False),
        ((11, 1, 9), (11, 10, 9), ComponentType.TASK, True),
    ],
)
def test_overlaps_as_rfc_4791(date_start, date_end, component_type, overlaps):
    instance = CalEvent(
        uid="e@example.org",
        component_type=component_type,
        date_start=datetime(2026, *date_start, tzinfo=_UTC),
        date_end=datetime(2026, *date_end, tzinfo=_UTC) if date_end else None,
    )
    start, end = datetime(2026, 11, 10, tzinfo=_UTC), datetime(2026, 11, 11, tzinfo=_UTC)
    assert InterfaceDavCalendar._overlaps(instance=instance, start=start, end=end) is overlaps


# ========== Tests for get_all_events_matching ==========


def _matching(
    interface, component=None, start=None, end=None, timezone_ics=None, object_names=None, calendar="personal"
):
    calendar_filter = CalendarFilter(component=component, start=start, end=end)
    # The UIDs of the events selected, named after them
    return [
        object_name.removesuffix(".ics")
        for object_name in interface.get_all_events_matching(
            calendar_name=calendar,
            calendar_filter=calendar_filter,
            timezone_ics=timezone_ics,
            object_names=object_names,
        )
    ]


def _at(day, hour=0):
    return datetime(2026, 11, day, hour, tzinfo=_UTC)


@pytest.mark.parametrize(
    "component, uids",
    [
        (None, ["weekly@example.org", "single@example.org", "invited@example.org", "task@example.org"]),
        ("VEVENT", ["weekly@example.org", "single@example.org", "invited@example.org"]),
        ("VTODO", ["task@example.org"]),
    ],
)
def test_matching_component(interface, component, uids):
    assert sorted(_matching(interface, component)) == sorted(uids)


def test_matching_unknown_calendar(interface):
    with pytest.raises(RequestException) as ex:
        _matching(interface, calendar="unknown")
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


def test_matching_of_object_names(interface):
    assert _matching(interface, "VEVENT", object_names=["task@example.org.ics", "single@example.org.ics"]) == [
        "single@example.org"
    ]
    # The rows of the objects named, of the type asked only
    assert _reads(interface) == [(ComponentType.EVENT, False, ["single@example.org.ics", "task@example.org.ics"])]


@pytest.mark.parametrize(
    "start, end, uids",
    [
        (_at(3), _at(4), ["single@example.org"]),
        (_at(3, 10), _at(4), []),
        (_at(1), _at(3, 9), ["weekly@example.org"]),
        (_at(1), _at(2, 9), []),
        (_at(5, 9), None, ["invited@example.org", "weekly@example.org"]),
        (None, _at(4), ["single@example.org", "weekly@example.org"]),
    ],
)
def test_matching_time_range(interface, start, end, uids):
    assert sorted(_matching(interface, "VEVENT", start, end)) == uids


def test_matching_series_by_its_occurrences(interface):
    # Its only occurrence before its moved one is on November 2nd
    assert _matching(interface, "VEVENT", _at(20), _at(30)) == []
    # Read by slices of the range of a listing
    assert _matching(interface, "VEVENT", datetime(2026, 9, 1, tzinfo=_UTC), _at(2, 12)) == ["weekly@example.org"]
    # From the start of the series, later than the one of the range, then the rows of the series
    assert interface.module.starts[-2:] == [_at(2, 9), None]
    assert _matching(interface, "VEVENT", _at(20), datetime(2027, 1, 20, tzinfo=_UTC)) == []
    # Past ten slices, the rest of the range is read at once
    assert _matching(interface, "VEVENT", _at(20), datetime(2029, 1, 20, tzinfo=_UTC)) == []
    assert interface.module.starts[-1] == datetime(2028, 2, 13, tzinfo=_UTC)


def test_matching_series_past_the_slices(interface):
    march = datetime(2028, 3, 6, 9, tzinfo=_UTC)
    interface.module.rows = [replace(ROWS[1], date_start=march, date_end=march + timedelta(hours=1))]
    assert _matching(interface, "VEVENT", _at(20), datetime(2029, 1, 20, tzinfo=_UTC)) == ["weekly@example.org"]
    # Over an open end, as far as the calendar module expands a series
    assert _matching(interface, "VEVENT", _at(20)) == ["weekly@example.org"]
    # Over an open start, from the first row of the series
    assert _matching(interface, "VEVENT", None, march + timedelta(hours=1)) == ["weekly@example.org"]
    assert _matching(interface, "VEVENT", None, march) == []


def test_matching_series_far_apart(interface):
    # Twelve years apart, more than the calendar module expands a series
    later = datetime(2038, 11, 2, 9, tzinfo=_UTC)
    interface.module.rows = [
        ROWS[1],
        replace(
            ROWS[1],
            key="k-later",
            object_name="later@example.org.ics",
            uid="later@example.org",
            date_start=later,
            date_end=later + timedelta(hours=1),
        ),
    ]
    assert sorted(_matching(interface, "VEVENT", _at(1))) == ["later@example.org", "weekly@example.org"]
    # Without time range, every series without reading its occurrences
    interface.module.reads.clear()
    assert sorted(_matching(interface, "VEVENT")) == ["later@example.org", "weekly@example.org"]
    assert not [read for read in _reads(interface) if read[1]]


def test_matching_series_read_from_their_start(interface):
    # A range starting years before the series, ending before its moved occurrence: its slices start with the series
    _matching(interface, "VEVENT", datetime(2020, 1, 1, tzinfo=_UTC), _at(5))
    assert [start for read, start in zip(interface.module.reads, interface.module.starts) if read[3]][0] == _at(2, 9)


def test_matching_series_read_until_found(interface):
    december = _row("k-december", "december@example.org", 2, recurring=True)
    december = replace(
        december, date_start=datetime(2026, 12, 20, 9, tzinfo=_UTC), date_end=datetime(2026, 12, 20, 10, tzinfo=_UTC)
    )
    interface.module.rows = [ROWS[1], december]
    assert sorted(
        _matching(interface, "VEVENT", datetime(2026, 9, 1, tzinfo=_UTC), datetime(2026, 12, 31, tzinfo=_UTC))
    ) == [
        "december@example.org",
        "weekly@example.org",
    ]
    # The weekly meeting is found in the second slice, the third one is read for the other series only
    assert [read[2] for read in _reads(interface) if read[1]][-2:] == [
        ["december@example.org.ics", "weekly@example.org.ics"],
        ["december@example.org.ics"],
    ]


def test_matching_series_starting_after_the_range(interface):
    # Over a range longer than ten slices, ending before the series starts
    assert _matching(interface, "VEVENT", datetime(2024, 9, 1, tzinfo=_UTC), datetime(2026, 10, 30, tzinfo=_UTC)) == []


def test_matching_series_over(interface):
    interface.module.ended = {"k-master"}
    assert _matching(interface, "VEVENT", _at(11)) == []
    assert interface.module.starts == [_at(11)]
    # A series that is over is kept for its moved occurrence, with all its rows
    assert _matching(interface, "VEVENT", _at(10), _at(11)) == ["weekly@example.org"]
    ics = interface.get_event_ics(calendar_name="personal", object_name="weekly@example.org.ics")
    assert ics.count("BEGIN:VEVENT") == 2


ALL_DAY = replace(ROWS[2], all_day=True, date_start=_at(3), date_end=_at(4))


@pytest.mark.parametrize(
    "start, end, found",
    [
        (_at(3, 10), _at(3, 11), True),
        # Stored from midnight UTC to midnight UTC, whatever the time zone of the report
        (_at(2, 23), _at(3), False),
        (_at(4), _at(4, 1), False),
    ],
)
def test_matching_all_day_in_utc(interface, start, end, found):
    interface.module.rows = [ALL_DAY]
    new_york = _timezone(replace(DEFAULT, timezone="America/New_York"))
    for timezone_ics in (None, new_york):
        assert _matching(interface, "VEVENT", start, end, timezone_ics) == (["single@example.org"] if found else [])


def test_matching_all_day_stored_by_the_web_front(interface):
    # The midnights of November 3rd and 4th in Paris, converted to UTC by the web front
    interface.module.rows = [replace(ALL_DAY, date_start=_at(2, 23), date_end=_at(3, 23))]
    assert _matching(interface, "VEVENT", _at(2, 23), _at(3)) == ["single@example.org"]
    assert _matching(interface, "VEVENT", _at(3, 23), _at(4)) == []


def test_instances_all_day_over_the_range_of_a_listing(interface):
    interface.module.rows = [ALL_DAY]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    end = _at(1) + timedelta(days=45)
    assert interface.get_event_instances_ics(
        calendar_name="personal", object_name="single@example.org.ics", start=_at(1), end=end
    )


def test_matching_all_day_series_at_the_end_of_the_calendar(interface):
    december = datetime(9999, 12, 10, tzinfo=_UTC)
    weekly = CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY)
    series = replace(ALL_DAY, date_start=december, date_end=december + timedelta(days=1), recurrence_rule=weekly)
    interface.module.rows = [series]
    start, end = datetime(9999, 12, 1, tzinfo=_UTC), datetime(9999, 12, 31, tzinfo=_UTC)
    assert _matching(interface, "VEVENT", start, end) == ["single@example.org"]


def test_matching_all_day_open_range(interface):
    interface.module.rows = [ALL_DAY]
    assert _matching(interface, "VEVENT", _at(3)) == ["single@example.org"]
    assert _matching(interface, "VEVENT", None, _at(3)) == []


def test_matching_invalid_time_zone(interface, caplog):
    with caplog.at_level(logging.WARNING), pytest.raises(RequestException) as ex:
        _matching(interface, timezone_ics="BEGIN:VCALENDAR")
    assert ex.value.error is err.ERROR_DAV_TIMEZONE_INVALID
    assert "Time zone of a report refused (S000601): 'BEGIN:VCALENDAR'" in caplog.text


def test_instances_of_the_matching_events_only(interface):
    assert _matching(interface, "VEVENT", _at(1), _at(4)) == ["weekly@example.org", "single@example.org"]
    interface.module.reads.clear()
    interface.get_event_instances_ics(
        calendar_name="personal", object_name="single@example.org.ics", start=_at(1), end=_at(30)
    )
    assert interface.module.reads[0][4] == ["single@example.org.ics", "weekly@example.org.ics"]


# ========== Tests for get_freebusy_ics ==========


def test_get_freebusy_ics(interface):
    ics = interface.get_freebusy_ics(calendar_name="personal", start=_at(1), end=_at(2), objects=True)
    assert "FREEBUSY;FBTYPE=BUSY;VALUE=PERIOD:20261101T090000Z/20261101T100000Z" in ics
    # The busy time of this calendar only, without the working hours
    assert interface.module.free_busy == [("alice@example.org", _at(1), _at(2), False, "k-default")]


def test_get_freebusy_ics_of_the_calendar_alone(interface):
    ics = interface.get_freebusy_ics(calendar_name="personal", start=_at(1), end=_at(2), objects=False)
    assert ics.count("BEGIN:VFREEBUSY") == 1
    assert "FBTYPE" not in ics
    assert not interface.module.free_busy


@pytest.mark.parametrize("start, end", [(_at(1), None), (None, _at(2))])
def test_get_freebusy_ics_of_an_open_range(interface, start, end):
    with pytest.raises(RequestException) as ex:
        interface.get_freebusy_ics(calendar_name="personal", start=start, end=end, objects=True)
    assert ex.value.error is err.ERROR_CALENDAR_FREEBUSY_DATE_RANGE_TOO_LARGE
    assert not interface.module.free_busy


# ========== Tests for delete_event ==========


@pytest.mark.parametrize(
    "object_name, deleted",
    [
        # The master takes its detached occurrences along
        ("weekly@example.org.ics", [("event", USER, "k-master")]),
        ("single@example.org.ics", [("event", USER, "k-single")]),
        ("task@example.org.ics", [("task", USER, "k-task")]),
    ],
)
def test_delete_event(interface, object_name, deleted):
    interface.get_event(calendar_name="personal", object_name=object_name)
    interface.delete_event(calendar_name="personal", object_name=object_name)
    assert interface.module.deleted == deleted
    with pytest.raises(BugException):
        interface.get_event_ics(calendar_name="personal", object_name=object_name)


def test_delete_event_occurrences_without_series(interface):
    second = _row("k-second", "invited@example.org", 6, recurrence_id=datetime(2026, 11, 6, 9, tzinfo=_UTC))
    interface.module.rows = [ROWS[3], second]
    interface.get_event(calendar_name="personal", object_name="invited@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="invited@example.org.ics")
    assert interface.module.deleted == [("event", USER, "k-invited"), ("event", USER, "k-second")]


@pytest.mark.parametrize(
    "read",
    [
        lambda interface: interface.get_event_ics(calendar_name="personal", object_name="single@example.org.ics"),
        lambda interface: interface.get_event_instances_ics(
            calendar_name="personal", object_name="single@example.org.ics", start=_at(1, 0), end=_at(30, 0)
        ),
        lambda interface: interface.delete_event(calendar_name="personal", object_name="single@example.org.ics"),
    ],
)
def test_event_read_before_being_found(interface, read):
    with pytest.raises(BugException):
        read(interface)
    assert not interface.module.deleted


# ========== Tests for create_event and update_event ==========


def _component(name, uid, *lines):
    return "\r\n".join([f"BEGIN:{name}", f"UID:{uid}", "DTSTAMP:20261101T000000Z", *lines, f"END:{name}"])


def _ics(*components):
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Test//EN", *components, "END:VCALENDAR", ""])


def _event_ics(uid, *lines):
    return _ics(_component("VEVENT", uid, "DTSTART:20261110T100000", "DTEND:20261110T110000", *lines))


def _body(ics, media_type="text/calendar", charset="utf-8"):
    return {"body": ics.encode("utf-8"), "media_type": media_type, "charset": charset}


def _updated(interface, object_name, ics):
    interface.get_event(calendar_name="personal", object_name=object_name)
    interface.update_event(calendar_name="personal", object_name=object_name, **_body(ics))
    return interface.module.written


def test_create_event(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface.create_event(calendar_name="k-ics", object_name="client.ics", **_body(_event_ics("new", "SUMMARY:New")))
    ((written, calendar_key, event, organizer),) = interface.module.written
    assert (written, calendar_key, organizer.email) == ("create event", "k-ics", "alice@example.org")
    assert (event.uid, event.object_name, event.title) == ("new", "client.ics", "New")
    # A floating date is in the time zone of the calendar, Europe/Paris
    assert (event.date_start, event.timezone) == (datetime(2026, 11, 10, 9, tzinfo=_UTC), "Europe/Paris")


def test_create_task(interface):
    ics = _ics(_component("VTODO", "new", "DUE:20261110T100000Z"))
    interface.create_event(calendar_name="personal", object_name="client.ics", **_body(ics))
    ((written, calendar_key, task),) = interface.module.written
    assert (written, calendar_key, task.object_name) == ("create task", "k-default", "client.ics")
    assert task.component_type == ComponentType.TASK


@pytest.mark.parametrize(
    "ics, error",
    [
        ("not a calendar", err.ERROR_DAV_CALENDAR_DATA_INVALID),
        (_ics(), err.ERROR_DAV_CALENDAR_DATA_INVALID),
        (_event_ics(""), err.ERROR_DAV_CALENDAR_DATA_INVALID),
        (_ics(_component("VEVENT", "a"), _component("VEVENT", "b")), err.ERROR_DAV_CALENDAR_OBJECT_INVALID),
        (_ics(_component("VEVENT", "a"), _component("VTODO", "a")), err.ERROR_DAV_CALENDAR_OBJECT_INVALID),
        (
            _ics(_component("VEVENT", "a"), _component("VEVENT", "a", "RECURRENCE-ID:20261110T100000Z")),
            err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED,
        ),
        (_event_ics("a", "RECURRENCE-ID:20261110T100000Z"), err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED),
    ],
)
def test_create_event_refused(interface, ics, error):
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="personal", object_name="client.ics", **_body(ics))
    assert ex.value.error is error
    assert not interface.module.written


def test_update_event(interface):
    conference = CalConferenceData(type="jitsi", url="https://meet.example.org/1")
    organizer = CalOrganizer(email="alice@example.org")
    stored = replace(
        ROWS[2],
        timezone="Europe/Paris",
        conference_data=conference,
        organizer=organizer,
        reminders=[CalReminder(method=ReminderMethod.POPUP, minutes_before=5)],
    )
    interface.module.rows = [stored]
    ((written, key, event, _),) = _updated(
        interface, "single@example.org.ics", _event_ics("single@example.org", "SUMMARY:Moved")
    )
    assert (written, key, event.title) == ("update event", "k-single", "Moved")
    # A floating date is in the time zone of the event replaced
    assert (event.date_start, event.timezone) == (datetime(2026, 11, 10, 9, tzinfo=_UTC), "Europe/Paris")
    # Kept without the client sending them, but for the reminders, its own
    assert (event.key, event.object_name) == ("k-single", "single@example.org.ics")
    assert (event.conference_data, event.organizer, event.reminders) == (conference, organizer, [])
    # The rows read are not changed
    assert stored.title == "k-single"
    with pytest.raises(BugException):
        interface.get_event_ics(calendar_name="personal", object_name="single@example.org.ics")


@pytest.fixture
def invitation(interface, monkeypatch):
    """The iCalendar of an invitation of the user, as the server gives it, its long lines unfolded."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface.module.rows = [
        replace(
            ROWS[2],
            sequence=2,
            timezone="Europe/Paris",
            organizer=CalOrganizer(email="bob@example.org"),
            attendees=[
                # The answer of carol has been recorded with its revision, which the iCalendar does not hold
                CalAttendee(email="carol@example.org", status=AttendeeStatus.ACCEPTED, reply_sequence=2),
                CalAttendee(email="alice@example.org"),
            ],
        )
    ]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    ics = interface.get_event_ics(calendar_name="personal", object_name="single@example.org.ics")
    return ics.replace("\r\n ", "")


def test_update_invitation_answered(interface, invitation):
    # A client keeps its own properties in the event
    ics = invitation.replace("NEEDS-ACTION", "ACCEPTED").replace("END:VEVENT", "X-MOZ-GENERATION:1\r\nEND:VEVENT")
    assert _updated(interface, "single@example.org.ics", ics) == [("answer", "k-single", AttendeeStatus.ACCEPTED, 2)]


def test_update_invitation_series(interface, invitation):
    # The dates of a series are in UTC in its iCalendar, which does not name its time zone
    interface.module.rows[0].recurrence_rule = ROWS[1].recurrence_rule
    ics = interface.get_event_ics(calendar_name="personal", object_name="single@example.org.ics")
    ics = ics.replace("NEEDS-ACTION", "ACCEPTED")
    assert _updated(interface, "single@example.org.ics", ics) == [("answer", "k-single", AttendeeStatus.ACCEPTED, 2)]


def test_update_invitation_reminders(interface, invitation):
    alarm = "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT5M\r\nEND:VALARM\r\nEND:VEVENT"
    ics = invitation.replace("NEEDS-ACTION", "DECLINED").replace("END:VEVENT", alarm)
    # The reminders first: the event read is no longer the one stored once answered, and would be refused
    (written, key, event, _), answer = _updated(interface, "single@example.org.ics", ics)
    assert (written, key, event.attendees) == ("update event", "k-single", interface.module.rows[0].attendees)
    assert [reminder.minutes_before for reminder in event.reminders] == [5]
    assert answer == ("answer", "k-single", AttendeeStatus.DECLINED, 2)


def test_update_invitation_revision(interface, invitation):
    # A client may raise the SEQUENCE when it answers: the next answer would be refused as older
    ics = invitation.replace("NEEDS-ACTION", "ACCEPTED").replace("SEQUENCE:2", "SEQUENCE:3")
    assert _updated(interface, "single@example.org.ics", ics) == [("answer", "k-single", AttendeeStatus.ACCEPTED, 2)]


def test_update_invitation_refused_by_module(interface, invitation):
    interface.module.error = err.ERROR_CALENDAR_EVENT_DURATION_TOO_LONG
    with pytest.raises(RequestException) as ex:
        _updated(interface, "single@example.org.ics", invitation.replace("NEEDS-ACTION", "ACCEPTED"))
    assert ex.value.error is err.ERROR_DAV_CALENDAR_DATA_INVALID


@pytest.mark.parametrize(
    "old, new",
    [
        ("SUMMARY:k-single", "SUMMARY:Changed"),
        ("END:VEVENT", "DESCRIPTION:Added\r\nEND:VEVENT"),
        ("PARTSTAT=ACCEPTED", "PARTSTAT=DECLINED"),
        ("mailto:carol@example.org", "mailto:dave@example.org"),
        ("mailto:alice@example.org", "mailto:dave@example.org"),
        ("mailto:bob@example.org", "mailto:alice@example.org"),
    ],
)
def test_update_invitation_refused(interface, invitation, old, new):
    assert old in invitation
    with pytest.raises(RequestException) as ex:
        _updated(interface, "single@example.org.ics", invitation.replace(old, new))
    assert ex.value.error is err.ERROR_CALENDAR_NOT_ORGANIZER
    assert not interface.module.written


def test_update_task(interface):
    ics = _ics(_component("VTODO", "task@example.org", "STATUS:COMPLETED"))
    ((written, key, task),) = _updated(interface, "task@example.org.ics", ics)
    assert (written, key, task.status) == ("update task", "k-task", EventStatus.COMPLETED)


@pytest.mark.parametrize(
    "object_name, ics, error",
    [
        ("weekly@example.org.ics", _event_ics("weekly@example.org"), err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED),
        ("invited@example.org.ics", _event_ics("invited@example.org"), err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED),
        ("task@example.org.ics", _event_ics("task@example.org"), err.ERROR_DAV_CALENDAR_OBJECT_INVALID),
        ("single@example.org.ics", _event_ics("other@example.org"), err.ERROR_CALENDAR_EVENT_DUPLICATE),
        ("single@example.org.ics", "not a calendar", err.ERROR_DAV_CALENDAR_DATA_INVALID),
        ("weekly@example.org.ics", "not a calendar", err.ERROR_DAV_CALENDAR_DATA_INVALID),
    ],
)
def test_update_event_refused(interface, object_name, ics, error):
    with pytest.raises(RequestException) as ex:
        _updated(interface, object_name, ics)
    assert ex.value.error is error
    assert not interface.module.written


@pytest.mark.parametrize(
    "module_error, error",
    [
        # A precondition failed is refused with 403 or 409, never 400 or 422 (RFC 4791 section 1.3)
        (err.ERROR_CALENDAR_END_BEFORE_START, err.ERROR_DAV_CALENDAR_DATA_INVALID),
        (err.ERROR_CALENDAR_EVENT_DURATION_TOO_LONG, err.ERROR_DAV_CALENDAR_DATA_INVALID),
        (err.ERROR_CALENDAR_JSON_PARSE_FAILED, err.ERROR_DAV_CALENDAR_DATA_INVALID),
        (err.ERROR_CALENDAR_NOT_ORGANIZER, err.ERROR_CALENDAR_NOT_ORGANIZER),
    ],
)
def test_write_refused_by_module(interface, module_error, error):
    interface.module.error = module_error
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="personal", object_name="client.ics", **_body(_event_ics("new")))
    assert ex.value.error is error
    with pytest.raises(RequestException) as ex:
        _updated(interface, "task@example.org.ics", _ics(_component("VTODO", "task@example.org")))
    assert ex.value.error is error


def test_write_unknown(interface):
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="unknown", object_name="client.ics", **_body(_event_ics("new")))
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND
    with pytest.raises(BugException):
        interface.update_event(calendar_name="personal", object_name="unknown.ics", **_body(_event_ics("new")))
    assert not interface.module.written


@pytest.mark.parametrize("charset", [None, "UTF-8", "us-ascii"])
def test_write_charsets(interface, charset):
    # UTF-8 when the client names none (RFC 5545 section 3.1.4)
    received = _body(_event_ics("new"), charset=charset)
    interface.create_event(calendar_name="personal", object_name="client.ics", **received)
    assert interface.module.written[0][2].uid == "new"


@pytest.mark.parametrize(
    "ics, encoding, media_type, charset, error",
    [
        (_event_ics("a"), "utf-8", "text/vcard", None, err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED),
        (_event_ics("a"), "utf-8", "", None, err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED),
        (_event_ics("a"), "utf-8", "text/calendar", "iso-8859-1", err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED),
        (_event_ics("a", "SUMMARY:\u00e9"), "latin-1", "text/calendar", "utf-8", err.ERROR_DAV_CALENDAR_DATA_INVALID),
        (_event_ics("a", "SUMMARY:\u00e9"), "utf-8", "text/calendar", "us-ascii", err.ERROR_DAV_CALENDAR_DATA_INVALID),
        (_event_ics("a", "SUMMARY:a\x00b"), "utf-8", "text/calendar", None, err.ERROR_DAV_CALENDAR_DATA_INVALID),
    ],
)
def test_write_data_refused(interface, ics, encoding, media_type, charset, error):
    received = {"body": ics.encode(encoding), "media_type": media_type, "charset": charset}
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="personal", object_name="client.ics", **received)
    assert ex.value.error is error
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    with pytest.raises(RequestException) as ex:
        interface.update_event(calendar_name="personal", object_name="single@example.org.ics", **received)
    assert ex.value.error is error
    assert not interface.module.written


def test_write_too_large(interface, monkeypatch):
    received = _body(_event_ics("new"))
    monkeypatch.setattr(interface_module, "MAX_EVENT_ICS_BYTES", len(received["body"]) - 1)
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="personal", object_name="client.ics", **received)
    assert ex.value.error is err.ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE
    monkeypatch.setattr(interface_module, "MAX_EVENT_ICS_BYTES", len(received["body"]))
    interface.create_event(calendar_name="personal", object_name="client.ics", **received)
    assert len(interface.module.written) == 1


# ========== Tests for the series written with their occurrences ==========


_OVERRIDE = re.compile(r"BEGIN:VEVENT\r\n(?:(?!END:VEVENT).)*RECURRENCE-ID(?:(?!END:VEVENT).)*END:VEVENT\r\n", re.S)


def _served(interface, object_name):
    """The object as the server gives it, its long lines unfolded."""
    interface.get_event(calendar_name="personal", object_name=object_name)
    return interface.get_event_ics(calendar_name="personal", object_name=object_name).replace("\r\n ", "")


def _with_component(ics, *lines):
    return ics.replace("END:VCALENDAR", "\r\n".join(["BEGIN:VEVENT", *lines, "END:VEVENT", "END:VCALENDAR"]))


def test_update_series_occurrence_added(interface):
    interface.module.rows = [ROWS[1]]
    ics = _with_component(
        _served(interface, "weekly@example.org.ics"),
        "UID:weekly@example.org",
        "DTSTAMP:20261101T000000Z",
        "RECURRENCE-ID:20261116T090000Z",
        "SUMMARY:Moved",
        "DTSTART:20261116T110000Z",
        "DTEND:20261116T120000Z",
    )
    master_written, occurrence_written = _updated(interface, "weekly@example.org.ics", ics)
    assert (master_written[0], master_written[1]) == ("update event", "k-master")
    # As "this occurrence" of the REST API: the change of the series for one occurrence
    written, key, occurrence, _ = occurrence_written
    assert (written, key, occurrence.title) == ("update event", "k-master", "Moved")
    assert (occurrence.recurrence_id, occurrence.date_start) == (_at(16, 9), _at(16, 11))


def test_update_series_occurrence_changed(interface):
    ics = _served(interface, "weekly@example.org.ics").replace("SUMMARY:k-moved", "SUMMARY:Changed")
    master_written, occurrence_written = _updated(interface, "weekly@example.org.ics", ics)
    assert (master_written[0], master_written[1]) == ("update event", "k-master")
    assert (occurrence_written[0], occurrence_written[1], occurrence_written[2].title) == (
        "update event",
        "k-moved",
        "Changed",
    )


def test_update_series_occurrence_unchanged(interface):
    # Neither a new revision of the occurrence nor its answers reset: only the series is written
    (master_written,) = _updated(interface, "weekly@example.org.ics", _served(interface, "weekly@example.org.ics"))
    assert (master_written[0], master_written[1]) == ("update event", "k-master")


def test_update_series_occurrence_deleted(interface):
    ics = _OVERRIDE.sub("", _served(interface, "weekly@example.org.ics"))
    ics = ics.replace("RRULE:", "EXDATE:20261109T090000Z\r\nRRULE:")
    (master_written,) = _updated(interface, "weekly@example.org.ics", ics)
    assert interface.module.deleted == [("event", USER, "k-moved")]
    assert (master_written[1], master_written[2].recurrence_exceptions) == ("k-master", [_at(9, 9)])


def test_update_series_refused_before_writing(interface):
    # An occurrence ending before its start: nothing is written, the series neither
    ics = _served(interface, "weekly@example.org.ics")
    assert "DTEND:20261110T100000Z" in ics
    ics = ics.replace("DTEND:20261110T100000Z", "DTEND:20261110T080000Z")
    with pytest.raises(RequestException) as ex:
        _updated(interface, "weekly@example.org.ics", ics)
    assert ex.value.error is err.ERROR_DAV_CALENDAR_DATA_INVALID
    assert not interface.module.written


def test_create_series_with_occurrence(interface, monkeypatch):
    created = []

    def create_event(calendar_user, calendar_key, event, organizer):
        created.append(event)
        return replace(event, key="k-new")

    monkeypatch.setattr(interface.module, "create_event", create_event)
    ics = _ics(
        _component("VEVENT", "new", "DTSTART:20261102T090000Z", "DTEND:20261102T100000Z", "RRULE:FREQ=WEEKLY"),
        _component(
            "VEVENT",
            "new",
            "RECURRENCE-ID:20261109T090000Z",
            "DTSTART:20261109T140000Z",
            "DTEND:20261109T150000Z",
        ),
    )
    interface.create_event(calendar_name="personal", object_name="client.ics", **_body(ics))
    assert [event.recurrence_id for event in created] == [None]
    ((written, key, occurrence, _),) = interface.module.written
    assert (written, key, occurrence.recurrence_id, occurrence.date_start) == (
        "update event",
        "k-new",
        _at(9, 9),
        _at(9, 14),
    )


def test_create_series_refused(interface):
    # Two series of one UID
    with pytest.raises(RequestException) as ex:
        interface.create_event(
            calendar_name="personal",
            object_name="client.ics",
            **_body(_ics(_component("VEVENT", "a", "RRULE:FREQ=DAILY"), _component("VEVENT", "a"))),
        )
    assert ex.value.error is err.ERROR_DAV_CALENDAR_OBJECT_INVALID


def test_update_series_moved_with_occurrences(interface):
    # The calendar module would move the detached occurrences with the series, under other RECURRENCE-ID
    ics = _served(interface, "weekly@example.org.ics").replace("DTSTART:20261102T090000Z", "DTSTART:20261102T080000Z")
    with pytest.raises(RequestException) as ex:
        _updated(interface, "weekly@example.org.ics", ics)
    assert ex.value.error is err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED
    assert not interface.module.written and not interface.module.deleted


def test_update_series_refused_before_deleting(interface):
    # A series ending before its start: the occurrence removed is not deleted
    ics = _OVERRIDE.sub("", _served(interface, "weekly@example.org.ics"))
    ics = ics.replace("RRULE:", "EXDATE:20261109T090000Z\r\nRRULE:").replace(
        "DTEND:20261102T100000Z", "DTEND:20261102T080000Z"
    )
    with pytest.raises(RequestException) as ex:
        _updated(interface, "weekly@example.org.ics", ics)
    assert ex.value.error is err.ERROR_DAV_CALENDAR_DATA_INVALID
    assert not interface.module.deleted


def test_update_series_keeps_slots_of_occurrences(interface):
    # The slot of a detached occurrence, in the EXDATE of the series in the database, is not served
    interface.module.rows = [replace(ROWS[1], recurrence_exceptions=[_at(9, 9)]), ROWS[0]]
    (master_written,) = _updated(interface, "weekly@example.org.ics", _served(interface, "weekly@example.org.ics"))
    assert master_written[2].recurrence_exceptions == [_at(9, 9)]


def test_update_invitation_with_occurrences_refused(interface, invitation):
    invitation_series = replace(interface.module.rows[0], recurrence_rule=ROWS[1].recurrence_rule)
    interface.module.rows = [invitation_series]
    interface._events_by_name.clear()
    ics = _with_component(
        _served(interface, "single@example.org.ics"),
        "UID:single@example.org",
        "DTSTAMP:20261101T000000Z",
        "RECURRENCE-ID:20261110T090000Z",
        "DTSTART:20261110T090000Z",
        "DTEND:20261110T100000Z",
    )
    with pytest.raises(RequestException) as ex:
        _updated(interface, "single@example.org.ics", ics)
    assert ex.value.error is err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED
    # An invitation with a detached occurrence is refused before its body is read
    interface.module.rows = [invitation_series, replace(invitation_series, key="k-detached", recurrence_id=_at(10, 9))]
    interface._events_by_name.clear()
    with pytest.raises(RequestException) as ex:
        _updated(interface, "single@example.org.ics", "not a calendar")
    assert ex.value.error is err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED
    assert not interface.module.written


def test_create_invitation_with_occurrences_refused(interface, monkeypatch):
    # The calendar module would refuse the occurrence of an invitation once its series is written
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    people = ("ORGANIZER:mailto:bob@example.org", "ATTENDEE:mailto:alice@example.org")
    ics = _ics(
        _component("VEVENT", "new", "DTSTART:20261102T090000Z", "DTEND:20261102T100000Z", "RRULE:FREQ=WEEKLY", *people),
        _component(
            "VEVENT",
            "new",
            "RECURRENCE-ID:20261109T090000Z",
            "DTSTART:20261109T140000Z",
            "DTEND:20261109T150000Z",
            *people,
        ),
    )
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="personal", object_name="client.ics", **_body(ics))
    assert ex.value.error is err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED
    assert not interface.module.written


def test_create_series_too_many_occurrences(interface, monkeypatch):
    # Each occurrence is a write of the calendar module
    created = []
    monkeypatch.setattr(interface.module, "create_event", lambda *args, **kwargs: created.append(1) or ROWS[1])
    ics = _ics(
        _component("VEVENT", "new", "DTSTART:20261102T090000Z", "DTEND:20261102T100000Z", "RRULE:FREQ=WEEKLY"),
        *(
            _component(
                "VEVENT",
                "new",
                f"RECURRENCE-ID:202611{day}T090000Z",
                f"DTSTART:202611{day}T140000Z",
                f"DTEND:202611{day}T150000Z",
            )
            for day in ("09", "16")
        ),
    )
    monkeypatch.setattr(interface_module, "MAX_EVENT_ICS_OCCURRENCES", 1)
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="personal", object_name="client.ics", **_body(ics))
    assert ex.value.error is err.ERROR_DAV_OCCURRENCES_NOT_SUPPORTED
    assert not created
    monkeypatch.setattr(interface_module, "MAX_EVENT_ICS_OCCURRENCES", 2)
    interface.create_event(calendar_name="personal", object_name="client.ics", **_body(ics))
    assert len(interface.module.written) == 2

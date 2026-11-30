"""Unit tests for InterfaceDavCalendar - the module and the serializers of the properties are fakes."""

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from app.auth.User import User
from app.interface.calendar import InterfaceDavCalendar as interface_module
from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal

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

    def get_all_owned_calendars(self, user):
        self.users.append(user)
        return self.calendars

    def get_all_events(self, calendar_user, start, end, search, key=None, expand=True, event_keys=None, uids=None):
        return self._list(ComponentType.EVENT, calendar_user, start, end, key, expand, event_keys, uids)

    def get_all_tasks(self, calendar_user, start, end, search, key=None, expand=True, event_keys=None, uids=None):
        return self._list(ComponentType.TASK, calendar_user, start, end, key, expand, event_keys, uids)

    def _list(self, component_type, calendar_user, start, end, key, expand, event_keys, uids):
        self.reads.append((component_type, calendar_user, key, expand, event_keys, uids))
        rows = [
            row
            for row in ROWS
            if key == "k-default"
            and row.component_type == component_type
            and (event_keys is None or row.key in event_keys)
            and (uids is None or row.uid in uids)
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
    assert interface.get_calendar(name) is None


# ========== Tests for the events ==========


def _reads(interface):
    return [(read[0], read[3], read[4], read[5]) for read in interface.module.reads]


def test_get_all_events_one_per_uid(interface):
    assert interface.get_all_events("personal") == {
        "k-master": {GETETAG: "k-master+k-moved"},
        "k-single": {GETETAG: "k-single"},
        "k-invited": {GETETAG: "k-invited"},
        "k-task": {GETETAG: "k-task"},
    }
    assert _reads(interface) == [(ComponentType.EVENT, False, None, None), (ComponentType.TASK, False, None, None)]
    calendar_user, key = interface.module.reads[0][1:3]
    assert (calendar_user.user, calendar_user.owner, key) == (USER, USER, "k-default")


def test_get_all_events_unknown_calendar(interface):
    assert interface.get_all_events("unknown") == {}


@pytest.mark.parametrize("calendar_name", ["personal", "k-default"])
def test_get_event_by_key_then_uid(interface, calendar_name):
    assert interface.get_event(calendar_name=calendar_name, key="k-master") == {GETETAG: "k-master+k-moved"}
    assert _reads(interface) == [
        (ComponentType.EVENT, False, ["k-master"], None),
        (ComponentType.TASK, False, ["k-master"], None),
        (ComponentType.EVENT, False, None, ["weekly@example.org"]),
        (ComponentType.TASK, False, None, ["weekly@example.org"]),
    ]


def test_get_all_events_of_keys_by_batches(interface, monkeypatch):
    monkeypatch.setattr(InterfaceDavCalendar, "_VALUES_PER_READ", 3)
    events = interface.get_all_events(calendar_name="personal", keys=["k-task", "k-moved", "unknown", "k-master"])
    assert events == {"k-task": {GETETAG: "k-task"}, "k-master": {GETETAG: "k-master+k-moved"}}
    assert [(read[2], read[3]) for read in _reads(interface)[::2]] == [
        (["k-task", "k-moved", "unknown"], None),
        (None, ["task@example.org", "weekly@example.org"]),
        (["k-master"], None),
        (None, ["weekly@example.org"]),
    ]


@pytest.mark.parametrize(
    "calendar_name, key", [("personal", "k-moved"), ("personal", "unknown"), ("k-ics", "k-master")]
)
def test_get_event_unknown(interface, calendar_name, key):
    assert interface.get_event(calendar_name=calendar_name, key=key) is None


def test_get_event_ics_from_the_rows_read(interface):
    interface.get_event(calendar_name="personal", key="k-master")
    reads = len(interface.module.reads)
    ics = interface.get_event_ics(calendar_name="personal", key="k-master")
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 2
    assert len(interface.module.reads) == reads


def test_listed_events_read_at_once(interface):
    interface.get_all_events("personal")
    for key in ("k-master", "k-single", "k-invited", "k-task"):
        interface.get_event_ics(calendar_name="personal", key=key)
    assert len(interface.module.reads) == 2
    assert interface.module.users == [USER]


def test_get_event_instances_ics_read_at_once(interface):
    interface.get_all_events(calendar_name="personal", keys=["k-master", "k-single"])
    reads = len(interface.module.reads)
    start, end = datetime(2026, 11, 1, tzinfo=_UTC), datetime(2026, 12, 1, tzinfo=_UTC)
    ics = interface.get_event_instances_ics(calendar_name="personal", key="k-master", start=start, end=end)
    assert ics.count("BEGIN:VEVENT") == 2
    assert ics.count("RECURRENCE-ID") == 2
    assert "RRULE" not in ics
    assert interface.get_event_instances_ics(calendar_name="personal", key="k-single", start=start, end=end)
    assert _reads(interface)[reads:] == [
        (ComponentType.EVENT, True, None, ["single@example.org", "weekly@example.org"]),
        (ComponentType.TASK, True, None, ["single@example.org", "weekly@example.org"]),
    ]


def test_get_event_instances_ics_without_instance(interface):
    interface.get_event(calendar_name="personal", key="k-master")
    start, end = datetime(2027, 1, 1, tzinfo=_UTC), datetime(2027, 2, 1, tzinfo=_UTC)
    assert interface.get_event_instances_ics(calendar_name="personal", key="k-master", start=start, end=end) is None


@pytest.mark.parametrize(
    "series_all_day, line",
    [(False, "RECURRENCE-ID:20261109T090000Z"), (True, "RECURRENCE-ID;VALUE=DATE:20261109")],
)
def test_get_event_instances_ics_recurrence_id_of_the_type_of_the_series(interface, monkeypatch, series_all_day, line):
    moved, master = ROWS[:2]
    rows = [replace(moved, all_day=not series_all_day), replace(master, all_day=series_all_day)]
    monkeypatch.setitem(globals(), "ROWS", rows)
    interface.get_event(calendar_name="personal", key="k-master")
    # The moved occurrence alone is in the range
    start, end = datetime(2026, 11, 9, tzinfo=_UTC), datetime(2026, 11, 12, tzinfo=_UTC)
    ics = interface.get_event_instances_ics(calendar_name="personal", key="k-master", start=start, end=end)
    assert [row for row in ics.splitlines() if row.startswith("RECURRENCE-ID")] == [line]


def test_get_event_instances_ics_recurrence_id_without_series(interface, monkeypatch):
    # An invitation to two occurrences of a series, the first one all day: each has its own type
    first = replace(ROWS[3], all_day=True)
    second = _row("k-second", "invited@example.org", 6, recurrence_id=datetime(2026, 11, 6, 9, tzinfo=_UTC))
    monkeypatch.setitem(globals(), "ROWS", [first, second])
    interface.get_event(calendar_name="personal", key="k-invited")
    start, end = datetime(2026, 11, 1, tzinfo=_UTC), datetime(2026, 12, 1, tzinfo=_UTC)
    ics = interface.get_event_instances_ics(calendar_name="personal", key="k-invited", start=start, end=end)
    assert [row for row in ics.splitlines() if row.startswith("RECURRENCE-ID")] == [
        "RECURRENCE-ID;VALUE=DATE:20261105",
        "RECURRENCE-ID:20261106T090000Z",
    ]


def test_get_event_instances_ics_end_of_the_range_excluded(interface):
    interface.get_event(calendar_name="personal", key="k-single")
    start, end = datetime(2026, 11, 1, tzinfo=_UTC), datetime(2026, 11, 3, 9, tzinfo=_UTC)
    assert interface.get_event_instances_ics(calendar_name="personal", key="k-single", start=start, end=end) is None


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

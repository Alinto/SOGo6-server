"""Unit tests for InterfaceDavCalendar - the module and the serializers of the properties are fakes."""

from dataclasses import replace
from datetime import datetime, time, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.auth.User import User, UserAnonymous
from app.interface.calendar import InterfaceDavCalendarBase as interface_module
from app.interface.calendar import InterfaceDavCalendarFreeBusy as freebusy_module
from app.interface.calendar.InterfaceDavCalendar import InterfaceDavCalendar
from app.interface.calendar.InterfaceDavCalendarApple import InterfaceDavCalendarApple
from app.interface.calendar.InterfaceDavCalendarOutlook import InterfaceDavCalendarOutlook
from app.interface.calendar.InterfaceDavCalendarThunderbird import InterfaceDavCalendarThunderbird
from app.manager.cache.CacheLock import CacheLock
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.module.calendar.freebusy.FreeBusyEngine import FreeBusyPrefs
from app.module.calendar.CalendarConst import MAX_FREEBUSY_ATTENDEES, MAX_FREEBUSY_DAYS
from app.module.calendar.attendance.AttendanceEngine import AttendanceEngine
from app.module.calendar.imip.ImipBuilder import ImipBuilder
from app.module.calendar.model.CalAttachment import CalAttachment
from app.module.calendar.model.CalAttendee import CalAttendee
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalConferenceData import CalConferenceData
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.module.calendar.model.CalEvent import CalEvent
from app.module.calendar.model.CalEventFile import CalEventFile
from app.manager.dav.protocol.model.DavFile import DavFile
from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod
from app.module.calendar.model.CalOrganizer import CalOrganizer
from app.module.calendar.model.CalRecurrenceRule import CalRecurrenceRule
from app.module.calendar.model.enums.AttendeeStatus import AttendeeStatus
from app.module.calendar.model.enums.CalendarSourceType import CalendarSourceType
from app.module.calendar.model.enums.ComponentType import ComponentType
from app.module.calendar.model.enums.EventStatus import EventStatus
from app.module.calendar.model.enums.FreeBusyType import FreeBusyType
from app.module.calendar.model.enums.RecurrenceFrequency import RecurrenceFrequency
from app.module.calendar.serializer.CalCalendarTimezoneSerializerIcal import CalCalendarTimezoneSerializerIcal
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException
from tests.test_calendar.fake_sources import FakeSources
from tests.test_calendar.fake_storage import FakeStorage

_UTC = timezone.utc
DISPLAYNAME = DavName(namespace="DAV:", name="displayname")
GETETAG = DavName(namespace="DAV:", name="getetag")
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


def _at(day, hour=0):
    return datetime(2026, 11, day, hour, tzinfo=_UTC)


def _event(key, uid, day, recurrence_id=None, recurring=False, component_type=ComponentType.EVENT):
    return CalEvent(
        key=key,
        object_name=f"{uid}.ics",
        uid=uid,
        title=key,
        component_type=component_type,
        date_start=_at(day, 9),
        date_end=_at(day, 10),
        recurrence_id=recurrence_id,
        recurrence_rule=CalRecurrenceRule(frequency=RecurrenceFrequency.WEEKLY) if recurring else None,
    )


# A weekly meeting moved on its second week, a single event, an invitation to one occurrence only, a task
EVENTS = [
    _event("k-moved", "weekly@example.org", 10, recurrence_id=_at(9, 9)),
    _event("k-master", "weekly@example.org", 2, recurring=True),
    _event("k-single", "single@example.org", 3),
    _event("k-invited", "invited@example.org", 5, recurrence_id=_at(5, 9)),
    _event("k-task", "task@example.org", 4, component_type=ComponentType.TASK),
]


class FakeModuleCalendar:
    def __init__(self, calendars):
        self.calendars = calendars
        self.users = []
        # The events created, the storage of the files and the builder of the REQUEST, which reads them again
        self.created = []
        self.storage = FakeStorage()
        self.imip_builder = RecordingImipBuilder(self)
        # The listing, the type, the user, the calendar, the bounds, expand and the names of each read
        self.reads = []
        self.events = None
        self.free_busy = []
        self.deleted = []
        self.written = []
        # The calendars shared with the user: the subscribed ones, every one the user sees, and their own names
        self.subscribed = []
        self.shared = []
        self.personal_names = {}
        # The calendar the events are read in, and the owner of the calendar of each deletion
        self.event_calendar = "k-default"
        self.deleted_owners = []
        # The answers of the user recorded, by key of the event
        self.answers = []

    def set_anyone_scope(self, scope):
        self.anyone_scope = scope

    def get_all_owned_calendars(self, user):
        self.users.append(user)
        return self.calendars

    def get_all_calendars(self, user):
        self.users.append(user)
        return self.calendars + [self.with_personal_name(user, calendar) for calendar in self.subscribed]

    def get_shared_calendars(self, user):
        return [replace(calendar, subscribed=calendar in self.subscribed) for calendar in self.shared]

    def with_personal_name(self, user, calendar):
        name = self.personal_names.get(calendar.key)
        return replace(calendar, name=name) if name else calendar

    def get_freebusy(self, target_uid, start, end, prefs, calendar_key=None):
        self.free_busy.append((target_uid, start, end, prefs.busy_off_hours, calendar_key))
        return [CalFreeBusyPeriod(date_start=_at(1, 9), date_end=_at(1, 10), fb_type=FreeBusyType.BUSY)]

    def get_all_events(self, calendar_user, start, end, search, calendar_key=None, expand=True, object_names=None):
        return self._read("listed", ComponentType.EVENT, calendar_user, calendar_key, start, end, expand, object_names)

    def get_all_tasks(self, calendar_user, start, end, search, calendar_key=None, expand=True, object_names=None):
        return self._read("listed", ComponentType.TASK, calendar_user, calendar_key, start, end, expand, object_names)

    def get_all_events_overlapping(self, calendar_user, calendar_key, start, end, expand, object_names=None):
        return self._read(
            "overlapping", ComponentType.EVENT, calendar_user, calendar_key, start, end, expand, object_names
        )

    def get_all_tasks_overlapping(self, calendar_user, calendar_key, start, end, expand, object_names=None):
        return self._read(
            "overlapping", ComponentType.TASK, calendar_user, calendar_key, start, end, expand, object_names
        )

    def delete_event(self, calendar_user, event_key):
        self.deleted.append(("event", calendar_user.user, event_key))
        self.deleted_owners.append(calendar_user.owner.uid)

    def set_attendance_status(self, calendar_user, event_key, status, sequence, recurrence_id=None):
        self.answers.append((event_key, status))

    def delete_task(self, calendar_user, task_key):
        self.deleted.append(("task", calendar_user.user, task_key))

    def build_imip_requests(self, calendar_user, event_key, domain_settings):
        return self.imip_builder.build_request(calendar_user, event_key, domain_settings)

    @staticmethod
    def build_imip_cancel(event):
        return ImipBuilder.build_cancel(event)

    @staticmethod
    def build_imip_removal_cancels(components):
        return ImipBuilder.build_removal_cancels(components)

    @staticmethod
    def build_imip_reply(event, calendar_user):
        return ImipBuilder.build_reply(event, calendar_user)

    @staticmethod
    def build_imip_decline(event, calendar_user):
        return ImipBuilder.build_decline(event, calendar_user)

    @staticmethod
    def build_imip_counter(event, calendar_user):
        return ImipBuilder.build_proposal(event, calendar_user)

    @staticmethod
    def build_imip_decline_counter(event, attendee_email):
        return ImipBuilder.build_proposal_decline(event, attendee_email)

    @staticmethod
    def keep_answers(calendar_user, stored, events):
        AttendanceEngine.keep_answers(calendar_user=calendar_user, stored=stored, events=events)

    @staticmethod
    def declined_by_removal(calendar_user, event):
        return AttendanceEngine.declined_by_removal(calendar_user=calendar_user, event=event)

    def create_event(self, calendar_user, calendar_key, event, organizer):
        self.written.append(("create event", calendar_key, event, organizer))
        created = replace(event, key="k-new")
        self.created.append(created)
        return created


    def create_task(self, calendar_user, calendar_key, task):
        self.written.append(("create task", calendar_key, task))

    def update_event(
        self,
        calendar_user,
        event_key,
        event_update,
        organizer,
        keep_attendee_changes=False,
        keep_occurrence_times=False,
    ):
        self.written.append(("update event", event_key, event_update, organizer))
        return event_update

    def update_task(self, calendar_user, task_key, task_update):
        self.written.append(("update task", task_key, task_update))

    def update_calendar(self, user, key, calendar):
        self.written.append(("update calendar", user, key, calendar))
        return calendar

    def create_calendar(self, user, cal):
        self.written.append(("create calendar", user, cal))
        return cal

    def delete_calendar(self, user, key):
        self.written.append(("delete calendar", user, key))
        return ["<default>", "bob@example.org"]

    def _read(self, listing, component_type, calendar_user, calendar_key, start, end, expand, object_names):
        self.reads.append((listing, component_type, calendar_user, calendar_key, start, end, expand, object_names))
        events = [
            event
            for event in self.events or EVENTS
            if calendar_key == self.event_calendar
            and event.component_type == component_type
            and (object_names is None or event.object_name in object_names)
        ]
        if not expand:
            return events
        # The instances of a range: a master gives one occurrence, at its start
        instances = [
            replace(event, recurrence_id=event.date_start) if event.recurrence_rule else event for event in events
        ]
        return [instance for instance in instances if start <= instance.date_start < end]


class FakeCalendarSerializer:
    def __init__(self):
        self.calendars = []

    def serialize(self, data):
        self.calendars.append(data)
        return DavProps(values={DISPLAYNAME: DavText(value=data.name)})


class FakeCalendarDeserializer:
    def __init__(self, refused=None):
        self.refused = refused
        self.updates = []

    def deserialize_with_update(self, origin, update):
        self.updates.append((origin, update))
        if self.refused:
            raise DavPropertyException(refused=self.refused)
        return replace(origin, name=update.values[DISPLAYNAME].value)


class FakeEventsSerializer:
    def serialize(self, data):
        return DavProps(values={GETETAG: DavText(value="+".join(event.key for event in data))})


class FakeUserProfile:
    def __init__(self):
        self.calendar_preferences = {}
        # The uids of the profiles read
        self.profiles = []

    def get_user_profile(self, user):
        self.profiles.append(user.uid)

    def update_folder_personal_settings(self, uid, resource, folder_id, settings, owner_key="SUBS"):
        self.renamed = (uid, resource, folder_id, settings["name"], owner_key)
        return {}

    def get_partial_user_preferences(self, uid, part):
        return {part.upper(): self.calendar_preferences}

    def add_folder_key(self, uid, folder_type, key):
        self.folders_added = (uid, folder_type, key)

    def remove_folder_key(self, uid, folder_type, key, owner_key="OWNER"):
        self.folders_removed = (uid, folder_type, key, owner_key)


class ModuleEvents(FakeSources):
    """The events of the fake calendar module as last written, the ones it created included, read again by key."""

    def __init__(self, module):
        super().__init__()
        self._module = module

    def require_event(self, user_uid, event_key):
        by_key = {event.key: event for event in [*(self._module.events or EVENTS), *self._module.created]}
        for action, key, *written in self._module.written:
            if action == "update event":
                by_key[key] = replace(written[0], key=key)
        self.events = list(by_key.values())
        return super().require_event(user_uid, event_key)


class RecordingImipBuilder(ImipBuilder):
    """The builder of the calendar module, on the events of the fake one, keeping the key of each REQUEST asked."""

    def __init__(self, module):
        super().__init__(module.storage, ModuleEvents(module))
        self.requested = []

    def build_request(self, calendar_user, event_key, domain_settings):
        self.requested.append(event_key)
        return super().build_request(calendar_user, event_key, domain_settings)


class FakeMailOutgoing:
    def __init__(self):
        self.sent = []
        self.messages = []

    def send_raw_message(self, identity, message):
        self.sent.append((message["To"], message["Subject"]))
        self.messages.append(message)


def _built(monkeypatch, interface_class=InterfaceDavCalendar):
    """Return an interface of the class of a vendor, on the fakes of the modules."""
    module = FakeModuleCalendar([DEFAULT, ICS])
    monkeypatch.setattr(interface_module, "ModuleCalendar", lambda process_setting, cache: module)
    monkeypatch.setattr(
        interface_module, "ModuleMailOutgoing", lambda user, settings, process_setting: FakeMailOutgoing()
    )
    monkeypatch.setattr(interface_module, "ModuleUserProfile", lambda process_setting, settings: FakeUserProfile())
    return interface_class(
        process_setting=None,
        user=USER,
        user_domain_settings={"MAIL_SETTINGS": {}, "CALENDAR_CONTACT_SETTINGS": {}, "USER_SOURCE": {}},
        cache=None,
        calendar_serializer=FakeCalendarSerializer(),
        calendar_deserializer=FakeCalendarDeserializer(),
        events_serializer=FakeEventsSerializer(),
        default_calendar_name="personal",
    )


@pytest.fixture
def interface(monkeypatch):
    return _built(monkeypatch)


def _timezone(calendar):
    return CalCalendarTimezoneSerializerIcal().serialize(calendar)


def _reads(interface):
    """The listing, the type, expand and the names of each read of the module."""
    return [(read[0], read[1], read[6], read[7]) for read in interface.module.reads]


# ========== Tests for get_all_calendars ==========


def test_get_all_calendars(interface):
    assert interface.get_all_calendars() == {
        "personal": DavProps(values={DISPLAYNAME: DavText(value="Personal")}),
        "k-ics": DavProps(values={DISPLAYNAME: DavText(value="Holidays")}),
    }
    assert interface.module.users == [USER]


# ========== Tests for get_calendar ==========


@pytest.mark.parametrize("name, calendar", [("personal", DEFAULT), ("k-default", DEFAULT), ("k-ics", ICS)])
def test_get_calendar(interface, name, calendar):
    assert interface.get_calendar(name) == DavProps(values={DISPLAYNAME: DavText(value=calendar.name)})
    assert interface._calendar_serializer.calendars == [calendar]


@pytest.mark.parametrize("name", ["unknown", "Personal"])
def test_get_calendar_unknown(interface, name):
    with pytest.raises(RequestException) as ex:
        interface.get_calendar(name)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


# ========== Tests for update_calendar ==========


@pytest.mark.parametrize("name", ["personal", "k-default"])
def test_update_calendar(interface, name):
    props = DavProps(values={DISPLAYNAME: DavText(value="Mine")})
    interface.update_calendar(calendar_name=name, props=props)
    assert interface._calendar_deserializer.updates == [(DEFAULT, props)]
    assert interface.module.written == [("update calendar", USER, "k-default", replace(DEFAULT, name="Mine"))]


def test_update_calendar_refused(interface):
    interface._calendar_deserializer.refused = {DISPLAYNAME: err.ERROR_DAV_PROPERTY_VALUE_INVALID}
    with pytest.raises(DavPropertyException):
        interface.update_calendar(calendar_name="personal", props=DavProps(values={DISPLAYNAME: DavText(value="")}))
    assert not interface.module.written


def test_update_unknown_calendar(interface):
    with pytest.raises(RequestException) as ex:
        interface.update_calendar(calendar_name="unknown", props=DavProps(values={DISPLAYNAME: DavText(value="Mine")}))
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND
    assert not interface.module.written


# ========== Tests for create_calendar ==========


def test_create_calendar(interface):
    interface._user_module.calendar_preferences = {"SOGO_U_TIMEZONE": "Europe/Paris"}
    components = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="supported-calendar-component-set")
    interface.create_calendar(
        name="A1-B2",
        props=DavProps(
            values={
                DISPLAYNAME: DavText(value="Work"),
                components: DavComponentSet(components=(DavComponent.VTODO,)),
            }
        ),
    )
    new = CalCalendar(
        user_uid=USER.uid, name="A1-B2", key="A1-B2", source_type=CalendarSourceType.LOCAL, timezone="Europe/Paris"
    )
    # The components are accepted without being kept: a calendar holds events and tasks
    assert interface._calendar_deserializer.updates == [(new, DavProps(values={DISPLAYNAME: DavText(value="Work")}))]
    assert interface.module.written == [("create calendar", USER, replace(new, name="Work"))]
    assert interface._user_module.folders_added == (USER.uid, "CALENDAR", "A1-B2")


def test_create_calendar_refused(interface):
    interface._calendar_deserializer.refused = {DISPLAYNAME: err.ERROR_DAV_PROPERTY_VALUE_INVALID}
    with pytest.raises(DavPropertyException):
        interface.create_calendar(name="A1-B2", props=DavProps(values={DISPLAYNAME: DavText(value="")}))
    assert not interface.module.written


# ========== Tests for delete_calendar ==========


def test_delete_calendar(interface):
    interface.delete_calendar(calendar_name="k-ics")
    assert interface.module.written == [("delete calendar", USER, "k-ics")]
    assert interface._user_module.folders_removed == ("bob@example.org", "CALENDAR", "k-ics", "SUBS")


def test_delete_calendar_shared_with_anyone_or_unknown_profile(interface):
    """The "anyone" pseudo-user has no folders, a user who never logged in no profile: the others still leave it."""
    asked = []

    def remove_folder_key(uid, folder_type, key, owner_key="OWNER"):
        asked.append(uid)
        if uid != "bob@example.org":
            raise RequestException(error=err.ERROR_USER_PROFILE_NOT_FOUND)

    shared_uids = [cs.ANYONE_TO_USER, "never-logged@example.org", "bob@example.org"]
    interface.module.delete_calendar = lambda user, key: shared_uids
    interface._user_module.remove_folder_key = remove_folder_key
    interface.delete_calendar(calendar_name="k-ics")
    assert asked == ["never-logged@example.org", "bob@example.org"]


def test_delete_unknown_calendar(interface):
    with pytest.raises(RequestException) as ex:
        interface.delete_calendar(calendar_name="unknown")
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND
    assert not interface.module.written


# ========== Tests for the events ==========


def test_get_all_events_one_per_object(interface):
    assert interface.get_all_events("personal") == {
        "weekly@example.org.ics": DavProps(values={GETETAG: DavText(value="k-master+k-moved")}),
        "single@example.org.ics": DavProps(values={GETETAG: DavText(value="k-single")}),
        "invited@example.org.ics": DavProps(values={GETETAG: DavText(value="k-invited")}),
        "task@example.org.ics": DavProps(values={GETETAG: DavText(value="k-task")}),
    }
    assert _reads(interface) == [
        ("listed", ComponentType.EVENT, False, None),
        ("listed", ComponentType.TASK, False, None),
    ]
    calendar_user, key = interface.module.reads[0][2:4]
    assert (calendar_user.user, calendar_user.owner, key) == (USER, USER, "k-default")


def test_get_all_events_unknown_calendar(interface):
    with pytest.raises(RequestException) as ex:
        interface.get_all_events("unknown")
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


@pytest.mark.parametrize("calendar_name", ["personal", "k-default"])
def test_get_event_by_name(interface, calendar_name):
    assert interface.get_event(calendar_name=calendar_name, object_name="weekly@example.org.ics") == DavProps(
        values={GETETAG: DavText(value="k-master+k-moved")}
    )
    assert _reads(interface) == [
        ("listed", ComponentType.EVENT, False, ["weekly@example.org.ics"]),
        ("listed", ComponentType.TASK, False, ["weekly@example.org.ics"]),
    ]


def test_get_event_named_by_its_client(interface):
    interface.module.events = [replace(event, object_name="Weekly.ics") for event in EVENTS[:2]] + EVENTS[2:]
    assert interface.get_event(calendar_name="personal", object_name="Weekly.ics") == DavProps(
        values={GETETAG: DavText(value="k-master+k-moved")}
    )
    assert interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics") is None
    assert "Weekly.ics" in interface.get_all_events("personal")


def test_get_all_events_of_names_read_once(interface):
    names = ["weekly@example.org.ics", "unknown.ics", "weekly@example.org.ics"]
    assert interface.get_all_events(calendar_name="personal", object_names=names) == {
        "weekly@example.org.ics": DavProps(values={GETETAG: DavText(value="k-master+k-moved")})
    }
    assert [read[3] for read in _reads(interface)] == [["unknown.ics", "weekly@example.org.ics"]] * 2


@pytest.mark.parametrize(
    "calendar_name, object_name",
    [("personal", "k-master.ics"), ("personal", "unknown.ics"), ("k-ics", "weekly@example.org.ics")],
)
def test_get_event_unknown(interface, calendar_name, object_name):
    assert interface.get_event(calendar_name=calendar_name, object_name=object_name) is None


def test_get_event_ics_from_the_events_read(interface):
    interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics")
    reads = len(interface.module.reads)
    ics = interface.get_event_ics(calendar_name="personal", object_name="weekly@example.org.ics")
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert ics.count("BEGIN:VEVENT") == 2
    assert len(interface.module.reads) == reads


@pytest.mark.parametrize(
    "interface_class, line", [(InterfaceDavCalendar, "ATTACH:"), (InterfaceDavCalendarApple, "URL:")]
)
def test_get_event_ics_link_as_the_client_shows_it(monkeypatch, interface_class, line):
    """Apple Calendar shows an ATTACH as a file to download, and a link in the URL of an event only."""
    interface = _built(monkeypatch, interface_class)
    interface.module.events = [replace(EVENTS[2], attachments=[CalAttachment(url="https://example.org/map")])]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    ics = interface.get_event_ics(calendar_name="personal", object_name="single@example.org.ics")
    assert [written for written in ics.split("\r\n") if written.endswith("https://example.org/map")] == [
        line + "https://example.org/map"
    ]


def test_listed_events_read_at_once(interface):
    interface.get_all_events("personal")
    for object_name in (
        "weekly@example.org.ics",
        "single@example.org.ics",
        "invited@example.org.ics",
        "task@example.org.ics",
    ):
        interface.get_event_ics(calendar_name="personal", object_name=object_name)
    interface.get_calendar("personal")
    assert len(interface.module.reads) == 2
    assert interface.module.users == [USER]


def test_get_event_instances_ics_read_at_once(interface):
    interface.get_all_events(
        calendar_name="personal", object_names=["weekly@example.org.ics", "single@example.org.ics"]
    )
    reads = len(interface.module.reads)
    ics = interface.get_event_instances_ics(
        calendar_name="personal", object_name="weekly@example.org.ics", start=_at(1), end=_at(30)
    )
    assert ics.count("BEGIN:VEVENT") == 2
    assert ics.count("RECURRENCE-ID") == 2
    assert "RRULE" not in ics
    assert interface.get_event_instances_ics(
        calendar_name="personal", object_name="single@example.org.ics", start=_at(1), end=_at(30)
    )
    # One reading of the instances of the events and the tasks found
    names = ["single@example.org.ics", "weekly@example.org.ics"]
    assert _reads(interface)[reads:] == [
        ("overlapping", ComponentType.EVENT, True, names),
        ("overlapping", ComponentType.TASK, True, names),
    ]
    assert interface.module.reads[-1][4:6] == (_at(1), _at(30))


def test_get_event_instances_ics_without_instance(interface):
    interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics")
    start, end = datetime(2027, 1, 1, tzinfo=_UTC), datetime(2027, 2, 1, tzinfo=_UTC)
    instances = interface.get_event_instances_ics(
        calendar_name="personal", object_name="weekly@example.org.ics", start=start, end=end
    )
    assert instances is None


@pytest.mark.parametrize(
    "series_all_day, line",
    [(False, "RECURRENCE-ID:20261109T090000Z"), (True, "RECURRENCE-ID;VALUE=DATE:20261109")],
)
def test_get_event_instances_ics_recurrence_id_of_the_type_of_the_series(interface, series_all_day, line):
    moved, master = EVENTS[:2]
    interface.module.events = [replace(moved, all_day=not series_all_day), replace(master, all_day=series_all_day)]
    interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics")
    # The moved occurrence alone is in the range
    ics = interface.get_event_instances_ics(
        calendar_name="personal", object_name="weekly@example.org.ics", start=_at(9), end=_at(12)
    )
    assert [text for text in ics.splitlines() if text.startswith("RECURRENCE-ID")] == [line]


def test_get_event_instances_ics_recurrence_id_without_series(interface):
    # An invitation to two occurrences of a series, the first one all day: each has its own type
    first = replace(EVENTS[3], all_day=True)
    second = _event("k-second", "invited@example.org", 6, recurrence_id=_at(6, 9))
    interface.module.events = [first, second]
    interface.get_event(calendar_name="personal", object_name="invited@example.org.ics")
    ics = interface.get_event_instances_ics(
        calendar_name="personal", object_name="invited@example.org.ics", start=_at(1), end=_at(30)
    )
    assert [text for text in ics.splitlines() if text.startswith("RECURRENCE-ID")] == [
        "RECURRENCE-ID;VALUE=DATE:20261105",
        "RECURRENCE-ID:20261106T090000Z",
    ]


# ========== Tests for get_all_events_matching ==========


def _matching(interface, component=None, start=None, end=None, timezone_ics=None, object_names=None):
    calendar_filter = CalendarFilter(component=component, start=start, end=end)
    return interface.get_all_events_matching(
        calendar_name="personal", calendar_filter=calendar_filter, timezone_ics=timezone_ics, object_names=object_names
    )


@pytest.mark.parametrize(
    "component, types",
    [
        (None, [ComponentType.EVENT, ComponentType.TASK]),
        (DavComponent.VEVENT, [ComponentType.EVENT]),
        (DavComponent.VTODO, [ComponentType.TASK]),
    ],
)
def test_matching_component(interface, component, types):
    _matching(interface, component, _at(1), _at(5))
    assert [read[1] for read in interface.module.reads] == types
    # The components of the events overlapping the time range
    assert {(read[0], read[4], read[5], read[6]) for read in interface.module.reads} == {
        ("overlapping", _at(1), _at(5), False)
    }


def test_matching_of_object_names(interface):
    matching = _matching(interface, "VEVENT", object_names=["single@example.org.ics", "weekly@example.org.ics"])
    assert matching == {
        "weekly@example.org.ics": DavProps(values={GETETAG: DavText(value="k-master+k-moved")}),
        "single@example.org.ics": DavProps(values={GETETAG: DavText(value="k-single")}),
    }
    assert interface.module.reads[0][7] == ["single@example.org.ics", "weekly@example.org.ics"]
    # The components found are kept for the request
    ics = interface.get_event_ics(calendar_name="personal", object_name="weekly@example.org.ics")
    assert ics.count("BEGIN:VEVENT") == 2


def test_matching_unknown_calendar(interface):
    with pytest.raises(RequestException) as ex:
        interface.get_all_events_matching(calendar_name="unknown", calendar_filter=CalendarFilter(), timezone_ics=None)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


def test_matching_time_zone_checked(interface):
    new_york = _timezone(replace(DEFAULT, timezone="America/New_York"))
    assert _matching(interface, "VEVENT", timezone_ics=new_york)
    reads = len(interface.module.reads)
    with pytest.raises(RequestException) as ex:
        _matching(interface, timezone_ics="BEGIN:VCALENDAR")
    assert ex.value.error is err.ERROR_CALENDAR_ICS_PARSE_FAILED
    assert len(interface.module.reads) == reads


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
    second = _event("k-second", "invited@example.org", 6, recurrence_id=_at(6, 9))
    interface.module.events = [EVENTS[3], second]
    interface.get_event(calendar_name="personal", object_name="invited@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="invited@example.org.ics")
    assert interface.module.deleted == [("event", USER, "k-invited"), ("event", USER, "k-second")]


@pytest.mark.parametrize(
    "read",
    [
        lambda interface: interface.get_event_ics(calendar_name="personal", object_name="single@example.org.ics"),
        lambda interface: interface.get_event_instances_ics(
            calendar_name="personal", object_name="single@example.org.ics", start=_at(1), end=_at(30)
        ),
        lambda interface: interface.delete_event(calendar_name="personal", object_name="single@example.org.ics"),
        lambda interface: interface.update_event(
            calendar_name="personal", object_name="single@example.org.ics", body=""
        ),
    ],
)
def test_event_read_before_being_found(interface, read):
    with pytest.raises(BugException):
        read(interface)
    assert not interface.module.deleted and not interface.module.written


# ========== Tests for create_event and update_event ==========


def _component(name, uid, *lines):
    return "\r\n".join([f"BEGIN:{name}", f"UID:{uid}", "DTSTAMP:20261101T000000Z", *lines, f"END:{name}"])


def _ics(*components):
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Test//EN", *components, "END:VCALENDAR", ""])


def _event_ics(uid, *lines):
    return _ics(_component("VEVENT", uid, "DTSTART:20261110T100000", "DTEND:20261110T110000", *lines))


def _series_ics(uid, *days, organizer=None):
    """A weekly series from November 2nd, then its occurrences moved two hours later, by day of their slot."""
    organized = [] if organizer is None else [f"ORGANIZER:mailto:{organizer}"]
    occurrences = [
        _component(
            "VEVENT",
            uid,
            f"RECURRENCE-ID:202611{day:02d}T090000Z",
            f"DTSTART:202611{day:02d}T110000Z",
            f"DTEND:202611{day:02d}T120000Z",
        )
        for day in days
    ]
    series = _component(
        "VEVENT", uid, "DTSTART:20261102T090000Z", "DTEND:20261102T100000Z", "RRULE:FREQ=WEEKLY", *organized
    )
    return _ics(series, *occurrences)


def _updated(interface, object_name, ics):
    interface.get_event(calendar_name="personal", object_name=object_name)
    interface.update_event(calendar_name="personal", object_name=object_name, body=ics)
    return interface.module.written


def test_create_event(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface.create_event(calendar_name="k-ics", object_name="client.ics", body=_event_ics("new", "SUMMARY:New"))
    ((written, calendar_key, event, organizer),) = interface.module.written
    assert (written, calendar_key, organizer.email) == ("create event", "k-ics", "alice@example.org")
    assert (event.uid, event.object_name, event.title) == ("new", "client.ics", "New")
    # A floating date is in the time zone of the calendar, Europe/Paris
    assert (event.date_start, event.timezone) == (_at(10, 9), "Europe/Paris")


def test_create_task(interface):
    ics = _ics(_component("VTODO", "new", "DUE:20261110T100000Z"))
    interface.create_event(calendar_name="personal", object_name="client.ics", body=ics)
    ((written, calendar_key, task),) = interface.module.written
    assert (written, calendar_key, task.object_name) == ("create task", "k-default", "client.ics")
    assert task.component_type == ComponentType.TASK


def test_create_series_with_occurrence(interface):
    interface.create_event(calendar_name="personal", object_name="client.ics", body=_series_ics("new", 9))
    created, (written, key, occurrence, _) = interface.module.written
    assert (created[0], created[2].recurrence_id) == ("create event", None)
    # As "this occurrence" of the REST API: the change of the series created for one occurrence
    assert (written, key, occurrence.recurrence_id, occurrence.date_start) == (
        "update event",
        "k-new",
        _at(9, 9),
        _at(9, 11),
    )


def test_create_invitation_with_occurrences_refused(interface):
    ics = _series_ics("new", 9, organizer="bob@example.org")
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="personal", object_name="client.ics", body=ics)
    assert ex.value.error is err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED
    assert not interface.module.written


def test_create_event_refused(interface):
    ics = _ics(_component("VEVENT", "a"), _component("VEVENT", "b"))
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="personal", object_name="client.ics", body=ics)
    assert ex.value.error is err.ERROR_CALENDAR_ICS_EVENTS_INVALID
    assert not interface.module.written


def test_create_event_unknown_calendar(interface):
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="unknown", object_name="client.ics", body=_event_ics("new"))
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


def test_update_event(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    conference = CalConferenceData(type="jitsi", url="https://meet.example.org/1")
    stored = replace(EVENTS[2], timezone="Europe/Paris", conference_data=conference)
    interface.module.events = [stored]
    ((written, key, event, organizer),) = _updated(
        interface, "single@example.org.ics", _event_ics("single@example.org", "SUMMARY:Moved")
    )
    assert (written, key, event.title, organizer.email) == ("update event", "k-single", "Moved", "alice@example.org")
    # A floating date is in the time zone of the event replaced
    assert (event.date_start, event.timezone) == (_at(10, 9), "Europe/Paris")
    # What the iCalendar does not hold is kept
    assert (event.object_name, event.conference_data) == ("single@example.org.ics", conference)
    # The components read are not changed, and read again by the next request
    assert stored.title == "k-single"
    with pytest.raises(BugException):
        interface.get_event_ics(calendar_name="personal", object_name="single@example.org.ics")


# The VTIMEZONE Outlook writes, under the Windows name of Europe/Paris
_WINDOWS_TIMEZONE = "\r\n".join([
    "BEGIN:VTIMEZONE",
    "TZID:Romance Standard Time",
    "BEGIN:STANDARD",
    "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0100",
    "END:STANDARD",
    "BEGIN:DAYLIGHT",
    "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3",
    "TZOFFSETFROM:+0100",
    "TZOFFSETTO:+0200",
    "END:DAYLIGHT",
    "END:VTIMEZONE",
])


def _rewritten_by_outlook(uid):
    """The copy of an invitation of bob as Outlook with CalDav Synchronizer writes it back once alice accepts it."""
    return _ics(_WINDOWS_TIMEZONE, _component(
        "VEVENT",
        uid,
        "DTSTART;TZID=Romance Standard Time:20261103T100000",
        "DTEND;TZID=Romance Standard Time:20261103T110000",
        "ORGANIZER;SCHEDULE-AGENT=CLIENT:mailto:bob@example.org",
        "ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE;SCHEDULE-AGENT=CLIENT:mailto:bob@example.org",
        "ATTENDEE;CN=alice@example.org;PARTSTAT=ACCEPTED;SCHEDULE-AGENT=CLIENT:mailto:alice@example.org",
        "ATTENDEE;PARTSTAT=NEEDS-ACTION;ROLE=CHAIR;RSVP=TRUE;SCHEDULE-AGENT=CLIENT:mailto:bob@example.org",
        "PRIORITY:5",
        "DESCRIPTION:bob@example.org invites you to the meeting",
    ))


def _invitation_of_bob():
    attendees = [
        CalAttendee(email="bob@example.org", status=AttendeeStatus.ACCEPTED),
        CalAttendee(email="alice@example.org", name="Alice", status=AttendeeStatus.NEEDS_ACTION, rsvp=True),
    ]
    return replace(
        EVENTS[2],
        timezone="Europe/Paris",
        description="Agenda",
        organizer=CalOrganizer(email="bob@example.org"),
        attendees=attendees,
    )


@pytest.mark.parametrize(
    "interface_class, priority, description",
    [
        (InterfaceDavCalendarOutlook, 0, "Agenda"),
        (InterfaceDavCalendar, 5, "bob@example.org invites you to the meeting"),
    ],
)
def test_update_event_of_an_invitation_read_by_the_class_of_the_client(
    monkeypatch, interface_class, priority, description
):
    """The copy of an invitation Outlook rewrites is given back what it rewrites (CalObjectDeserializerIcalOutlook),
    another client's is taken as written: the calendar module refuses its change."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface = _built(monkeypatch, interface_class)
    interface.module.events = [_invitation_of_bob()]
    ((_, _, event, _),) = _updated(interface, "single@example.org.ics", _rewritten_by_outlook("single@example.org"))
    assert (event.priority, event.description) == (priority, description)


@pytest.mark.parametrize(
    "keep_answers, answer", [(True, AttendeeStatus.ACCEPTED), (False, AttendeeStatus.NEEDS_ACTION)]
)
def test_update_event_keeps_the_answers_applied_since(interface, monkeypatch, keep_answers, answer):
    """A client writing on the version of its schedule tag keeps the answers the server applied since: the one of bob
    arrived after alice read the event (RFC 6638 section 3.2.10.1)."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    attendees = [
        CalAttendee(email="alice@example.org", status=AttendeeStatus.ACCEPTED),
        CalAttendee(email="bob@example.org", status=AttendeeStatus.ACCEPTED),
    ]
    stored = replace(EVENTS[2], organizer=CalOrganizer(email="alice@example.org"), attendees=attendees)
    interface.module.events = [stored]
    ics = _event_ics(
        "single@example.org",
        "SUMMARY:Renamed",
        "ORGANIZER:mailto:alice@example.org",
        "ATTENDEE;PARTSTAT=ACCEPTED:mailto:alice@example.org",
        "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:bob@example.org",
    )
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.update_event(
        calendar_name="personal", object_name="single@example.org.ics", body=ics, keep_answers=keep_answers
    )
    ((_, _, event, _),) = interface.module.written
    assert (event.title, event.attendance_status_for("bob@example.org")) == ("Renamed", answer)


def test_update_event_of_an_attendee_keeps_the_answers_of_the_others(interface, monkeypatch):
    """An attendee writing its copy without a schedule tag, as Thunderbird overwriting after a 412, keeps the answers of
    the other attendees the server recorded: carol answered after alice read the invitation."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    invitation = _invitation_of_bob()
    invitation.attendees.append(CalAttendee(email="carol@example.org", status=AttendeeStatus.ACCEPTED))
    interface.module.events = [invitation]
    ics = _event_ics(
        "single@example.org",
        "ORGANIZER:mailto:bob@example.org",
        "ATTENDEE;PARTSTAT=ACCEPTED:mailto:bob@example.org",
        "ATTENDEE;PARTSTAT=TENTATIVE:mailto:alice@example.org",
        "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:carol@example.org",
    )
    ((_, _, event, _),) = _updated(interface, "single@example.org.ics", ics)
    assert (event.attendance_status_for("alice@example.org"), event.attendance_status_for("carol@example.org")) == (
        AttendeeStatus.TENTATIVE,
        AttendeeStatus.ACCEPTED,
    )


@pytest.mark.parametrize(
    "interface_class, organizer, answers",
    [
        (InterfaceDavCalendarThunderbird, "bob@example.org", True),
        (InterfaceDavCalendarThunderbird, "alice@example.org", False),
        (InterfaceDavCalendar, "bob@example.org", False),
    ],
)
def test_answers_by_creation(monkeypatch, interface_class, organizer, answers):
    """Thunderbird answering the invitation of a mail creates again the copy the server delivered: its answer."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface = _built(monkeypatch, interface_class)
    interface.module.events = [replace(_invitation_of_bob(), organizer=CalOrganizer(email=organizer))]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    assert interface.answers_by_creation(calendar_name="personal", object_name="single@example.org.ics") is answers


def test_update_series_moved_with_its_occurrences(interface):
    """Thunderbird moving a series names its detached occurrences at their slots moved as much: each one is written on
    its row at the time it gives, none deleted."""
    interface.module.events = [EVENTS[1], replace(EVENTS[0], date_start=_at(9, 11), date_end=_at(9, 12))]
    series = _component(
        "VEVENT", "weekly@example.org", "DTSTART:20261102T100000Z", "DTEND:20261102T110000Z", "RRULE:FREQ=WEEKLY"
    )
    moved = _component(
        "VEVENT",
        "weekly@example.org",
        "RECURRENCE-ID:20261109T100000Z",
        "DTSTART:20261109T110000Z",
        "DTEND:20261109T120000Z",
    )
    ics = _ics(series, moved)
    written = _updated(interface, "weekly@example.org.ics", ics)
    assert [(entry[1], entry[2].recurrence_id) for entry in written] == [("k-master", None), ("k-moved", _at(9, 10))]
    assert not interface.module.deleted


def test_update_series_keeps_the_times_of_its_occurrences(monkeypatch, interface):
    """A client gives the time of each occurrence it keeps: the calendar module moves only their slots with the
    series."""
    interface.module.events = [EVENTS[1], replace(EVENTS[0], date_start=_at(9, 11), date_end=_at(9, 12))]
    kept = []

    def update_event(
        calendar_user, event_key, event_update, organizer, keep_attendee_changes=False, keep_occurrence_times=False
    ):
        kept.append(keep_occurrence_times)
        return event_update

    monkeypatch.setattr(interface.module, "update_event", update_event)
    _updated(interface, "weekly@example.org.ics", _series_ics("weekly@example.org", 9, 16))
    assert kept == [True, True, True]


def test_update_task(interface):
    ics = _ics(_component("VTODO", "task@example.org", "STATUS:COMPLETED"))
    ((written, key, task),) = _updated(interface, "task@example.org.ics", ics)
    assert (written, key, task.status) == ("update task", "k-task", EventStatus.COMPLETED)


def test_update_series_with_its_occurrences(interface):
    interface.module.events = [EVENTS[1], replace(EVENTS[0], date_start=_at(9, 11), date_end=_at(9, 12))]
    _updated(interface, "weekly@example.org.ics", _series_ics("weekly@example.org", 9, 16))
    # Each component to the calendar module, which writes what changed: a new occurrence as "this occurrence"
    assert [(written[1], written[2].recurrence_id) for written in interface.module.written] == [
        ("k-master", None),
        ("k-moved", _at(9, 9)),
        ("k-master", _at(16, 9)),
    ]
    assert not interface.module.deleted


def test_update_series_occurrence_removed(interface):
    interface.module.events = EVENTS[:2]
    _updated(interface, "weekly@example.org.ics", _series_ics("weekly@example.org"))
    # Deleted before the series is written
    assert interface.module.deleted == [("event", USER, "k-moved")]
    assert [(written[1], written[2].recurrence_id) for written in interface.module.written] == [("k-master", None)]


def _excluded(ics, day):
    """A series sent back with the slot of an occurrence in its EXDATE."""
    return ics.replace("RRULE:FREQ=WEEKLY", f"RRULE:FREQ=WEEKLY\r\nEXDATE:202611{day:02d}T090000Z")


def test_update_series_occurrence_removed_with_its_exdate(interface):
    # The user deletes an occurrence of its own series, as Thunderbird does: removed with its slot in the EXDATE
    interface.module.events = EVENTS[:2]
    _updated(interface, "weekly@example.org.ics", _excluded(_series_ics("weekly@example.org"), 9))
    assert interface.module.deleted == [("event", USER, "k-moved")]


def test_update_invitation_occurrence_removed_with_its_exdate(interface, monkeypatch):
    # An attendee removing a detached occurrence and adding its slot to the EXDATE declines it (RFC 6638 section
    # 3.2.2.3): it is kept, and the organizer receives the reply
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    organizer = CalOrganizer(email="bob@example.org")
    accepted = [CalAttendee(email="alice@example.org", status=AttendeeStatus.ACCEPTED)]
    interface.module.events = [replace(event, organizer=organizer, attendees=accepted) for event in EVENTS[:2]]
    answers = []

    def set_attendance_status(calendar_user, event_key, status, sequence, recurrence_id=None):
        answers.append((event_key, status, recurrence_id))
        return replace(interface.module.events[0], attendees=[CalAttendee(email="alice@example.org", status=status)])

    monkeypatch.setattr(interface.module, "set_attendance_status", set_attendance_status, raising=False)
    ics = _excluded(_series_ics("weekly@example.org", organizer="bob@example.org"), 9)
    _updated(interface, "weekly@example.org.ics", ics)
    assert answers == [("k-moved", AttendeeStatus.DECLINED, None)]
    assert not interface.module.deleted
    assert _sent(interface) == [("bob@example.org", "Re: k-moved")]


def test_update_invitation(interface):
    organizer = CalOrganizer(email="bob@example.org")
    interface.module.events = [replace(EVENTS[2], organizer=organizer)]
    ics = _event_ics("single@example.org", "ORGANIZER:mailto:bob@example.org", "ATTENDEE:mailto:alice@example.org")
    # The calendar module takes the answer and the reminders of the attendee
    ((written, key, event, _),) = _updated(interface, "single@example.org.ics", ics)
    assert (written, key, event.organizer) == ("update event", "k-single", organizer)


def test_update_invitation_with_occurrences(interface):
    organizer = CalOrganizer(email="bob@example.org")
    interface.module.events = [replace(event, organizer=organizer) for event in EVENTS[:2]]
    ics = _series_ics("weekly@example.org", 9, 16, organizer="bob@example.org")
    written = _updated(interface, "weekly@example.org.ics", ics)
    # Each component to the calendar module, which takes from an attendee what an attendee may change
    assert [(event[1], event[2].recurrence_id) for event in written] == [
        ("k-master", None),
        ("k-moved", _at(9, 9)),
        ("k-master", _at(16, 9)),
    ]
    assert not interface.module.deleted


def test_update_invitation_without_series(interface):
    # An invitation to two occurrences of a series only, the first one no longer received
    organizer = CalOrganizer(email="bob@example.org")
    second = _event("k-second", "invited@example.org", 6, recurrence_id=_at(6, 9))
    interface.module.events = [replace(event, organizer=organizer) for event in (EVENTS[3], second)]
    ics = _ics(
        _component(
            "VEVENT",
            "invited@example.org",
            "RECURRENCE-ID:20261106T090000Z",
            "DTSTART:20261106T090000Z",
            "DTEND:20261106T100000Z",
            "ORGANIZER:mailto:bob@example.org",
        )
    )
    written = _updated(interface, "invited@example.org.ics", ics)
    assert interface.module.deleted == [("event", USER, "k-invited")]
    assert [(event[1], event[2].recurrence_id) for event in written] == [("k-second", _at(6, 9))]


def test_update_event_of_an_invitation_beyond_the_limits(interface, monkeypatch):
    """An invitation received by mail is not checked against the limits of the server: its attendee answers it."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface.module.events = [replace(_invitation_of_bob(), date_end=_at(18, 9))]
    ics = _ics(_component(
        "VEVENT",
        "single@example.org",
        "DTSTART:20261103T090000Z",
        "DTEND:20261118T090000Z",
        "ORGANIZER:mailto:bob@example.org",
        "ATTENDEE;PARTSTAT=ACCEPTED:mailto:bob@example.org",
        "ATTENDEE;PARTSTAT=ACCEPTED:mailto:alice@example.org",
        "DESCRIPTION:Agenda",
    ))
    ((written, _, event, _),) = _updated(interface, "single@example.org.ics", ics)
    assert (written, event.attendance_status_for("alice@example.org")) == ("update event", AttendeeStatus.ACCEPTED)


def test_update_event_refused(interface):
    with pytest.raises(RequestException) as ex:
        _updated(interface, "single@example.org.ics", _event_ics("other@example.org"))
    assert ex.value.error is err.ERROR_CALENDAR_EVENT_DUPLICATE
    assert not interface.module.written


def test_update_series_refused_before_writing(interface):
    # An occurrence ending before its start: nothing written, the occurrence removed neither
    interface.module.events = [
        EVENTS[1],
        EVENTS[0],
        _event("k-third", "weekly@example.org", 16, recurrence_id=_at(16, 9)),
    ]
    ics = _series_ics("weekly@example.org", 9).replace("DTEND:20261109T120000Z", "DTEND:20261109T080000Z")
    with pytest.raises(RequestException) as ex:
        _updated(interface, "weekly@example.org.ics", ics)
    assert ex.value.error is err.ERROR_CALENDAR_END_BEFORE_START
    assert not interface.module.written and not interface.module.deleted


def test_create_series_refused_before_writing(interface):
    ics = _series_ics("new", 9).replace("DTEND:20261109T120000Z", "DTEND:20261109T080000Z")
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="personal", object_name="client.ics", body=ics)
    assert ex.value.error is err.ERROR_CALENDAR_END_BEFORE_START
    assert not interface.module.written


# ========== iMIP messages of the writes ==========


def _sent(interface):
    return interface._mail_outgoing.sent


def test_create_event_sends_request(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    ics = _event_ics(
        "meeting", "SUMMARY:Meeting", "ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:bob@example.org"
    )
    interface.create_event(calendar_name="personal", object_name="meeting.ics", body=ics)
    assert _sent(interface) == [("bob@example.org", "Invitation: Meeting")]


def test_create_event_scheduled_by_the_client(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface._user_module.calendar_preferences["SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV"] = True
    ics = _event_ics(
        "meeting", "SUMMARY:Meeting", "ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:bob@example.org"
    )
    interface.create_event(calendar_name="personal", object_name="meeting.ics", body=ics)
    assert not interface.schedules()
    assert _sent(interface) == []


def test_create_event_moved_from_another_calendar_sends_no_request(interface, monkeypatch):
    """Thunderbird moves a meeting by writing it in its new calendar, then deleting it from the old one: its attendees
    hold it, a move between calendars schedules nothing (RFC 6638 section 3.2.3)."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface.module.imip_builder._sources.moved = ["meeting"]
    ics = _event_ics(
        "meeting", "SUMMARY:Meeting", "ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:bob@example.org"
    )
    interface.create_event(calendar_name="personal", object_name="meeting.ics", body=ics)
    assert interface.module.imip_builder.requested == ["k-new"]
    assert _sent(interface) == []


@pytest.mark.parametrize(
    "sequence, sent", [("SEQUENCE:0", []), ("SEQUENCE:1", [("bob@example.org", "Invitation: Single")])]
)
def test_update_event_sends_request_of_new_revision(interface, monkeypatch, sequence, sent):
    # A client sends its whole object back on any change: a REQUEST for a new revision only
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    organizer = CalOrganizer(email="alice@example.org")
    interface.module.events = [
        replace(EVENTS[2], organizer=organizer, attendees=[CalAttendee(email="bob@example.org")])
    ]
    ics = _event_ics(
        "single@example.org",
        "SUMMARY:Single",
        sequence,
        "ORGANIZER:mailto:alice@example.org",
        "ATTENDEE:mailto:bob@example.org",
    )
    _updated(interface, "single@example.org.ics", ics)
    assert _sent(interface) == sent


def test_update_event_cancels_the_attendees_taken_off(interface, monkeypatch):
    """An attendee the organizer takes off gets a CANCEL (RFC 6638 section 3.2.1.2), the ones kept the REQUEST."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    attendees = [CalAttendee(email="bob@example.org"), CalAttendee(email="carol@example.org")]
    interface.module.events = [
        replace(EVENTS[2], organizer=CalOrganizer(email="alice@example.org"), attendees=attendees)
    ]
    ics = _event_ics(
        "single@example.org",
        "SUMMARY:Single",
        "SEQUENCE:1",
        "ORGANIZER:mailto:alice@example.org",
        "ATTENDEE:mailto:bob@example.org",
    )
    _updated(interface, "single@example.org.ics", ics)
    assert sorted(_sent(interface)) == [
        ("bob@example.org", "Invitation: Single"),
        ("carol@example.org", "Cancelled: Single"),
    ]


def test_update_series_cancels_an_attendee_taken_off_once(interface, monkeypatch):
    """An attendee taken off a series and its detached occurrence gets a single CANCEL holding both."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    organizer = CalOrganizer(email="alice@example.org")
    attendees = [CalAttendee(email="bob@example.org"), CalAttendee(email="carol@example.org")]
    interface.module.events = [
        replace(EVENTS[1], organizer=organizer, attendees=attendees),
        replace(EVENTS[0], date_start=_at(9, 11), date_end=_at(9, 12), organizer=organizer, attendees=attendees),
    ]
    kept = ("ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:bob@example.org")
    series = _component(
        "VEVENT", "weekly@example.org", "DTSTART:20261102T090000Z", "DTEND:20261102T100000Z", "RRULE:FREQ=WEEKLY", *kept
    )
    moved = _component(
        "VEVENT",
        "weekly@example.org",
        "RECURRENCE-ID:20261109T090000Z",
        "DTSTART:20261109T110000Z",
        "DTEND:20261109T120000Z",
        *kept,
    )
    _updated(interface, "weekly@example.org.ics", _ics(series, moved))
    cancels = [message for message in interface._mail_outgoing.messages if message["Subject"].startswith("Cancelled")]
    assert [message["To"] for message in cancels] == ["carol@example.org"]
    calendar = next(part for part in cancels[0].walk() if part.get_content_type() == "text/calendar")
    assert calendar.get_payload(decode=True).decode().count("BEGIN:VEVENT") == 2


def test_update_invitation_answered_sends_reply(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    organizer = CalOrganizer(email="bob@example.org")
    interface.module.events = [
        replace(EVENTS[2], organizer=organizer, attendees=[CalAttendee(email="alice@example.org")])
    ]
    ics = _event_ics(
        "single@example.org",
        "SUMMARY:k-single",
        "ORGANIZER:mailto:bob@example.org",
        "ATTENDEE;PARTSTAT=TENTATIVE:mailto:alice@example.org",
    )
    _updated(interface, "single@example.org.ics", ics)
    assert _sent(interface) == [("bob@example.org", "Re: k-single")]


def test_delete_invitation_sends_decline(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    answered = CalAttendee(email="alice@example.org", status=AttendeeStatus.ACCEPTED)
    interface.module.events = [
        replace(EVENTS[2], organizer=CalOrganizer(email="bob@example.org"), attendees=[answered])
    ]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="single@example.org.ics")
    assert _sent(interface) == [("bob@example.org", "Re: k-single")]


def test_delete_event_organized_sends_cancel(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    event = replace(
        EVENTS[2], organizer=CalOrganizer(email="alice@example.org"), attendees=[CalAttendee(email="bob@example.org")]
    )
    interface.module.events = [event]
    monkeypatch.setattr(interface.module, "delete_event", lambda calendar_user, event_key: event)
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="single@example.org.ics")
    assert _sent(interface) == [("bob@example.org", "Cancelled: k-single")]


def test_delete_event_moved_sends_nothing(interface, monkeypatch):
    """The meeting deleted from the calendar its client moves it out of is not cancelled by the calendar module (see
    CalendarSources.reaches_copies): its organizer sends nothing, no decline either, though its client lists it
    among the attendees under its main address and organizes under an alias."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    monkeypatch.setattr(USER, "extra_mail", ["a.alias@example.org"])
    event = replace(
        EVENTS[2],
        organizer=CalOrganizer(email="a.alias@example.org"),
        attendees=[CalAttendee(email="alice@example.org"), CalAttendee(email="bob@example.org")],
    )
    interface.module.events = [event]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="single@example.org.ics")
    assert interface.module.deleted == [("event", USER, "k-single")]
    assert _sent(interface) == []


@pytest.mark.parametrize("reply, answers", [(True, [("k-single", AttendeeStatus.DECLINED)]), (False, [])])
def test_delete_invitation_records_the_decline(interface, monkeypatch, reply, answers):
    """An attendee removing its copy declines, as Outlook does: the organizer reads the answer on its event, as one
    written by PUT (RFC 6638 section 3.2.2.4), unless its client asked for no reply."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    invited = replace(
        EVENTS[2], organizer=CalOrganizer(email="bob@example.org"), attendees=[CalAttendee(email="alice@example.org")]
    )
    interface.module.events = [invited]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="single@example.org.ics", reply=reply)
    assert interface.module.answers == answers
    assert interface.module.deleted == [("event", USER, "k-single")]


def test_delete_invitation_by_a_delegate_without_the_right_to_answer(interface, monkeypatch):
    """A delegate allowed to delete but not to answer still deletes: no answer is recorded."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    invited = replace(
        EVENTS[2], organizer=CalOrganizer(email="bob@example.org"), attendees=[CalAttendee(email="alice@example.org")]
    )
    interface.module.events = [invited]

    def refuse(calendar_user, event_key, status, sequence, recurrence_id=None):
        raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)

    monkeypatch.setattr(interface.module, "set_attendance_status", refuse)
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="single@example.org.ics")
    assert interface.module.deleted == [("event", USER, "k-single")]


def test_delete_invitation_refused_records_no_decline(interface, monkeypatch):
    """A delegate who may answer but not delete: the deletion is refused, and no decline reaches the organizer."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    shared = replace(DEFAULT, permissions=replace(CalendarPermissions.owner(), can_delete=False))
    interface.module.calendars = [shared]
    invited = replace(
        EVENTS[2], organizer=CalOrganizer(email="bob@example.org"), attendees=[CalAttendee(email="alice@example.org")]
    )
    interface.module.events = [invited]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="single@example.org.ics")
    assert interface.module.answers == []


def test_delete_invitation_from_outlook_sends_no_reply(monkeypatch):
    """CalDav Synchronizer sends the answer of Outlook by mail itself: the server records it, and sends no second
    one."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface = _built(monkeypatch, InterfaceDavCalendarOutlook)
    invited = replace(
        EVENTS[2], organizer=CalOrganizer(email="bob@example.org"), attendees=[CalAttendee(email="alice@example.org")]
    )
    interface.module.events = [invited]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="single@example.org.ics")
    assert interface.module.answers == [("k-single", AttendeeStatus.DECLINED)]
    assert _sent(interface) == []


@pytest.mark.parametrize("interface_class, kept", [(InterfaceDavCalendar, False), (InterfaceDavCalendarOutlook, True)])
def test_update_invitation_moved_by_the_attendee(monkeypatch, interface_class, kept):
    """Outlook lets an attendee move an invitation in its own calendar: the calendar module keeps the changes of its
    copy, which it refuses from a client of the RFCs."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface = _built(monkeypatch, interface_class)
    interface.module.events = [
        replace(EVENTS[2], organizer=CalOrganizer(email="bob@example.org"), attendees=[CalAttendee(email=USER.mail)])
    ]
    updates = []

    def update_event(
        calendar_user, event_key, event_update, organizer, keep_attendee_changes=False, keep_occurrence_times=False
    ):
        updates.append((event_key, event_update.date_start, keep_attendee_changes))
        return event_update

    monkeypatch.setattr(interface.module, "update_event", update_event)
    ics = _event_ics("single@example.org", "ORGANIZER:mailto:bob@example.org", "ATTENDEE:mailto:alice@example.org")
    _updated(interface, "single@example.org.ics", ics)
    assert updates == [("k-single", _at(10, 10), kept)]


def test_delete_invitation_without_reply(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    answered = CalAttendee(email="alice@example.org", status=AttendeeStatus.ACCEPTED)
    interface.module.events = [
        replace(EVENTS[2], organizer=CalOrganizer(email="bob@example.org"), attendees=[answered])
    ]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="single@example.org.ics", reply=False)
    assert _sent(interface) == []


# ========== Calendars shared with the user ==========

BOB_DEFAULT = CalCalendar(
    user_uid="bob@example.org", name="Bob", key="k-bob", is_default=True, source_type=CalendarSourceType.LOCAL
)
BOB_TEAM = CalCalendar(
    user_uid="bob@example.org", name="Team", key="k-team", timezone="Europe/Paris", source_type=CalendarSourceType.LOCAL
)
SHARED_TEAM = "bob_A_example_D_org_k-team"


def test_shared_calendars_subscribed_listed_after_their_owner(interface):
    interface.module.subscribed = [BOB_DEFAULT, BOB_TEAM]
    assert list(interface.get_all_calendars()) == ["personal", "k-ics", "bob_A_example_D_org_personal", SHARED_TEAM]


def test_shared_calendar_listed_with_the_own_name_of_the_user(interface):
    interface.module.subscribed = [BOB_TEAM]
    interface.module.personal_names = {"k-team": "Team of Bob"}
    assert interface.get_all_calendars()[SHARED_TEAM].values[DISPLAYNAME].value == "Team of Bob"


def test_shared_calendars_listed_are_subscribed(interface):
    interface.module.subscribed = [BOB_TEAM]
    interface.get_all_calendars()
    assert [calendar.subscribed for calendar in interface._calendar_serializer.calendars] == [None, None, True]


def test_shared_calendar_not_subscribed_found_by_its_name(interface):
    interface.module.shared = [BOB_TEAM]
    assert interface.get_calendar(SHARED_TEAM).values[DISPLAYNAME].value == "Team"
    assert interface._calendar_serializer.calendars[-1].subscribed is False


@pytest.mark.parametrize("name", ["k-team", "team", "alice_A_example_D_org_k-team", "bob@example.org_k-team"])
def test_shared_calendar_found_by_its_name_only(interface, name):
    interface.module.shared = [BOB_TEAM]
    with pytest.raises(RequestException) as ex:
        interface.get_calendar(name)
    assert ex.value.error == err.ERROR_DAV_RESOURCE_NOT_FOUND


def test_shared_calendar_read_as_its_owner(interface):
    interface.module.subscribed = [BOB_TEAM]
    interface.module.event_calendar = "k-team"
    interface.get_all_events(SHARED_TEAM)
    interface.get_all_events(SHARED_TEAM)
    calendar_user = interface.module.reads[-1][2]
    assert (calendar_user.user, calendar_user.owner.uid, calendar_user.owner.mail) == (
        USER,
        "bob@example.org",
        "bob@example.org",
    )
    assert interface.module.reads[-1][3] == "k-team"
    # The profile of the owner is read once in the request, for its mail
    assert interface._user_module.profiles == ["bob@example.org"]


def test_owned_calendar_read_as_the_user(interface):
    interface.get_all_events("personal")
    calendar_user = interface.module.reads[-1][2]
    assert (calendar_user.user, calendar_user.owner) == (USER, USER)
    assert interface._user_module.profiles == []


def test_event_created_in_shared_calendar_organized_by_its_owner(interface):
    interface.module.subscribed = [BOB_TEAM]
    interface.create_event(calendar_name=SHARED_TEAM, object_name="client.ics", body=_event_ics("new", "SUMMARY:New"))
    ((written, calendar_key, _, organizer),) = interface.module.written
    assert (written, calendar_key, organizer.email) == ("create event", "k-team", "bob@example.org")


def test_event_updated_in_shared_calendar_as_its_owner(interface):
    interface.module.subscribed = [BOB_TEAM]
    interface.module.event_calendar = "k-team"
    interface.get_event(calendar_name=SHARED_TEAM, object_name="single@example.org.ics")
    interface.update_event(
        calendar_name=SHARED_TEAM,
        object_name="single@example.org.ics",
        body=_event_ics("single@example.org", "SUMMARY:Moved"),
    )
    ((written, key, event, organizer),) = interface.module.written
    assert (written, key, event.title, organizer.email) == ("update event", "k-single", "Moved", "bob@example.org")


def test_event_deleted_in_shared_calendar_as_its_owner(interface):
    interface.module.subscribed = [BOB_TEAM]
    interface.module.event_calendar = "k-team"
    interface.get_event(calendar_name=SHARED_TEAM, object_name="single@example.org.ics")
    interface.delete_event(calendar_name=SHARED_TEAM, object_name="single@example.org.ics")
    assert interface.module.deleted == [("event", USER, "k-single")]
    assert interface.module.deleted_owners == ["bob@example.org"]


def test_event_organized_by_the_user_refused_in_shared_calendar(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface.module.subscribed = [BOB_TEAM]
    with pytest.raises(RequestException) as ex:
        interface.create_event(
            calendar_name=SHARED_TEAM,
            object_name="client.ics",
            body=_event_ics("new", "ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:carol@example.org"),
        )
    assert ex.value.error == err.ERROR_DAV_ORGANIZER_NOT_OWNER
    assert interface.module.written == []


def test_event_organized_by_the_user_not_written_over_in_shared_calendar(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface.module.subscribed = [BOB_TEAM]
    interface.module.event_calendar = "k-team"
    interface.get_event(calendar_name=SHARED_TEAM, object_name="single@example.org.ics")
    with pytest.raises(RequestException) as ex:
        interface.update_event(
            calendar_name=SHARED_TEAM,
            object_name="single@example.org.ics",
            body=_event_ics("single@example.org", "ORGANIZER:mailto:alice@example.org"),
        )
    assert ex.value.error == err.ERROR_DAV_ORGANIZER_NOT_OWNER
    assert interface.module.written == []


def test_event_organized_by_the_user_written_in_its_own_calendar(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface.create_event(
        calendar_name="personal",
        object_name="client.ics",
        body=_event_ics("new", "ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:carol@example.org"),
    )
    assert [written[0] for written in interface.module.written] == ["create event"]


def test_shared_calendar_renamed_for_the_user_only(interface):
    interface.module.subscribed = [BOB_TEAM]
    interface.update_calendar(calendar_name=SHARED_TEAM, props=DavProps(values={DISPLAYNAME: DavText(value="My team")}))
    assert interface._user_module.renamed == ("alice@example.org", "CALENDAR", "k-team", "My team", "SUBS")
    assert interface.module.written == []


COLOR = DavName(namespace="http://apple.com/ns/ical/", name="calendar-color")


def _name_and_color(origin, update):
    """Applies the name and the color a PROPPATCH sets."""
    values = {DISPLAYNAME: "name", COLOR: "color"}
    return replace(origin, **{values[name]: value.value for name, value in update.values.items()})


def test_shared_calendar_property_of_its_owner_refused(interface):
    interface.module.subscribed = [BOB_TEAM]
    interface._calendar_deserializer = MagicMock(deserialize_with_update=_name_and_color)
    props = DavProps(values={DISPLAYNAME: DavText(value="My team"), COLOR: DavText(value="#000000")})
    with pytest.raises(DavPropertyException) as ex:
        interface.update_calendar(calendar_name=SHARED_TEAM, props=props)
    assert ex.value.refused == {COLOR: err.ERROR_DAV_PROPERTY_NOT_WRITABLE}
    assert not hasattr(interface._user_module, "renamed")
    assert interface.module.written == []


def test_shared_calendar_property_sent_unchanged_accepted(interface):
    interface.module.subscribed = [replace(BOB_TEAM, color="#3B82F6")]
    interface._calendar_deserializer = MagicMock(deserialize_with_update=_name_and_color)
    props = DavProps(values={DISPLAYNAME: DavText(value="My team"), COLOR: DavText(value="#3B82F6")})
    interface.update_calendar(calendar_name=SHARED_TEAM, props=props)
    assert interface._user_module.renamed[3] == "My team"


def test_shared_calendar_order_accepted_without_being_kept(monkeypatch):
    """Apple Calendar writes the position of every calendar of the account: on a calendar shared with the user it is
    accepted, the subscription keeping only a name."""
    interface = _built(monkeypatch, InterfaceDavCalendarApple)
    interface.module.subscribed = [BOB_TEAM]
    interface._calendar_deserializer = MagicMock(
        deserialize_with_update=lambda origin, update: replace(origin, display_order=2)
    )
    order = DavName(namespace="http://apple.com/ns/ical/", name="calendar-order")
    interface.update_calendar(calendar_name=SHARED_TEAM, props=DavProps(values={order: DavText(value="2")}))
    assert not hasattr(interface._user_module, "renamed")
    assert interface.module.written == []


def test_shared_calendar_order_refused_to_another_client(interface):
    """Only the class of Apple accepts the position of a calendar it does not keep."""
    interface.module.subscribed = [BOB_TEAM]
    interface._calendar_deserializer = MagicMock(
        deserialize_with_update=lambda origin, update: replace(origin, display_order=2)
    )
    order = DavName(namespace="http://apple.com/ns/ical/", name="calendar-order")
    with pytest.raises(DavPropertyException):
        interface.update_calendar(calendar_name=SHARED_TEAM, props=DavProps(values={order: DavText(value="2")}))


def test_shared_calendar_not_subscribed_not_renamed(interface):
    interface.module.shared = [BOB_TEAM]
    with pytest.raises(RequestException) as ex:
        interface.update_calendar(
            calendar_name=SHARED_TEAM, props=DavProps(values={DISPLAYNAME: DavText(value="My team")})
        )
    assert ex.value.error == err.ERROR_CALENDAR_ACCESS_DENIED
    assert not hasattr(interface._user_module, "renamed")


# ========== Tests for get_busy_times ==========

FB_START = datetime(2038, 3, 1, tzinfo=timezone.utc)
FB_PERIOD = CalFreeBusyPeriod(
    date_start=datetime(2038, 3, 1, 9, tzinfo=timezone.utc),
    date_end=datetime(2038, 3, 1, 10, tzinfo=timezone.utc),
    fb_type=FreeBusyType.BUSY,
)
BOB_ENTRY = {"uid": "bob-uid", "emails": ["Bob@Example.org", "b.alias@example.org"], "name": "Bob"}
NO_CALENDAR_ENTRY = {"uid": "nocal", "emails": ["nocal@example.org"], "name": "No calendar"}


class FakeDirectory:
    def __init__(self, entries):
        self.entries = entries
        self.searches = []

    def search_for_all_us(self, search, user, limit=100):
        self.searches.append(search)
        # The user sources search the login too (US_FIELD_UID)
        return [
            entry
            for entry in self.entries
            if search.lower() in entry["uid"].lower() or any(search.lower() in mail.lower() for mail in entry["emails"])
        ]


def _fb_request(*attendees, organizer="mailto:alice@example.org", start="20380301T000000Z", end="20380302T000000Z"):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Test//EN", "METHOD:REQUEST", "BEGIN:VFREEBUSY", "UID:fb-1"]
    lines += ["DTSTAMP:20380101T000000Z", f"DTSTART:{start}", f"DTEND:{end}"]
    lines += [f"ORGANIZER:{organizer}"] if organizer else []
    lines += [f"ATTENDEE:{attendee}" for attendee in attendees]
    return "\r\n".join(lines + ["END:VFREEBUSY", "END:VCALENDAR"]) + "\r\n"


@pytest.fixture
def busy(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    monkeypatch.setattr(USER, "extra_mail", ["a.alias@example.org"])
    directory = FakeDirectory([BOB_ENTRY, NO_CALENDAR_ENTRY])
    monkeypatch.setattr(
        freebusy_module, "ModuleUserSource", MagicMock(init_from_domain_settings=lambda settings: directory)
    )
    asked = []

    def _get_freebusy(target_uid, start, end, prefs, calendar_key=None, addresses=frozenset()):
        asked.append((target_uid, start, end, prefs, addresses))
        return [FB_PERIOD]

    interface.module.get_freebusy = _get_freebusy
    interface.module.get_all_owned_calendars = lambda user: [] if user.uid == "nocal" else [DEFAULT]
    interface.directory = directory
    interface.asked = asked
    return interface


def _statuses(response):
    return [(recipient.address, recipient.status) for recipient in response.recipients]


def test_busy_times_self_without_directory(busy):
    response = busy.get_busy_times(_fb_request("mailto:alice@example.org"))
    assert _statuses(response) == [("mailto:alice@example.org", "2.0;Success")]
    assert busy.directory.searches == []
    assert busy.asked[0][0] == "alice@example.org"
    assert busy.asked[0][4] == frozenset({"alice@example.org", "a.alias@example.org"})


def test_busy_times_colleague_found(busy):
    response = busy.get_busy_times(_fb_request("mailto:bob@example.org"))
    assert _statuses(response) == [("mailto:bob@example.org", "2.0;Success")]
    assert busy.asked[0][0] == "bob-uid"
    assert busy.asked[0][4] == frozenset({"bob@example.org", "b.alias@example.org"})
    data = response.recipients[0].calendar_data.replace("\r\n ", "")
    assert "METHOD:REPLY" in data
    assert "ATTENDEE:mailto:bob@example.org" in data
    assert "ORGANIZER:mailto:alice@example.org" in data
    assert "FREEBUSY;FBTYPE=BUSY;VALUE=PERIOD:20380301T090000Z/20380301T100000Z" in data


def test_busy_times_colleague_case_and_alias_entry(busy):
    response = busy.get_busy_times(_fb_request("MAILTO:B.Alias@EXAMPLE.org"))
    assert _statuses(response) == [("mailto:B.Alias@EXAMPLE.org", "2.0;Success")]
    assert busy.asked[0][0] == "bob-uid"


def test_busy_times_unknown_invalid_user(busy):
    response = busy.get_busy_times(_fb_request("mailto:who@example.net"))
    assert _statuses(response) == [("mailto:who@example.net", "3.7;Invalid calendar user")]
    assert response.recipients[0].calendar_data is None
    assert busy.asked == []


def test_busy_times_other_scheme_invalid_user(busy):
    response = busy.get_busy_times(_fb_request("urn:uuid:abc"))
    assert _statuses(response) == [("urn:uuid:abc", "3.7;Invalid calendar user")]
    assert busy.directory.searches == []


def test_busy_times_without_calendar_invalid_user(busy):
    response = busy.get_busy_times(_fb_request("mailto:nocal@example.org"))
    assert _statuses(response) == [("mailto:nocal@example.org", "3.7;Invalid calendar user")]
    assert busy.asked == []


def test_busy_times_duplicates_once(busy):
    response = busy.get_busy_times(_fb_request("mailto:bob@example.org", "mailto:BOB@example.org"))
    assert _statuses(response) == [("mailto:bob@example.org", "2.0;Success")]


def test_busy_times_keeps_order(busy):
    response = busy.get_busy_times(
        _fb_request("mailto:who@example.net", "mailto:alice@example.org", "mailto:bob@example.org")
    )
    assert [address for address, _ in _statuses(response)] == [
        "mailto:who@example.net",
        "mailto:alice@example.org",
        "mailto:bob@example.org",
    ]


def test_busy_times_module_error_unavailable(busy):
    def _refuse(*args, **kwargs):
        raise RequestException(error=err.ERROR_UNKOWN)

    busy.module.get_freebusy = _refuse
    response = busy.get_busy_times(_fb_request("mailto:bob@example.org"))
    assert _statuses(response) == [("mailto:bob@example.org", "5.1;Service unavailable")]
    assert response.recipients[0].calendar_data is None


def test_busy_times_range_clamped(busy):
    response = busy.get_busy_times(_fb_request("mailto:bob@example.org", end="20380405T000000Z"))
    assert busy.asked[0][1:3] == (FB_START, datetime(2038, 3, 31, tzinfo=timezone.utc))
    assert "DTEND:20380331T000000Z" in response.recipients[0].calendar_data


def test_busy_times_target_prefs(busy):
    busy._user_module.calendar_preferences = {"SOGO_U_BUSY_OFF_HOURS": True}
    busy.get_busy_times(_fb_request("mailto:bob@example.org"))
    assert busy.asked[0][3].busy_off_hours is True


def test_busy_times_preferences_of_the_target(busy):
    preferences = {
        ("bob-uid", "user_general"): {"USER_GENERAL": {"SOGO_U_TIMEZONE": "Europe/Paris"}},
        ("bob-uid", "user_calendar_general"): {"USER_CALENDAR_GENERAL": {"SOGO_U_WORKDAY_START_TIME": "08:30"}},
        ("alice@example.org", "user_general"): {"USER_GENERAL": {"SOGO_U_TIMEZONE": "Asia/Tokyo"}},
    }
    busy._user_module.get_partial_user_preferences = lambda uid, part: preferences.get((uid, part), {})
    busy.get_busy_times(_fb_request("mailto:bob@example.org"))
    assert busy.asked[0][3] == FreeBusyPrefs(workday_start="08:30", timezone="Europe/Paris")


def test_busy_times_organizer_missing(busy):
    with pytest.raises(RequestException) as ex:
        busy.get_busy_times(_fb_request("mailto:bob@example.org", organizer=None))
    assert ex.value.error == err.ERROR_CALENDAR_FREEBUSY_INVALID_REQUEST


def test_busy_times_organizer_not_user(busy):
    with pytest.raises(RequestException) as ex:
        busy.get_busy_times(_fb_request("mailto:bob@example.org", organizer="mailto:bob@example.org"))
    assert ex.value.error == err.ERROR_DAV_ORGANIZER_NOT_OUTBOX_OWNER


def test_busy_times_organizer_alias_accepted(busy):
    response = busy.get_busy_times(_fb_request("mailto:bob@example.org", organizer="MAILTO:A.Alias@example.org"))
    assert _statuses(response) == [("mailto:bob@example.org", "2.0;Success")]


def test_busy_times_too_many_attendees_before_directory(busy):
    attendees = [f"mailto:user{index}@example.org" for index in range(MAX_FREEBUSY_ATTENDEES + 1)]
    with pytest.raises(RequestException) as ex:
        busy.get_busy_times(_fb_request(*attendees))
    assert ex.value.error == err.ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES
    assert busy.directory.searches == []


@pytest.mark.parametrize("end", ["20380301T000000Z", "20380228T000000Z"])
def test_busy_times_end_not_after_start(busy, end):
    with pytest.raises(RequestException) as ex:
        busy.get_busy_times(_fb_request("mailto:bob@example.org", end=end))
    assert ex.value.error == err.ERROR_CALENDAR_FREEBUSY_INVALID_REQUEST


# ========== Tests for get_account_freebusy_ics ==========


def test_freebusy_ifb_of_a_colleague(busy):
    """The busy time Outlook reads at its Internet free/busy address: one VFREEBUSY without METHOD, from the start
    of the day in UTC over MAX_FREEBUSY_DAYS, with the preferences and the addresses of the account."""
    data = busy.get_account_freebusy_ics("Bob@Example.org").replace("\r\n ", "")
    assert "BEGIN:VFREEBUSY" in data and "METHOD" not in data
    assert "FREEBUSY;FBTYPE=BUSY;VALUE=PERIOD:20380301T090000Z/20380301T100000Z" in data
    uid, start, end, _, addresses = busy.asked[0]
    assert (uid, addresses) == ("bob-uid", frozenset({"bob@example.org", "b.alias@example.org"}))
    assert (start.time(), start.tzinfo, end - start) == (time(0), timezone.utc, timedelta(days=MAX_FREEBUSY_DAYS))


def test_freebusy_ifb_of_the_user_itself(busy):
    busy.get_account_freebusy_ics("a.alias@example.org")
    assert busy.directory.searches == []
    assert busy.asked[0][0] == "alice@example.org"


def test_freebusy_ifb_by_login(busy):
    """The login of an account, as SOGo 5 named the address (/SOGo/dav/<login>/freebusy.ifb)."""
    busy.get_account_freebusy_ics("Bob-Uid")
    assert busy.asked[0][0] == "bob-uid"


@pytest.mark.parametrize(
    "address, organizer",
    [
        ("b.alias@example.org", "Bob@Example.org"),
        ("bob-uid", "Bob@Example.org"),
        ("a.alias@example.org", "alice@example.org"),
    ],
)
def test_freebusy_ifb_names_the_account(busy, address, organizer):
    """The busy time is published by the address of the account, whatever address or login is asked."""
    data = busy.get_account_freebusy_ics(address).replace("\r\n ", "")
    assert f"ORGANIZER:mailto:{organizer}\r\n" in data


def test_freebusy_ifb_anonymous_reads_its_domain(busy, monkeypatch):
    """The anonymous user of a domain opening its public access (see DavPublicHandler) finds the accounts of that
    domain only, by the domain of their address: an alias in it does not open an account of another domain."""
    anonymous = UserAnonymous()
    anonymous.domain = "example.org"
    monkeypatch.setattr(busy, "user", anonymous)
    busy.directory.entries.append({"uid": "carol-uid", "emails": ["carol@closed.org", "carol@example.org"]})
    busy.get_account_freebusy_ics("b.alias@example.org")
    assert busy.asked[0][0] == "bob-uid"
    with pytest.raises(RequestException) as ex:
        busy.get_account_freebusy_ics("carol@example.org")
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


@pytest.mark.parametrize("address", ["who@example.net", "nocal@example.org"])
def test_freebusy_ifb_not_found(busy, address):
    """An address of no account, or of an account without calendar, is not found, without saying which."""
    with pytest.raises(RequestException) as ex:
        busy.get_account_freebusy_ics(address)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND
    assert busy.asked == []


# ========== Tests for the files of the events (RFC 8607) ==========

_FILE = CalEventFile(key="k1", filename="a.pdf", mime_type="application/pdf", size=3)


def test_get_event_ics_writes_the_files_under_the_object(interface):
    interface.module.events = [replace(EVENTS[2], files=[_FILE])]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    url = "https://dav.example.org/dav/alice@example.org/Calendar/personal/single@example.org.ics"
    ics = interface.get_event_ics(calendar_name="personal", object_name="single@example.org.ics", object_url=url)
    assert "MANAGED-ID=k1" in ics
    assert f"{url}/k1" in ics.replace("\r\n ", "")
    assert "ATTACH" not in interface.get_event_ics(calendar_name="personal", object_name="single@example.org.ics")


def test_get_event_file(interface):
    calls = []

    def get_event_file(calendar_user, event_key, file_key):
        calls.append((calendar_user.owner.uid, event_key, file_key))
        return _FILE, b"pdf"

    interface.module.get_event_file = get_event_file
    interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics")
    found = interface.get_event_file(calendar_name="personal", object_name="weekly@example.org.ics", file_key="k1")
    assert found == DavFile(key="k1", filename="a.pdf", content_type="application/pdf", body=b"pdf")
    assert calls == [("alice@example.org", "k-master", "k1")]


def test_event_files_written_on_the_series_and_read_again(interface):
    calls = []
    new = CalEventFile(key="k2", filename="b.txt", mime_type="text/plain", size=1)
    interface.module.create_event_file = lambda **kwargs: calls.append(("add", kwargs)) or (EVENTS[1], _FILE)
    interface.module.update_event_file = lambda **kwargs: calls.append(("update", kwargs)) or (EVENTS[1], new)
    interface.module.delete_event_file = lambda **kwargs: calls.append(("remove", kwargs)) or EVENTS[1]
    name = {"calendar_name": "personal", "object_name": "weekly@example.org.ics"}
    interface.get_event(**name)
    assert interface.create_event_file(**name, data=b"pdf", filename="a.pdf", mime_type="application/pdf") == "k1"
    interface.get_event(**name)
    replaced = interface.update_event_file(**name, file_key="k1", data=b"b", filename="b.txt", mime_type="text/plain")
    assert replaced == "k2"
    interface.get_event(**name)
    interface.delete_event_file(**name, file_key="k2")
    assert [(action, kwargs["event_key"], kwargs.get("file_key")) for action, kwargs in calls] == [
        ("add", "k-master", None),
        ("update", "k-master", "k1"),
        ("remove", "k-master", "k2"),
    ]
    reads = len(interface.module.reads)
    interface.get_event(**name)
    assert len(interface.module.reads) > reads


def test_files_of_a_task_refused(interface):
    interface.get_event(calendar_name="personal", object_name="task@example.org.ics")
    with pytest.raises(RequestException) as ex:
        interface.create_event_file(
            calendar_name="personal", object_name="task@example.org.ics", data=b"x", filename="a", mime_type=""
        )
    assert ex.value.error is err.ERROR_DAV_ACTION_INVALID


def test_get_event_instances_ics_writes_the_files_under_the_object(interface):
    interface.module.events = [replace(EVENTS[2], files=[_FILE])]
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    url = "https://dav.example.org/dav/alice@example.org/Calendar/personal/single@example.org.ics"
    ics = interface.get_event_instances_ics(
        calendar_name="personal", object_name="single@example.org.ics", start=_at(1), end=_at(30), object_url=url
    )
    assert f"{url}/k1" in ics.replace("\r\n ", "")
    assert "MANAGED-ID=k1" in ics


def _object_ics(*attach_lines):
    return "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Test//EN",
            "BEGIN:VEVENT",
            "UID:single@example.org",
            "DTSTART:20261103T090000Z",
            "DTEND:20261103T100000Z",
            *attach_lines,
            "END:VEVENT",
            "END:VCALENDAR",
            "",
        ]
    )


def _with_two_files(interface, organizer):
    second = CalEventFile(key="k2", filename="b.txt", mime_type="text/plain", size=1)
    interface.module.events = [replace(EVENTS[2], files=[_FILE, second], organizer=organizer)]
    deleted = []
    interface.module.delete_event_file = lambda **kwargs: deleted.append(kwargs["file_key"])
    return deleted


@pytest.mark.parametrize(
    "attach_lines, deleted_keys",
    [
        ([], ["k1", "k2"]),
        (["ATTACH;MANAGED-ID=k1:https://h/x.ics/k1"], ["k2"]),
        (["ATTACH;MANAGED-ID=k1:https://h/x.ics/k1", "ATTACH:https://h/x.ics/k2"], []),
    ],
)
def test_update_event_removes_the_files_left_out(interface, attach_lines, deleted_keys):
    deleted = _with_two_files(interface, organizer=None)
    _updated(interface, "single@example.org.ics", _object_ics(*attach_lines))
    assert deleted == deleted_keys


def test_update_event_of_an_invitation_keeps_the_files(interface):
    deleted = _with_two_files(interface, organizer=CalOrganizer(email="bob@example.org"))
    _updated(interface, "single@example.org.ics", _object_ics())
    assert deleted == []


@pytest.mark.parametrize(
    "cited_by, deleted",
    [("RRULE:FREQ=WEEKLY", []), ("RECURRENCE-ID:20261109T090000Z", [("k-master", "k1")])],
)
def test_update_series_files_decided_by_the_series(interface, cited_by, deleted):
    moved = replace(EVENTS[0], date_start=_at(9, 11), date_end=_at(9, 12), files=[_FILE])
    interface.module.events = [replace(EVENTS[1], files=[_FILE]), moved]
    removed = []
    interface.module.delete_event_file = lambda **kwargs: removed.append((kwargs["event_key"], kwargs["file_key"]))
    attach = "ATTACH;MANAGED-ID=k1:https://h/x.ics/k1"
    ics = _series_ics("weekly@example.org", 9).replace(cited_by, f"{cited_by}\r\n{attach}")
    _updated(interface, "weekly@example.org.ics", ics)
    assert removed == deleted


def test_update_event_files_cited_read_before_the_write(interface):
    deleted = _with_two_files(interface, organizer=None)
    update_event = interface.module.update_event

    def resolving(
        calendar_user, event_key, event_update, organizer, keep_attendee_changes=False, keep_occurrence_times=False
    ):
        # The calendar module resolves what the components cite, as EventFileProcessor.take_received does
        event_update.files_cited = []
        event_update.attachments = []
        return update_event(calendar_user, event_key, event_update, organizer)

    interface.module.update_event = resolving
    ics = _object_ics("ATTACH;MANAGED-ID=k1:https://h/x.ics/k1", "ATTACH:https://h/x.ics/k2")
    _updated(interface, "single@example.org.ics", ics)
    assert deleted == []


# ========== files of the invitations ==========


def _invited(interface, monkeypatch):
    """Make the user the organizer of the weekly event, with bob as attendee."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface.module.events = [
        replace(
            EVENTS[1],
            organizer=CalOrganizer(email="alice@example.org"),
            attendees=[CalAttendee(email="bob@example.org")],
        )
    ]


def test_file_change_sends_invitation_again(interface, monkeypatch):
    """Each change of the files of an event sends its invitation again with all of them (RFC 8607 section 3.12.6),
    the object read again in its calendar."""
    _invited(interface, monkeypatch)
    interface.module.create_event_file = lambda **kwargs: (EVENTS[1], _FILE)
    name = {"calendar_name": "personal", "object_name": "weekly@example.org.ics"}
    interface.get_event(**name)
    interface.create_event_file(**name, data=b"pdf", filename="a.pdf", mime_type="application/pdf")
    assert interface.module.imip_builder.requested == ["k-master"]
    assert [to for to, _ in _sent(interface)] == ["bob@example.org"]


def test_file_change_scheduled_by_the_client(interface, monkeypatch):
    _invited(interface, monkeypatch)
    interface._user_module.calendar_preferences["SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV"] = True
    interface.module.delete_event_file = lambda **kwargs: EVENTS[1]
    name = {"calendar_name": "personal", "object_name": "weekly@example.org.ics"}
    interface.get_event(**name)
    interface.delete_event_file(**name, file_key="k1")
    assert _sent(interface) == []


def test_update_removing_files_sends_the_object_once(interface, monkeypatch):
    """A PUT of the organizer removing files sends the whole object once they are removed, not a REQUEST still
    carrying them."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    deleted = _with_two_files(interface, organizer=CalOrganizer(email="alice@example.org"))
    interface.module.events[0].attendees = [CalAttendee(email="bob@example.org")]
    _updated(
        interface,
        "single@example.org.ics",
        _object_ics("SEQUENCE:1", "ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:bob@example.org"),
    )
    assert deleted == ["k1", "k2"]
    assert interface.module.imip_builder.requested == ["k-single"]
    assert [to for to, _ in _sent(interface)] == ["bob@example.org"]


def test_created_invitation_carries_its_files(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    create = interface.module.create_event

    def create_with_file(**kwargs):
        interface.module.created.append(replace(create(**kwargs), files=[_FILE]))
        return interface.module.created[-1]

    interface.module.create_event = create_with_file
    interface.module.storage.blobs[_FILE.key] = (b"pdf", _FILE.mime_type)
    ics = _event_ics(
        "meeting", "SUMMARY:Meeting", "ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:bob@example.org"
    )
    interface.create_event(calendar_name="personal", object_name="meeting.ics", body=ics)
    (message,) = interface._mail_outgoing.messages
    assert message.get_content_type() == "multipart/mixed"


_PROPOSED_LINE = (
    'ATTENDEE;PARTSTAT=TENTATIVE;TO-ALL-PROPOSED-NEW-TIME="DTSTART:20261113T110000Z;STATUS:;":mailto:alice@example.org'
)


def test_update_invitation_proposed_sends_counter(interface, monkeypatch):
    """Apple Calendar proposes a new time by writing the copy of its attendee: the organizer gets a COUNTER, which
    carries the answer, not a REPLY."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    organizer = CalOrganizer(email="bob@example.org")
    interface.module.events = [
        replace(EVENTS[2], organizer=organizer, attendees=[CalAttendee(email="alice@example.org")])
    ]
    ics = _event_ics("single@example.org", "SUMMARY:k-single", "ORGANIZER:mailto:bob@example.org", _PROPOSED_LINE)
    _updated(interface, "single@example.org.ics", ics)
    assert _sent(interface) == [("bob@example.org", "New time proposed: k-single")]


def test_update_invitation_proposal_withdrawn_sends_nothing(interface, monkeypatch):
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    proposing = CalAttendee(email="alice@example.org", status=AttendeeStatus.TENTATIVE, proposed_date_start=_at(13, 11))
    interface.module.events = [
        replace(EVENTS[2], organizer=CalOrganizer(email="bob@example.org"), attendees=[proposing])
    ]
    ics = _event_ics(
        "single@example.org",
        "SUMMARY:k-single",
        "ORGANIZER:mailto:bob@example.org",
        "ATTENDEE;PARTSTAT=TENTATIVE:mailto:alice@example.org",
    )
    _updated(interface, "single@example.org.ics", ics)
    assert _sent(interface) == []


# ========== Tests for the lock of an event ==========


class _FakeCache:
    def __init__(self):
        self.keys = {}

    def set(self, key, value, ttl, nx=False):
        if nx and key in self.keys:
            return False
        self.keys[key] = value
        return True

    def get(self, key, expected_type):
        return self.keys.get(key)

    def delete(self, *keys):
        for key in keys:
            self.keys.pop(key, None)


def test_lock_of_an_event_by_its_uid(interface):
    """An event is locked by its UID, the one of its copies in the other calendars, whatever its name in the path."""
    interface._cache = _FakeCache()
    interface.get_event(calendar_name="personal", object_name="weekly@example.org.ics")
    with interface.lock_event(calendar_name="personal", object_name="weekly@example.org.ics"):
        assert set(interface._cache.keys) == {"calendar_event_lock:weekly@example.org"}
    assert not interface._cache.keys


def test_mails_of_a_write_sent_once_the_lock_released(interface, monkeypatch):
    """A write under the lock of its event sends its mails once it releases it: the answers of the attendees, which wait
    for the lock, never wait for the mail server."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    ics = _event_ics(
        "meeting", "SUMMARY:Meeting", "ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:bob@example.org"
    )
    with CacheLock(_FakeCache(), "calendar_event_lock:meeting"):
        interface.create_event(calendar_name="personal", object_name="meeting.ics", body=ics)
        assert _sent(interface) == []
    assert _sent(interface) == [("bob@example.org", "Invitation: Meeting")]


# ========== Thunderbird ==========

WORK = CalCalendar(user_uid="alice@example.org", name="Work", key="k-work", source_type=CalendarSourceType.LOCAL)


def _thunderbird_moving(monkeypatch, calendar_key="k-default"):
    """Return the interface of Thunderbird, and the VCALENDAR of the meeting single@example.org moved to November 10th,
    which the user organizes in its calendar of key calendar_key, bob having accepted it, and moves to its calendar
    Work. An event the fake calendar module creates is then read in its calendar."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    interface = _built(monkeypatch, InterfaceDavCalendarThunderbird)
    accepted = CalAttendee(email="bob@example.org", status=AttendeeStatus.ACCEPTED)
    interface.module.calendars.append(WORK)
    interface.module.events = [
        replace(EVENTS[2], organizer=CalOrganizer(email="alice@example.org"), attendees=[accepted])
    ]
    interface.module.event_calendar = calendar_key
    # Held in the calendar it leaves at the same SEQUENCE, the meeting created as it is there sends nothing
    interface.module.imip_builder._sources.moved = ["single@example.org"]
    create = interface.module.create_event

    def create_and_read(calendar_user, calendar_key, event, organizer):
        created = create(calendar_user, calendar_key, event, organizer)
        interface.module.events = [created]
        interface.module.event_calendar = calendar_key
        return created

    monkeypatch.setattr(interface.module, "create_event", create_and_read)
    ics = _event_ics("single@example.org", "ORGANIZER:mailto:alice@example.org", "ATTENDEE:mailto:bob@example.org")
    return interface, ics


def test_thunderbird_moved_event_created_as_it_was_then_replaced(monkeypatch):
    """Thunderbird moves a meeting by creating it in its new calendar with the changes made in moving it, its SEQUENCE
    kept: created as it is in the calendar it leaves, it is then replaced by the VCALENDAR received, the answers
    applied since kept, so that its changes reach the attendees as by a PUT (see CalendarSources.reaches_copies)."""
    interface, ics = _thunderbird_moving(monkeypatch)
    interface.create_event(calendar_name="k-work", object_name="single@example.org.ics", body=ics)
    created, updated = interface.module.written
    assert created[:2] == ("create event", "k-work") and created[2].date_start == EVENTS[2].date_start
    assert updated[:2] == ("update event", "k-new") and updated[2].date_start.day == 10
    assert updated[2].attendance_status_for("bob@example.org") == AttendeeStatus.ACCEPTED


@pytest.mark.parametrize(
    "calendar_key",
    [
        # Under no other name
        "k-elsewhere",
        # The mirror of a subscription holds the events of another calendar
        "k-ics",
    ],
)
def test_thunderbird_event_not_moved_created_as_received(monkeypatch, calendar_key):
    interface, ics = _thunderbird_moving(monkeypatch, calendar_key=calendar_key)
    interface.create_event(calendar_name="k-work", object_name="single@example.org.ics", body=ics)
    ((written, key, event, _),) = interface.module.written
    assert (written, key, event.date_start.day) == ("create event", "k-work", 10)


def test_thunderbird_move_refused_leaves_the_event_where_it_was(monkeypatch):
    """The VCALENDAR received refused as by a PUT of the object, its copy created is deleted, without answer nor
    cancellation: the event stays in the calendar Thunderbird moves it out of."""
    interface, ics = _thunderbird_moving(monkeypatch)

    def refused(
        calendar_user, event_key, event_update, organizer, keep_attendee_changes=False, keep_occurrence_times=False
    ):
        raise RequestException(error=err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED)

    monkeypatch.setattr(interface.module, "update_event", refused)
    with pytest.raises(RequestException) as ex:
        interface.create_event(calendar_name="k-work", object_name="single@example.org.ics", body=ics)
    assert ex.value.error is err.ERROR_CALENDAR_OCCURRENCES_NOT_SUPPORTED
    assert interface.module.deleted == [("event", USER, "k-new")]
    assert _sent(interface) == []


def test_delete_invitation_by_a_delegate_without_the_right_to_answer_sends_no_reply(interface, monkeypatch):
    """The answer refused, no REPLY declines the invitation for its owner: the delegate deletes it only."""
    monkeypatch.setattr(USER, "mail", "alice@example.org")
    invited = replace(
        EVENTS[2], organizer=CalOrganizer(email="bob@example.org"), attendees=[CalAttendee(email="alice@example.org")]
    )
    interface.module.events = [invited]

    def refuse(calendar_user, event_key, status, sequence, recurrence_id=None):
        raise RequestException(error=err.ERROR_CALENDAR_ACCESS_DENIED)

    monkeypatch.setattr(interface.module, "set_attendance_status", refuse)
    interface.get_event(calendar_name="personal", object_name="single@example.org.ics")
    interface.delete_event(calendar_name="personal", object_name="single@example.org.ics")
    assert _sent(interface) == []

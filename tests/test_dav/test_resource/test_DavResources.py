"""Unit tests for the resources of the DAV tree: properties and members."""

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from app.auth.User import ModuleAccess, User
from app.dav.resource import DavCalendarObjectResource as object_resource_module
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavContent import DavContent
from app.dav.resource.DavAddressBookHomeResource import DavAddressBookHomeResource
from app.dav.resource.DavCalendarFileResource import DavCalendarFileResource
from app.dav.resource.DavCalendarHomeResource import DavCalendarHomeResource
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.dav.resource.DavFreeBusyResource import DavFreeBusyResource
from app.dav.resource.DavPrincipalResource import DavPrincipalResource
from app.dav.resource.DavRootResource import DavRootResource
from app.dav.resource.DavScheduleInboxResource import DavScheduleInboxResource
from app.dav.resource.DavScheduleOutboxResource import DavScheduleOutboxResource
from app.dav.serializer.UserSerializerDavProps import UserSerializerDavProps
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavFile import DavFile
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.manager.dav.protocol.model.DavScheduleRecipient import DavScheduleRecipient
from app.manager.dav.protocol.model.DavScheduleResponse import DavScheduleResponse
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.module.calendar.CalendarConst import MAX_EVENT_ICS_BYTES
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

PRINCIPAL = "/dav/alice@example.org/"
ALIAS_PRINCIPAL = "/dav/alice@example.org!work/"
COLLECTION = DavName(namespace="DAV:", name="collection")
CURRENT_USER_PRINCIPAL = DavName(namespace="DAV:", name="current-user-principal")
PRINCIPAL_URL = DavName(namespace="DAV:", name="principal-URL")
ADDRESSBOOK_HOME_SET = DavName(namespace="urn:ietf:params:xml:ns:carddav", name="addressbook-home-set")
DEFAULT_CALENDAR = DavProps(values={DavName(namespace="DAV:", name="displayname"): DavText(value="Personal")})
WORK_CALENDAR = DavProps(
    values={
        DavName(namespace="DAV:", name="displayname"): DavText(value="Work"),
        DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-timezone"): DavText(value="VTIMEZONE"),
    }
)
CALENDAR_DATA = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-data")
SUPPORTED_REPORT_SET = DavName(namespace="DAV:", name="supported-report-set")
EXPAND_PROPERTY = DavName(namespace="DAV:", name="expand-property")
OBJECT_REPORTS = DavReportSet(
    reports=(
        DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-multiget"),
        DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-query"),
        EXPAND_PROPERTY,
    )
)
QUERY = CalendarQueryRequest(
    propfind=PropfindRequest(kind=PropfindKind.ALLPROP),
    calendar_filter=CalendarFilter(component=DavComponent.VEVENT),
    timezone="BEGIN:VCALENDAR",
)
EVENT = DavProps(
    values={
        DavName(namespace="DAV:", name="getcontenttype"): DavText(value="text/calendar; charset=utf-8"),
        DavName(namespace="DAV:", name="getetag"): DavText(value='"v1"'),
    }
)


class FakeCalendarInterface:
    def __init__(self, calendars=None, objects=None, error=None):
        self.calendars = calendars or {}
        self.objects = objects or {}
        self.error = error
        self.listed = []
        self.named = []
        self.queries = []
        self.read = []
        self.urls = []
        self.deleted = []
        self.written = []
        # Whether the server sends the invitations of the user, which gives it its scheduling collections
        self.scheduling = False

    def schedules(self):
        return self.scheduling

    def get_busy_times(self, text):
        self.read.append(text)
        return DavScheduleResponse(
            recipients=(
                DavScheduleRecipient(address="mailto:bob@example.org", status="2.0;Success", calendar_data="FB"),
            )
        )

    def get_all_calendars(self):
        return self.calendars

    def get_all_events(self, calendar_name, object_names=None):
        if object_names is None:
            self.listed.append(calendar_name)
            return self.objects
        self.named.append(object_names)
        return {object_name: self.objects[object_name] for object_name in object_names if object_name in self.objects}

    def get_all_events_matching(self, calendar_name, calendar_filter, timezone_ics, object_names=None):
        self.queries.append((calendar_name, calendar_filter, timezone_ics, object_names))
        return self.objects

    def get_event_instances_ics(self, calendar_name, object_name, start, end, object_url=None):
        self.urls.append(object_url)
        return f"INSTANCES {object_name} {start.year}-{end.year}"

    def get_event_ics(self, calendar_name, object_name, object_url=None):
        self.read.append(object_name)
        self.urls.append(object_url)
        return f"VCALENDAR {calendar_name} {object_name}"

    def get_freebusy_ics(self, calendar_name, start, end, objects):
        return f"VFREEBUSY {calendar_name} {start.year}-{end.year} {objects}"

    def delete_event(self, calendar_name, object_name, reply=True):
        self._refuse()
        self.deleted.append((calendar_name, object_name))
        self.reply = reply

    def create_event(self, calendar_name, object_name, body):
        self._refuse()
        self.written.append(("create", calendar_name, object_name, body))

    def update_event(self, calendar_name, object_name, body, keep_answers=False):
        self._refuse()
        self.written.append(("update", calendar_name, object_name, body))
        self.kept_answers = keep_answers

    def update_calendar(self, calendar_name, props):
        self._refuse()
        self.written.append(("properties", calendar_name, props))

    def _refuse(self):
        if self.error is not None:
            raise RequestException(error=self.error)


def _user():
    user = User("alice@example.org", "secret", cn="Alice Martin")
    user.mail = "alice@example.org"
    return user


USER = _user()
ACCOUNT = DavAccount(user=USER, alias=None, root="/dav/")

# ========== Tests for DavRootResource ==========


def test_root():
    root = DavRootResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert root.path == "/dav/"
    assert root.properties() == {
        DavName(namespace="DAV:", name="resourcetype"): DavResourceType(types=(COLLECTION,)),
        CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(DavHref(path=PRINCIPAL),)),
        SUPPORTED_REPORT_SET: DavReportSet(reports=(EXPAND_PROPERTY,)),
    }
    assert [child.path for child in root.children()] == [PRINCIPAL]


# ========== Tests for DavPrincipalResource ==========


def test_principal():
    principal = DavPrincipalResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert principal.path == PRINCIPAL
    assert principal.properties() == {
        DavName(namespace="DAV:", name="resourcetype"): DavResourceType(
            types=(COLLECTION, DavName(namespace="DAV:", name="principal"))
        ),
        CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(DavHref(path=PRINCIPAL),)),
        SUPPORTED_REPORT_SET: DavReportSet(reports=(EXPAND_PROPERTY,)),
        PRINCIPAL_URL: DavHrefs(hrefs=(DavHref(path=PRINCIPAL),)),
        DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-home-set"): DavHrefs(
            hrefs=(DavHref(path=PRINCIPAL + "Calendar/"),)
        ),
        ADDRESSBOOK_HOME_SET: DavHrefs(hrefs=(DavHref(path=PRINCIPAL + "Contacts/"),)),
        **UserSerializerDavProps().serialize(USER).values,
    }
    assert [child.path for child in principal.children()] == [PRINCIPAL + "Calendar/", PRINCIPAL + "Contacts/"]


def test_principal_schedule_urls():
    interface = FakeCalendarInterface()
    interface.scheduling = True
    properties = DavPrincipalResource(account=ACCOUNT, calendar_interface=interface).properties()
    assert properties[DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-outbox-URL")] == DavHrefs(
        hrefs=(DavHref(path=PRINCIPAL + "Calendar/outbox/"),)
    )
    assert properties[DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-inbox-URL")] == DavHrefs(
        hrefs=(DavHref(path=PRINCIPAL + "Calendar/inbox/"),)
    )


def test_principal_without_scheduling_no_urls():
    properties = DavPrincipalResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface()).properties()
    assert DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-outbox-URL") not in properties
    assert DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-inbox-URL") not in properties


def _access(calendar=True, contact=True):
    access = ModuleAccess()
    access.calendar, access.contact = calendar, contact
    return access


def test_principal_without_the_calendar_module():
    """A user refused the calendar module (SOGO_D_MODULE_ACCESS, US_MODULE_ACCESS) is given neither the home of the
    calendars nor the scheduling collections."""
    interface = FakeCalendarInterface()
    interface.scheduling = True
    account = replace(ACCOUNT, access=_access(calendar=False))
    principal = DavPrincipalResource(account=account, calendar_interface=interface)
    properties = principal.properties()
    assert not {
        DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-home-set"),
        DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-outbox-URL"),
        DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-inbox-URL"),
    } & set(properties)
    assert properties[ADDRESSBOOK_HOME_SET] == DavHrefs(hrefs=(DavHref(path=PRINCIPAL + "Contacts/"),))
    assert [child.path for child in principal.children()] == [PRINCIPAL + "Contacts/"]


def test_principal_without_the_contact_module():
    account = replace(ACCOUNT, access=_access(contact=False))
    principal = DavPrincipalResource(account=account, calendar_interface=FakeCalendarInterface())
    assert ADDRESSBOOK_HOME_SET not in principal.properties()
    assert [child.path for child in principal.children()] == [PRINCIPAL + "Calendar/"]


# ========== Tests for the scheduling collections ==========


def test_outbox_properties():
    outbox = DavScheduleOutboxResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert outbox.path == PRINCIPAL + "Calendar/outbox/"
    properties = outbox.properties()
    assert properties[DavName(namespace="DAV:", name="resourcetype")] == DavResourceType(
        types=(COLLECTION, DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-outbox"))
    )
    assert properties[DavName(namespace="DAV:", name="current-user-privilege-set")] == DavPrivilegeSet(
        privileges=(
            DavPrivilege(name=DavName(namespace="DAV:", name="read")),
            DavPrivilege(name=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-send-freebusy")),
        )
    )
    assert not outbox.children()
    assert not outbox.has_content()


def test_outbox_components():
    """The Apple clients ask the busy time of the attendees only to an outbox holding VFREEBUSY."""
    properties = DavScheduleOutboxResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface()).properties()
    assert properties[DavName(namespace="urn:ietf:params:xml:ns:caldav", name="supported-calendar-component-set")] == (
        DavComponentSet(components=(DavComponent.VFREEBUSY,))
    )


def test_outbox_max_attendees():
    properties = DavScheduleOutboxResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface()).properties()
    assert properties[DavName(namespace="urn:ietf:params:xml:ns:caldav", name="max-attendees-per-instance")] == (
        DavText(value="100")
    )


def test_outbox_methods_hold_post():
    outbox = DavScheduleOutboxResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert outbox.methods() == frozenset({"ACL", "OPTIONS", "PROPFIND", "PROPPATCH", "REPORT", "POST"})


def test_outbox_post_answers_busy_times():
    interface = FakeCalendarInterface()
    outbox = DavScheduleOutboxResource(account=ACCOUNT, calendar_interface=interface)
    body = outbox.post(body="BEGIN:VCALENDAR\r\n".encode(), media_type="text/calendar", charset=None)
    assert interface.read == ["BEGIN:VCALENDAR\r\n"]
    assert b"<C:request-status>2.0;Success</C:request-status>" in body
    assert b"<C:calendar-data>FB</C:calendar-data>" in body


@pytest.mark.parametrize(
    "body, media_type, charset, error",
    [
        (b"{}", "application/json", None, err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED),
        (b"BEGIN:VCALENDAR", "text/calendar", "iso-8859-1", err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED),
        (b"X" * (MAX_EVENT_ICS_BYTES + 1), "text/calendar", None, err.ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE),
        (b"\xff\xfe", "text/calendar", "utf-8", err.ERROR_DAV_CALENDAR_DATA_INVALID),
    ],
)
def test_outbox_post_body_refused(body, media_type, charset, error):
    interface = FakeCalendarInterface()
    outbox = DavScheduleOutboxResource(account=ACCOUNT, calendar_interface=interface)
    with pytest.raises(RequestException) as ex:
        outbox.post(body=body, media_type=media_type, charset=charset)
    assert ex.value.error is error
    assert not interface.read


def test_inbox_properties():
    inbox = DavScheduleInboxResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert inbox.path == PRINCIPAL + "Calendar/inbox/"
    properties = inbox.properties()
    assert properties[DavName(namespace="DAV:", name="resourcetype")] == DavResourceType(
        types=(COLLECTION, DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-inbox"))
    )
    assert properties[DavName(namespace="DAV:", name="current-user-privilege-set")] == DavPrivilegeSet(
        privileges=(DavPrivilege(name=DavName(namespace="DAV:", name="read")),)
    )
    assert "POST" not in inbox.methods()
    assert not inbox.children()


def _caldav_privilege(name):
    return DavPrivilege(name=DavName(namespace="urn:ietf:params:xml:ns:caldav", name=name))


def test_outbox_supported_privileges():
    properties = DavScheduleOutboxResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface()).properties()
    assert properties[DavName(namespace="DAV:", name="supported-privilege-set")] == DavSupportedPrivilegeSet(
        privileges=(
            DavSupportedPrivilege(
                privilege=DavPrivilege(name=DavName(namespace="DAV:", name="read")), description="Read the outbox"
            ),
            DavSupportedPrivilege(
                privilege=_caldav_privilege("schedule-send"),
                description="Send scheduling messages",
                contained=(
                    DavSupportedPrivilege(
                        privilege=_caldav_privilege("schedule-send-invite"),
                        description="Send the scheduling messages of an organizer",
                    ),
                    DavSupportedPrivilege(
                        privilege=_caldav_privilege("schedule-send-reply"),
                        description="Send the replies of an attendee",
                    ),
                    DavSupportedPrivilege(
                        privilege=_caldav_privilege("schedule-send-freebusy"),
                        description="Ask the busy time of calendar users",
                    ),
                ),
            ),
        )
    )


def test_inbox_supported_privileges():
    inbox = DavScheduleInboxResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert inbox.properties()[DavName(namespace="DAV:", name="supported-privilege-set")] == DavSupportedPrivilegeSet(
        privileges=(
            DavSupportedPrivilege(
                privilege=DavPrivilege(name=DavName(namespace="DAV:", name="read")), description="Read the inbox"
            ),
            DavSupportedPrivilege(
                privilege=_caldav_privilege("schedule-deliver"),
                description="Receive scheduling messages",
                contained=(
                    DavSupportedPrivilege(
                        privilege=_caldav_privilege("schedule-deliver-invite"),
                        description="Receive the scheduling messages of an organizer",
                    ),
                    DavSupportedPrivilege(
                        privilege=_caldav_privilege("schedule-deliver-reply"),
                        description="Receive the replies of an attendee",
                    ),
                    DavSupportedPrivilege(
                        privilege=_caldav_privilege("schedule-query-freebusy"),
                        description="Be asked for busy time",
                    ),
                ),
            ),
        )
    )


@pytest.mark.parametrize("scheduling", [True, False])
def test_boxes_schedule_like_the_user(scheduling):
    interface = FakeCalendarInterface()
    interface.scheduling = scheduling
    assert DavScheduleOutboxResource(account=ACCOUNT, calendar_interface=interface).schedules() is scheduling
    assert DavScheduleInboxResource(account=ACCOUNT, calendar_interface=interface).schedules() is scheduling


def test_inbox_object_reports_answer_nothing():
    inbox = DavScheduleInboxResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert inbox.properties()[SUPPORTED_REPORT_SET] == OBJECT_REPORTS
    assert inbox.resources_matching(QUERY) == []
    assert inbox.resources_named((DavHref(path=PRINCIPAL + "Calendar/inbox/event.ics"),)) == {}


def test_home_lists_the_outbox():
    """The Apple clients find the scheduling outbox in the home only; the inbox, empty, is not listed."""
    interface = FakeCalendarInterface({"personal": DEFAULT_CALENDAR})
    interface.scheduling = True
    home = DavCalendarHomeResource(account=ACCOUNT, calendar_interface=interface)
    assert [child.path for child in home.children()] == [
        PRINCIPAL + "Calendar/personal/",
        PRINCIPAL + "Calendar/outbox/",
    ]


# ========== Tests for the homes ==========


def test_homes():
    for home, name in (
        (DavCalendarHomeResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface()), "Calendar"),
        (DavAddressBookHomeResource(account=ACCOUNT), "Contacts"),
    ):
        assert home.path == f"{PRINCIPAL}{name}/"
        assert home.properties() == {
            DavName(namespace="DAV:", name="resourcetype"): DavResourceType(types=(COLLECTION,)),
            CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(DavHref(path=PRINCIPAL),)),
            SUPPORTED_REPORT_SET: DavReportSet(reports=(EXPAND_PROPERTY,)),
            DavName(namespace="DAV:", name="displayname"): DavText(value=name),
        }
        assert not home.children()


def test_calendar_home_lists_calendars():
    interface = FakeCalendarInterface({"personal": DEFAULT_CALENDAR, "k-work": WORK_CALENDAR})
    home = DavCalendarHomeResource(account=ACCOUNT, calendar_interface=interface)
    assert [child.path for child in home.children()] == [
        PRINCIPAL + "Calendar/personal/",
        PRINCIPAL + "Calendar/k-work/",
    ]


# ========== Tests for DavCalendarResource ==========


def test_calendar():
    calendar = DavCalendarResource(
        account=ACCOUNT, name="k-work", properties=WORK_CALENDAR, calendar_interface=FakeCalendarInterface()
    )
    assert calendar.path == PRINCIPAL + "Calendar/k-work/"
    read_free_busy = DavPrivilege(name=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="read-free-busy"))
    assert calendar.properties() == {
        DavName(namespace="DAV:", name="resourcetype"): DavResourceType(
            types=(COLLECTION, DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar"))
        ),
        CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(DavHref(path=PRINCIPAL),)),
        **WORK_CALENDAR.values,
        DavName(namespace="DAV:", name="supported-privilege-set"): DavSupportedPrivilegeSet(
            privileges=(
                DavSupportedPrivilege(
                    privilege=DavPrivilege(name=DavName(namespace="DAV:", name="read")),
                    description="Read the calendar and its objects",
                    contained=(DavSupportedPrivilege(privilege=read_free_busy, description="Read the free busy time"),),
                ),
                DavSupportedPrivilege(
                    privilege=DavPrivilege(name=DavName(namespace="DAV:", name="write")),
                    description="Write the calendar and its objects",
                    contained=(
                        DavSupportedPrivilege(
                            privilege=DavPrivilege(name=DavName(namespace="DAV:", name="write-properties")),
                            description="Write the properties of the calendar",
                        ),
                        DavSupportedPrivilege(
                            privilege=DavPrivilege(name=DavName(namespace="DAV:", name="write-content")),
                            description="Replace an object",
                        ),
                        DavSupportedPrivilege(
                            privilege=DavPrivilege(name=DavName(namespace="DAV:", name="bind")),
                            description="Add an object",
                        ),
                        DavSupportedPrivilege(
                            privilege=DavPrivilege(name=DavName(namespace="DAV:", name="unbind")),
                            description="Remove an object",
                        ),
                    ),
                ),
            )
        ),
        SUPPORTED_REPORT_SET: DavReportSet(
            reports=(DavName(namespace="urn:ietf:params:xml:ns:caldav", name="free-busy-query"),)
            + OBJECT_REPORTS.reports
        ),
    }
    assert not calendar.children()
    assert calendar.content() is None
    assert calendar.methods() == frozenset({"ACL", "OPTIONS", "PROPFIND", "PROPPATCH", "REPORT"})


def test_calendar_free_busy():
    calendar = DavCalendarResource(
        account=ACCOUNT, name="personal", properties=DavProps(), calendar_interface=FakeCalendarInterface()
    )
    start, end = datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert calendar.free_busy_ics(start=start, end=end, objects=True) == "VFREEBUSY personal 2026-2027 True"


def test_calendar_lists_objects():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT, "k-task.ics": EVENT})
    calendar = DavCalendarResource(
        account=ACCOUNT, name="personal", properties=DavProps(), calendar_interface=interface
    )
    assert [child.path for child in calendar.children()] == [
        PRINCIPAL + "Calendar/personal/k-event.ics",
        PRINCIPAL + "Calendar/personal/k-task.ics",
    ]
    assert interface.listed == ["personal"]


def test_calendar_resources_named_read_for_their_names():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT, "k-task.ics": EVENT})
    calendar = DavCalendarResource(
        account=ACCOUNT, name="personal", properties=DavProps(), calendar_interface=interface
    )
    paths = (
        PRINCIPAL + "Calendar/personal/",
        PRINCIPAL + "Calendar/personal/k-event.ics",
        PRINCIPAL + "Calendar/personal/unknown.ics",
        PRINCIPAL + "Calendar/k-work/k-task.ics",
        PRINCIPAL + "Calendar/personal/k-task",
    )
    named = calendar.resources_named(tuple(DavHref(path=path) for path in paths))
    assert list(named) == [PRINCIPAL + "Calendar/personal/k-event.ics"]
    assert interface.named == [["k-event.ics", "unknown.ics"]]
    assert not interface.listed


# ========== Tests for DavCalendarObjectResource ==========


def _calendar_object(interface):
    return DavCalendarObjectResource(
        account=ACCOUNT,
        calendar_name="personal",
        object_name="k-event.ics",
        properties=EVENT,
        calendar_interface=interface,
    )


def test_calendar_object():
    calendar_object = _calendar_object(FakeCalendarInterface(objects={"k-event.ics": EVENT}))
    assert calendar_object.path == PRINCIPAL + "Calendar/personal/k-event.ics"
    assert calendar_object.properties() == {
        DavName(namespace="DAV:", name="resourcetype"): DavResourceType(types=()),
        CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(DavHref(path=PRINCIPAL),)),
        **EVENT.values,
        SUPPORTED_REPORT_SET: OBJECT_REPORTS,
        DavName(namespace="DAV:", name="getcontentlength"): DavText(value=str(len(b"VCALENDAR personal k-event.ics"))),
    }
    assert calendar_object.methods() == frozenset(
        {"ACL", "DELETE", "GET", "HEAD", "OPTIONS", "POST", "PROPFIND", "PROPPATCH", "PUT", "REPORT"}
    )
    assert not calendar_object.children()
    assert calendar_object.content() == DavContent(
        body=b"VCALENDAR personal k-event.ics", content_type="text/calendar; charset=utf-8", etag='"v1"'
    )


def test_calendar_object_content_with_its_schedule_tag():
    """GET answers the schedule tag of a scheduling object (RFC 6638 section 3.2.10)."""
    scheduled = DavProps(
        values={**EVENT.values, DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-tag"): DavText(
            value='"s1"'
        )}
    )
    interface = FakeCalendarInterface(objects={"k-event.ics": scheduled})
    calendar_object = DavCalendarObjectResource(
        account=ACCOUNT,
        calendar_name="personal",
        object_name="k-event.ics",
        properties=scheduled,
        calendar_interface=interface,
    )
    assert calendar_object.content().headers == {"Schedule-Tag": '"s1"'}


def test_calendar_object_content_read_only_for_its_length():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT})
    calendar_object = _calendar_object(interface)
    assert DavName(namespace="DAV:", name="getcontentlength") not in calendar_object.properties(
        frozenset({DavName(namespace="DAV:", name="getetag")})
    )
    assert not interface.read
    assert calendar_object.properties(frozenset({DavName(namespace="DAV:", name="getcontentlength")}))[
        DavName(namespace="DAV:", name="getcontentlength")
    ] == DavText(value="30")
    assert interface.read == ["k-event.ics"]
    assert DavName(namespace="DAV:", name="getcontentlength") in calendar_object.property_names()
    assert interface.read == ["k-event.ics"]


def test_calendar_object_named_by_its_own_path():
    calendar_object = _calendar_object(FakeCalendarInterface(objects={"k-event.ics": EVENT}))
    named = calendar_object.resources_named((DavHref(path=calendar_object.path),))
    assert named == {calendar_object.path: calendar_object}
    assert not calendar_object.resources_named((DavHref(path=PRINCIPAL + "Calendar/personal/other.ics"),))


def test_calendar_resources_matching():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT})
    calendar = DavCalendarResource(
        account=ACCOUNT, name="personal", properties=DEFAULT_CALENDAR, calendar_interface=interface
    )
    assert [member.path for member in calendar.resources_matching(QUERY)] == [
        PRINCIPAL + "Calendar/personal/k-event.ics"
    ]
    assert interface.queries == [("personal", CalendarFilter(component=DavComponent.VEVENT), "BEGIN:VCALENDAR", None)]


def test_calendar_object_matching_itself():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT})
    calendar_object = _calendar_object(interface)
    assert calendar_object.resources_matching(QUERY) == [calendar_object]
    assert interface.queries == [
        ("personal", CalendarFilter(component=DavComponent.VEVENT), "BEGIN:VCALENDAR", ["k-event.ics"])
    ]
    interface.objects = {}
    assert not calendar_object.resources_matching(QUERY)


def test_calendar_object_deleted():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT})
    _calendar_object(interface).delete()
    assert interface.deleted == [("personal", "k-event.ics")]


def test_collection_never_deleted():
    calendar = DavCalendarResource(account=ACCOUNT, name="personal", properties=DavProps(), calendar_interface=None)
    assert "DELETE" not in calendar.methods()
    with pytest.raises(BugException):
        calendar.delete()


def test_home_matches_nothing():
    home = DavCalendarHomeResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert not home.resources_matching(QUERY)


def test_properties_never_written():
    home = DavCalendarHomeResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    order = DavName(namespace="http://apple.com/ns/ical/", name="calendar-order")
    with pytest.raises(DavPropertyException) as ex:
        home.update_properties(
            DavProps(
                values={order: "1"},
                removed=frozenset(
                    {DavName(namespace="DAV:", name="displayname"), DavName(namespace="DAV:", name="getetag")}
                ),
            )
        )
    assert ex.value.refused == {
        order: err.ERROR_DAV_PROPERTY_NOT_WRITABLE,
        DavName(namespace="DAV:", name="displayname"): err.ERROR_DAV_PROPERTY_NOT_WRITABLE,
    }


def test_property_absent_removed():
    home = DavCalendarHomeResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    # Removing a property the resource does not have is not an error (RFC 4918 section 14.23)
    home.update_properties(
        DavProps(removed=frozenset({DavName(namespace="http://apple.com/ns/ical/", name="calendar-order")}))
    )


def _writable_calendar(interface):
    privileges = DavPrivilegeSet(
        privileges=(
            DavPrivilege(name=DavName(namespace="DAV:", name="read")),
            DavPrivilege(name=DavName(namespace="DAV:", name="write-properties")),
            DavPrivilege(name=DavName(namespace="DAV:", name="write-content")),
        )
    )
    properties = DavProps(
        values={
            DavName(namespace="DAV:", name="displayname"): DavText(value="Personal"),
            DavName(namespace="http://apple.com/ns/ical/", name="calendar-color"): DavText(value="#3A87AD"),
            DavName(namespace="DAV:", name="current-user-privilege-set"): privileges,
        }
    )
    return DavCalendarResource(account=ACCOUNT, name="personal", properties=properties, calendar_interface=interface)


def test_calendar_properties_written():
    interface = FakeCalendarInterface()
    color = DavName(namespace="http://apple.com/ns/ical/", name="calendar-color")
    order = DavName(namespace="http://apple.com/ns/ical/", name="calendar-order")
    _writable_calendar(interface).update_properties(
        DavProps(
            values={DavName(namespace="DAV:", name="displayname"): DavText(value="Work")},
            removed=frozenset({color, order}),
        )
    )
    # The removal of a property the calendar does not have is left out
    assert interface.written == [
        (
            "properties",
            "personal",
            DavProps(
                values={DavName(namespace="DAV:", name="displayname"): DavText(value="Work")},
                removed=frozenset({color}),
            ),
        )
    ]


def test_calendar_absent_properties_removed():
    interface = FakeCalendarInterface()
    _writable_calendar(interface).update_properties(
        DavProps(removed=frozenset({DavName(namespace="http://apple.com/ns/ical/", name="calendar-order")}))
    )
    assert not interface.written


def test_calendar_properties_lacking_privilege():
    interface = FakeCalendarInterface()
    with pytest.raises(DavPrivilegeException) as ex:
        _calendar(interface).update_properties(
            DavProps(values={DavName(namespace="DAV:", name="displayname"): DavText(value="Work")})
        )
    assert ex.value.error is err.ERROR_CALENDAR_ACCESS_DENIED
    assert (ex.value.href.path, ex.value.privilege) == (
        PRINCIPAL + "Calendar/personal/",
        DavPrivilege(name=DavName(namespace="DAV:", name="write-properties")),
    )
    assert not interface.written


def test_calendar_properties_refused_by_the_module():
    interface = FakeCalendarInterface(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(DavPrivilegeException) as ex:
        _writable_calendar(interface).update_properties(
            DavProps(values={DavName(namespace="DAV:", name="displayname"): DavText(value="Work")})
        )
    assert (ex.value.href.path, ex.value.privilege) == (
        PRINCIPAL + "Calendar/personal/",
        DavPrivilege(name=DavName(namespace="DAV:", name="write-properties")),
    )


def test_query_other_than_calendar_query_refused():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT})
    calendar = DavCalendarResource(
        account=ACCOUNT, name="personal", properties=DavProps(), calendar_interface=interface
    )
    query = DavQueryRequest(propfind=PropfindRequest(kind=PropfindKind.PROP))
    for resource in (calendar, _calendar_object(interface)):
        with pytest.raises(RequestException) as ex:
            resource.resources_matching(query)
        assert ex.value.error is err.ERROR_DAV_REPORT_NOT_SUPPORTED
    assert not interface.queries


def test_calendar_data_answered_only_as_an_extra():
    calendar_object = _calendar_object(FakeCalendarInterface(objects={"k-event.ics": EVENT}))
    propfind = PropfindRequest(kind=PropfindKind.PROP, props=(DavName(namespace="DAV:", name="getetag"), CALENDAR_DATA))
    reported = calendar_object.prop_response(propfind, {CALENDAR_DATA: DavText(value="BEGIN:VCALENDAR")})
    assert reported.found == {
        DavName(namespace="DAV:", name="getetag"): DavText(value='"v1"'),
        CALENDAR_DATA: DavText(value="BEGIN:VCALENDAR"),
    }
    assert not reported.missing
    found = calendar_object.prop_response(propfind)
    assert found.found == {DavName(namespace="DAV:", name="getetag"): DavText(value='"v1"')}
    assert found.missing == (CALENDAR_DATA,)


def test_calendar_data_whole_or_expanded():
    calendar_object = _calendar_object(FakeCalendarInterface(objects={"k-event.ics": EVENT}))
    expand = DavTimeRange(
        start=datetime(2026, 11, 1, tzinfo=timezone.utc), end=datetime(2027, 1, 1, tzinfo=timezone.utc)
    )
    assert calendar_object.calendar_data(None) == "VCALENDAR personal k-event.ics"
    assert calendar_object.calendar_data(expand) == "INSTANCES k-event.ics 2026-2027"


def test_calendar_data_expand_without_both_bounds():
    calendar_object = _calendar_object(FakeCalendarInterface(objects={"k-event.ics": EVENT}))
    with pytest.raises(BugException):
        calendar_object.calendar_data(DavTimeRange(start=datetime(2026, 11, 1, tzinfo=timezone.utc)))


# ========== Tests for the account alias ==========


def test_alias_paths():
    interface = FakeCalendarInterface({"personal": DEFAULT_CALENDAR})
    root = DavRootResource(account=DavAccount(user=USER, alias="work", root="/dav/"), calendar_interface=interface)
    assert root.properties()[CURRENT_USER_PRINCIPAL] == DavHrefs(hrefs=(DavHref(path=ALIAS_PRINCIPAL),))
    principal = root.children()[0]
    assert principal.path == ALIAS_PRINCIPAL
    assert principal.properties()[PRINCIPAL_URL] == DavHrefs(hrefs=(DavHref(path=ALIAS_PRINCIPAL),))
    assert principal.properties()[ADDRESSBOOK_HOME_SET] == DavHrefs(
        hrefs=(DavHref(path=ALIAS_PRINCIPAL + "Contacts/"),)
    )
    assert [child.path for child in principal.children()] == [
        ALIAS_PRINCIPAL + "Calendar/",
        ALIAS_PRINCIPAL + "Contacts/",
    ]
    assert [child.path for child in principal.children()[0].children()] == [ALIAS_PRINCIPAL + "Calendar/personal/"]


# ========== Tests for the root of SOGo 5 ==========


def test_sogo5_root_paths():
    interface = FakeCalendarInterface({"personal": DEFAULT_CALENDAR})
    root = DavRootResource(account=DavAccount(user=USER, alias=None, root="/SOGo/dav/"), calendar_interface=interface)
    sogo5_principal = "/SOGo/dav/alice@example.org/"
    assert root.path == "/SOGo/dav/"
    assert root.properties()[CURRENT_USER_PRINCIPAL] == DavHrefs(hrefs=(DavHref(path=sogo5_principal),))
    principal = root.children()[0]
    assert principal.properties()[PRINCIPAL_URL] == DavHrefs(hrefs=(DavHref(path=sogo5_principal),))
    assert principal.properties()[ADDRESSBOOK_HOME_SET] == DavHrefs(
        hrefs=(DavHref(path=sogo5_principal + "Contacts/"),)
    )
    assert [child.path for child in principal.children()[0].children()] == [sogo5_principal + "Calendar/personal/"]


# ========== Tests for write and create_member ==========


def _calendar(interface):
    return DavCalendarResource(
        account=ACCOUNT, name="personal", properties=DEFAULT_CALENDAR, calendar_interface=interface
    )


def test_write_calendar_object():
    interface = FakeCalendarInterface()
    _calendar_object(interface).write(body=b"VCALENDAR", media_type="text/calendar", charset="utf-8")
    assert interface.written == [("update", "personal", "k-event.ics", "VCALENDAR")]


def test_write_calendar_object_keeping_the_answers():
    interface = FakeCalendarInterface()
    _calendar_object(interface).write(body=b"VCALENDAR", media_type="text/calendar", charset=None, keep_answers=True)
    assert interface.kept_answers


def test_create_calendar_object():
    interface = FakeCalendarInterface()
    _calendar(interface).create_member(name="a%2Fb.ics", body=b"VCALENDAR", media_type="text/calendar", charset=None)
    # The text of the body, once its type and its charset are checked (see read_body); the interface checks its content
    assert interface.written == [("create", "personal", "a/b.ics", "VCALENDAR")]


def test_create_member_refused():
    interface = FakeCalendarInterface()
    with pytest.raises(RequestException) as ex:
        _calendar(interface).create_member(name="new", body=b"VCALENDAR", media_type="text/calendar", charset=None)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND
    home = DavCalendarHomeResource(account=ACCOUNT, calendar_interface=interface)
    with pytest.raises(RequestException) as ex:
        home.create_member(name="new.ics", body=b"VCALENDAR", media_type="text/calendar", charset=None)
    assert ex.value.error is err.ERROR_DAV_PARENT_NOT_FOUND
    with pytest.raises(BugException):
        home.write(body=b"VCALENDAR", media_type="text/calendar", charset=None)
    assert not interface.written


# ========== Tests for the writes refused for lack of rights ==========


def test_write_lacking_privilege():
    interface = FakeCalendarInterface(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(DavPrivilegeException) as ex:
        _calendar_object(interface).write(body=b"VCALENDAR", media_type="text/calendar", charset=None)
    assert (ex.value.error, ex.value.href.path, ex.value.privilege) == (
        err.ERROR_CALENDAR_ACCESS_DENIED,
        PRINCIPAL + "Calendar/personal/k-event.ics",
        DavPrivilege(name=DavName(namespace="DAV:", name="write-content")),
    )


def test_delete_lacking_privilege():
    # Removing an object is unbinding it from its calendar (RFC 3744 appendix B)
    interface = FakeCalendarInterface(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(DavPrivilegeException) as ex:
        _calendar_object(interface).delete()
    assert (ex.value.href.path, ex.value.privilege) == (
        PRINCIPAL + "Calendar/personal/",
        DavPrivilege(name=DavName(namespace="DAV:", name="unbind")),
    )


def test_create_lacking_privilege():
    interface = FakeCalendarInterface(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(DavPrivilegeException) as ex:
        _calendar(interface).create_member(name="new.ics", body=b"VCALENDAR", media_type="text/calendar", charset=None)
    assert (ex.value.href.path, ex.value.privilege) == (
        PRINCIPAL + "Calendar/personal/",
        DavPrivilege(name=DavName(namespace="DAV:", name="bind")),
    )


def test_write_refused_otherwise():
    interface = FakeCalendarInterface(error=err.ERROR_DAV_CALENDAR_DATA_INVALID)
    with pytest.raises(RequestException) as ex:
        _calendar_object(interface).write(body=b"VCALENDAR", media_type="text/calendar", charset=None)
    assert not isinstance(ex.value, DavPrivilegeException)
    assert ex.value.error is err.ERROR_DAV_CALENDAR_DATA_INVALID


# ========== Tests for read_body ==========


_ICS = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:a\r\nSUMMARY:\u00e9t\u00e9\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"


@pytest.mark.parametrize("charset", [None, "UTF-8", "utf-8"])
def test_read_body(charset):
    # UTF-8 when the client names none (RFC 5545 section 3.1.4)
    body = _ICS.encode("utf-8")
    assert DavCalendarObjectResource.read_body(body=body, media_type="text/calendar", charset=charset) == _ICS


def test_read_body_us_ascii():
    ics = _ICS.replace("\u00e9", "e")
    body = ics.encode("ascii")
    assert DavCalendarObjectResource.read_body(body=body, media_type="text/calendar", charset="us-ascii") == ics


@pytest.mark.parametrize(
    "body, media_type, charset, error",
    [
        (_ICS.encode("utf-8"), "text/vcard", None, err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED),
        (_ICS.encode("utf-8"), "", None, err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED),
        (_ICS.encode("utf-8"), "text/calendar", "iso-8859-1", err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED),
        (_ICS.encode("latin-1"), "text/calendar", "utf-8", err.ERROR_DAV_CALENDAR_DATA_INVALID),
        (_ICS.encode("utf-8"), "text/calendar", "us-ascii", err.ERROR_DAV_CALENDAR_DATA_INVALID),
    ],
)
def test_read_body_refused(body, media_type, charset, error):
    with pytest.raises(RequestException) as ex:
        DavCalendarObjectResource.read_body(body=body, media_type=media_type, charset=charset)
    assert ex.value.error is error


def test_read_body_too_large(monkeypatch):
    body = _ICS.encode("utf-8")
    monkeypatch.setattr(object_resource_module, "MAX_EVENT_ICS_BYTES", len(body) - 1)
    with pytest.raises(RequestException) as ex:
        DavCalendarObjectResource.read_body(body=body, media_type="text/calendar", charset=None)
    assert ex.value.error is err.ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE
    monkeypatch.setattr(object_resource_module, "MAX_EVENT_ICS_BYTES", len(body))
    assert DavCalendarObjectResource.read_body(body=body, media_type="text/calendar", charset=None) == _ICS


def test_write_refused_before_the_interface():
    interface = FakeCalendarInterface()
    with pytest.raises(RequestException) as ex:
        _calendar_object(interface).write(body=b"VCALENDAR", media_type="text/vcard", charset=None)
    assert ex.value.error is err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED
    with pytest.raises(RequestException) as ex:
        _calendar(interface).create_member(name="new.ics", body=b"VCALENDAR", media_type="text/vcard", charset=None)
    assert ex.value.error is err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED
    assert not interface.written


def test_calendar_object_deleted_without_reply():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT})
    _calendar_object(interface).delete(reply=False)
    assert interface.reply is False


# ========== Tests for the files of the objects (RFC 8607) ==========

MANAGED_SERVER_URL = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="managed-attachments-server-URL")
MAX_ATTACHMENT_SIZE = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="max-attachment-size")
MAX_ATTACHMENTS = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="max-attachments-per-resource")


def test_calendar_home_managed_attachments_server_url_asked_only():
    home = DavCalendarHomeResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert home.properties(frozenset({MANAGED_SERVER_URL}))[MANAGED_SERVER_URL] == DavHrefs(hrefs=())
    assert MANAGED_SERVER_URL not in home.properties()


def test_calendar_attachment_limits_asked_only():
    calendar = DavCalendarResource(
        account=ACCOUNT, name="k-work", properties=WORK_CALENDAR, calendar_interface=FakeCalendarInterface()
    )
    asked = calendar.properties(frozenset({MAX_ATTACHMENT_SIZE, MAX_ATTACHMENTS}))
    assert (asked[MAX_ATTACHMENT_SIZE], asked[MAX_ATTACHMENTS]) == (DavText(value="10485760"), DavText(value="20"))


def test_calendar_object_written_with_the_url_of_its_files():
    interface = FakeCalendarInterface(objects={"a/b.ics": EVENT})
    account = DavAccount(user=USER, alias=None, root="/dav/", origin="https://dav.example.org")
    calendar_object = DavCalendarObjectResource(
        account=account, calendar_name="personal", object_name="a/b.ics", properties=EVENT, calendar_interface=interface
    )
    calendar_object.content()
    assert interface.urls == ["https://dav.example.org/dav/alice@example.org/Calendar/personal/a%252Fb.ics"]


class FakeFileInterface(FakeCalendarInterface):
    def get_event_file(self, calendar_name, object_name, file_key):
        self.read.append((calendar_name, object_name, file_key))
        return DavFile(key=file_key, filename='résumé "a".html', content_type="text/html", body=b"<b>")


def test_calendar_file():
    interface = FakeFileInterface()
    calendar_file = DavCalendarFileResource(
        account=ACCOUNT,
        calendar_name="personal",
        object_name="k-event.ics",
        file_key="k1",
        calendar_interface=interface,
    )
    assert calendar_file.path == PRINCIPAL + "Calendar/personal/k-event.ics/k1"
    assert calendar_file.methods() == frozenset({"GET", "HEAD", "OPTIONS"})
    assert calendar_file.content() == DavContent(
        body=b"<b>",
        content_type="text/html",
        etag='"k1"',
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''r%C3%A9sum%C3%A9%20%22a%22.html",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-store",
        },
    )
    assert interface.read == [("personal", "k-event.ics", "k1")]



class FakeFreeBusyInterface(FakeCalendarInterface):
    def get_account_freebusy_ics(self, address):
        self.read.append(address)
        return "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"


def test_freebusy():
    """The busy time of an address, a VCALENDAR read again at each request and kept out of the caches."""
    interface = FakeFreeBusyInterface()
    freebusy = DavFreeBusyResource(account=ACCOUNT, address="bob@example.org", calendar_interface=interface)
    assert freebusy.path == "/dav/bob@example.org/freebusy.ifb"
    assert freebusy.methods() == frozenset({"GET", "HEAD", "OPTIONS"})
    content = freebusy.content()
    assert content.body == b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"
    assert content.content_type == "text/calendar; charset=utf-8"
    assert content.headers == {"Cache-Control": "private, no-store"}
    assert content.etag.startswith('"') and content.etag.endswith('"')
    assert interface.read == ["bob@example.org"]


class FakeFileWritingInterface(FakeCalendarInterface):
    def __init__(self, error=None, **kwargs):
        super().__init__(**kwargs)
        self.file_error = error
        self.file_calls = []

    def create_event_file(self, calendar_name, object_name, data, filename, mime_type):
        return self._file_call(("add", calendar_name, object_name, data, filename, mime_type), "k-new")

    def update_event_file(self, calendar_name, object_name, file_key, data, filename, mime_type):
        return self._file_call(("update", object_name, file_key, data, filename, mime_type), "k-replaced")

    def delete_event_file(self, calendar_name, object_name, file_key):
        self._file_call(("remove", object_name, file_key), None)

    def _file_call(self, call, result):
        self.file_calls.append(call)
        if self.file_error is not None:
            raise RequestException(error=self.file_error)
        return result


@pytest.mark.parametrize(
    "action, managed_id, call, result",
    [
        ("attachment-add", None, ("add", "personal", "k-event.ics", b"pdf", "a.pdf", "application/pdf"), "k-new"),
        ("attachment-update", "k1", ("update", "k-event.ics", "k1", b"pdf", "a.pdf", "application/pdf"), "k-replaced"),
        ("attachment-remove", "k1", ("remove", "k-event.ics", "k1"), None),
    ],
)
def test_calendar_object_manages_its_files(action, managed_id, call, result):
    interface = FakeFileWritingInterface(objects={"k-event.ics": EVENT})
    found = _calendar_object(interface).manage_file(
        action=action, managed_id=managed_id, body=b"pdf", media_type="application/pdf", filename="a.pdf"
    )
    assert (found, interface.file_calls) == (result, [call])


def test_calendar_object_post_without_action_refused():
    with pytest.raises(RequestException) as ex:
        _calendar_object(FakeFileWritingInterface()).post(body=b"", media_type="", charset=None)
    assert ex.value.error is err.ERROR_DAV_ACTION_INVALID


def test_calendar_object_unknown_file_names_the_managed_id():
    calendar_object = _calendar_object(FakeFileWritingInterface(error=err.ERROR_CALENDAR_EVENT_FILE_NOT_FOUND))
    with pytest.raises(RequestException) as ex:
        calendar_object.manage_file(action="attachment-remove", managed_id="k1", body=b"", media_type="", filename="")
    assert ex.value.error is err.ERROR_DAV_MANAGED_ID_INVALID


@pytest.mark.parametrize("error", [err.ERROR_CALENDAR_NOT_ORGANIZER, err.ERROR_CALENDAR_ACCESS_DENIED])
def test_calendar_object_files_written_by_the_organizer_only(error):
    calendar_object = _calendar_object(FakeFileWritingInterface(error=error))
    with pytest.raises(DavPrivilegeException) as ex:
        calendar_object.manage_file(action="attachment-add", managed_id=None, body=b"x", media_type="", filename="")
    assert ex.value.error is err.ERROR_CALENDAR_ACCESS_DENIED
    assert ex.value.href == DavHref(path=PRINCIPAL + "Calendar/personal/k-event.ics")


def test_properties_asked_by_name_listed_by_propname():
    home = DavCalendarHomeResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert MANAGED_SERVER_URL in home.property_names()

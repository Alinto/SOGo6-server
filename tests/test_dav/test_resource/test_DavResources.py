"""Unit tests for the resources of the DAV tree: properties and members."""

from datetime import datetime, timezone

import pytest

from app.auth.User import User
from app.dav.resource import DavCalendarObjectResource as object_resource_module
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavContent import DavContent
from app.dav.resource.DavAddressBookHomeResource import DavAddressBookHomeResource
from app.dav.resource.DavCalendarHomeResource import DavCalendarHomeResource
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.dav.resource.DavPrincipalResource import DavPrincipalResource
from app.dav.resource.DavRootResource import DavRootResource
from app.dav.serializer.UserSerializerDavProps import UserSerializerDavProps
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.model.CalendarFilter import CalendarFilter
from app.manager.dav.protocol.model.CalendarQueryRequest import CalendarQueryRequest
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavQueryRequest import DavQueryRequest
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.manager.dav.protocol.model.PropfindRequest import PropfindRequest
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.manager.dav.protocol.model.DavTimeRange import DavTimeRange
from app.manager.dav.protocol.model.enums.PropfindKind import PropfindKind
from app.utils import errors as err
from app.utils.exceptions import BugException, RequestException

PRINCIPAL = "/dav/alice@example.org/"
ALIAS_PRINCIPAL = "/dav/alice@example.org!work/"
COLLECTION = "{DAV:}collection"
CURRENT_USER_PRINCIPAL = "{DAV:}current-user-principal"
PRINCIPAL_URL = "{DAV:}principal-URL"
ADDRESSBOOK_HOME_SET = "{urn:ietf:params:xml:ns:carddav}addressbook-home-set"
DEFAULT_CALENDAR = DavProps(values={"{DAV:}displayname": "Personal"})
WORK_CALENDAR = DavProps(
    values={"{DAV:}displayname": "Work", "{urn:ietf:params:xml:ns:caldav}calendar-timezone": "VTIMEZONE"}
)
CALENDAR_DATA = "{urn:ietf:params:xml:ns:caldav}calendar-data"
SUPPORTED_REPORT_SET = "{DAV:}supported-report-set"
EXPAND_PROPERTY = "{DAV:}expand-property"
OBJECT_REPORTS = DavReportSet(
    reports=(
        "{urn:ietf:params:xml:ns:caldav}calendar-multiget",
        "{urn:ietf:params:xml:ns:caldav}calendar-query",
        EXPAND_PROPERTY,
    )
)
QUERY = CalendarQueryRequest(
    propfind=PropfindRequest(kind=PropfindKind.ALLPROP),
    calendar_filter=CalendarFilter(component="VEVENT"),
    timezone="BEGIN:VCALENDAR",
)
EVENT = DavProps(values={"{DAV:}getcontenttype": "text/calendar; charset=utf-8", "{DAV:}getetag": '"v1"'})


class FakeCalendarInterface:
    def __init__(self, calendars=None, objects=None, error=None):
        self.calendars = calendars or {}
        self.objects = objects or {}
        self.error = error
        self.listed = []
        self.named = []
        self.queries = []
        self.read = []
        self.deleted = []
        self.written = []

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

    def get_event_instances_ics(self, calendar_name, object_name, start, end):
        return f"INSTANCES {object_name} {start.year}-{end.year}"

    def get_event_ics(self, calendar_name, object_name):
        self.read.append(object_name)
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

    def update_event(self, calendar_name, object_name, body):
        self._refuse()
        self.written.append(("update", calendar_name, object_name, body))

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
        "{DAV:}resourcetype": DavResourceType(types=(COLLECTION,)),
        CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(PRINCIPAL,)),
        SUPPORTED_REPORT_SET: DavReportSet(reports=(EXPAND_PROPERTY,)),
    }
    assert [child.path for child in root.children()] == [PRINCIPAL]


# ========== Tests for DavPrincipalResource ==========


def test_principal():
    principal = DavPrincipalResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    assert principal.path == PRINCIPAL
    assert principal.properties() == {
        "{DAV:}resourcetype": DavResourceType(types=(COLLECTION, "{DAV:}principal")),
        CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(PRINCIPAL,)),
        SUPPORTED_REPORT_SET: DavReportSet(reports=(EXPAND_PROPERTY,)),
        PRINCIPAL_URL: DavHrefs(hrefs=(PRINCIPAL,)),
        "{urn:ietf:params:xml:ns:caldav}calendar-home-set": DavHrefs(hrefs=(PRINCIPAL + "Calendar/",)),
        ADDRESSBOOK_HOME_SET: DavHrefs(hrefs=(PRINCIPAL + "Contacts/",)),
        **UserSerializerDavProps().serialize(USER).values,
    }
    assert [child.path for child in principal.children()] == [PRINCIPAL + "Calendar/", PRINCIPAL + "Contacts/"]


# ========== Tests for the homes ==========


def test_homes():
    for home, name in (
        (DavCalendarHomeResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface()), "Calendar"),
        (DavAddressBookHomeResource(account=ACCOUNT), "Contacts"),
    ):
        assert home.path == f"{PRINCIPAL}{name}/"
        assert home.properties() == {
            "{DAV:}resourcetype": DavResourceType(types=(COLLECTION,)),
            CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(PRINCIPAL,)),
            SUPPORTED_REPORT_SET: DavReportSet(reports=(EXPAND_PROPERTY,)),
            "{DAV:}displayname": name,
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
    read_free_busy = "{urn:ietf:params:xml:ns:caldav}read-free-busy"
    assert calendar.properties() == {
        "{DAV:}resourcetype": DavResourceType(types=(COLLECTION, "{urn:ietf:params:xml:ns:caldav}calendar")),
        CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(PRINCIPAL,)),
        **WORK_CALENDAR.values,
        "{DAV:}supported-privilege-set": DavSupportedPrivilegeSet(
            privileges=(
                DavSupportedPrivilege(
                    privilege="{DAV:}read",
                    description="Read the calendar and its objects",
                    contained=(DavSupportedPrivilege(privilege=read_free_busy, description="Read the free busy time"),),
                ),
                DavSupportedPrivilege(
                    privilege="{DAV:}write",
                    description="Write the calendar and its objects",
                    contained=(
                        DavSupportedPrivilege(
                            privilege="{DAV:}write-properties", description="Write the properties of the calendar"
                        ),
                        DavSupportedPrivilege(privilege="{DAV:}write-content", description="Replace an object"),
                        DavSupportedPrivilege(privilege="{DAV:}bind", description="Add an object"),
                        DavSupportedPrivilege(privilege="{DAV:}unbind", description="Remove an object"),
                    ),
                ),
            )
        ),
        SUPPORTED_REPORT_SET: DavReportSet(
            reports=("{urn:ietf:params:xml:ns:caldav}free-busy-query",) + OBJECT_REPORTS.reports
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
    named = calendar.resources_named(
        (
            PRINCIPAL + "Calendar/personal/",
            PRINCIPAL + "Calendar/personal/k-event.ics",
            PRINCIPAL + "Calendar/personal/unknown.ics",
            PRINCIPAL + "Calendar/k-work/k-task.ics",
            PRINCIPAL + "Calendar/personal/k-task",
        )
    )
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
        "{DAV:}resourcetype": DavResourceType(types=()),
        CURRENT_USER_PRINCIPAL: DavHrefs(hrefs=(PRINCIPAL,)),
        **EVENT.values,
        SUPPORTED_REPORT_SET: OBJECT_REPORTS,
        "{DAV:}getcontentlength": str(len(b"VCALENDAR personal k-event.ics")),
    }
    assert calendar_object.methods() == frozenset(
        {"ACL", "DELETE", "GET", "HEAD", "OPTIONS", "PROPFIND", "PROPPATCH", "PUT", "REPORT"}
    )
    assert not calendar_object.children()
    assert calendar_object.content() == DavContent(
        body=b"VCALENDAR personal k-event.ics", content_type="text/calendar; charset=utf-8", etag='"v1"'
    )


def test_calendar_object_content_read_only_for_its_length():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT})
    calendar_object = _calendar_object(interface)
    assert "{DAV:}getcontentlength" not in calendar_object.properties(frozenset({"{DAV:}getetag"}))
    assert not interface.read
    assert calendar_object.properties(frozenset({"{DAV:}getcontentlength"}))["{DAV:}getcontentlength"] == "30"
    assert interface.read == ["k-event.ics"]
    assert "{DAV:}getcontentlength" in calendar_object.property_names()
    assert interface.read == ["k-event.ics"]


def test_calendar_object_named_by_its_own_path():
    calendar_object = _calendar_object(FakeCalendarInterface(objects={"k-event.ics": EVENT}))
    assert calendar_object.resources_named((calendar_object.path,)) == {calendar_object.path: calendar_object}
    assert not calendar_object.resources_named((PRINCIPAL + "Calendar/personal/other.ics",))


def test_calendar_resources_matching():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT})
    calendar = DavCalendarResource(
        account=ACCOUNT, name="personal", properties=DEFAULT_CALENDAR, calendar_interface=interface
    )
    assert [member.path for member in calendar.resources_matching(QUERY)] == [
        PRINCIPAL + "Calendar/personal/k-event.ics"
    ]
    assert interface.queries == [("personal", CalendarFilter(component="VEVENT"), "BEGIN:VCALENDAR", None)]


def test_calendar_object_matching_itself():
    interface = FakeCalendarInterface(objects={"k-event.ics": EVENT})
    calendar_object = _calendar_object(interface)
    assert calendar_object.resources_matching(QUERY) == [calendar_object]
    assert interface.queries == [("personal", CalendarFilter(component="VEVENT"), "BEGIN:VCALENDAR", ["k-event.ics"])]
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
    order = "{http://apple.com/ns/ical/}calendar-order"
    with pytest.raises(DavPropertyException) as ex:
        home.update_properties(DavProps(values={order: "1"}, removed=frozenset({"{DAV:}displayname", "{DAV:}getetag"})))
    assert ex.value.refused == {
        order: err.ERROR_DAV_PROPERTY_NOT_WRITABLE,
        "{DAV:}displayname": err.ERROR_DAV_PROPERTY_NOT_WRITABLE,
    }


def test_property_absent_removed():
    home = DavCalendarHomeResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface())
    # Removing a property the resource does not have is not an error (RFC 4918 section 14.23)
    home.update_properties(DavProps(removed=frozenset({"{http://apple.com/ns/ical/}calendar-order"})))


def _writable_calendar(interface):
    privileges = DavPrivilegeSet(privileges=("{DAV:}read", "{DAV:}write-properties", "{DAV:}write-content"))
    properties = DavProps(
        values={
            "{DAV:}displayname": "Personal",
            "{http://apple.com/ns/ical/}calendar-color": "#3A87AD",
            "{DAV:}current-user-privilege-set": privileges,
        }
    )
    return DavCalendarResource(account=ACCOUNT, name="personal", properties=properties, calendar_interface=interface)


def test_calendar_properties_written():
    interface = FakeCalendarInterface()
    color = "{http://apple.com/ns/ical/}calendar-color"
    order = "{http://apple.com/ns/ical/}calendar-order"
    _writable_calendar(interface).update_properties(
        DavProps(values={"{DAV:}displayname": "Work"}, removed=frozenset({color, order}))
    )
    # The removal of a property the calendar does not have is left out
    assert interface.written == [
        ("properties", "personal", DavProps(values={"{DAV:}displayname": "Work"}, removed=frozenset({color})))
    ]


def test_calendar_absent_properties_removed():
    interface = FakeCalendarInterface()
    _writable_calendar(interface).update_properties(
        DavProps(removed=frozenset({"{http://apple.com/ns/ical/}calendar-order"}))
    )
    assert not interface.written


def test_calendar_properties_lacking_privilege():
    interface = FakeCalendarInterface()
    with pytest.raises(DavPrivilegeException) as ex:
        _calendar(interface).update_properties(DavProps(values={"{DAV:}displayname": "Work"}))
    assert ex.value.error is err.ERROR_CALENDAR_ACCESS_DENIED
    assert (ex.value.href, ex.value.privilege) == (PRINCIPAL + "Calendar/personal/", "{DAV:}write-properties")
    assert not interface.written


def test_calendar_properties_refused_by_the_module():
    interface = FakeCalendarInterface(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(DavPrivilegeException) as ex:
        _writable_calendar(interface).update_properties(DavProps(values={"{DAV:}displayname": "Work"}))
    assert (ex.value.href, ex.value.privilege) == (PRINCIPAL + "Calendar/personal/", "{DAV:}write-properties")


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
    propfind = PropfindRequest(kind=PropfindKind.PROP, props=("{DAV:}getetag", CALENDAR_DATA))
    reported = calendar_object.prop_response(propfind, {CALENDAR_DATA: "BEGIN:VCALENDAR"})
    assert reported.found == {"{DAV:}getetag": '"v1"', CALENDAR_DATA: "BEGIN:VCALENDAR"}
    assert not reported.missing
    found = calendar_object.prop_response(propfind)
    assert found.found == {"{DAV:}getetag": '"v1"'}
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
    assert root.properties()[CURRENT_USER_PRINCIPAL] == DavHrefs(hrefs=(ALIAS_PRINCIPAL,))
    principal = root.children()[0]
    assert principal.path == ALIAS_PRINCIPAL
    assert principal.properties()[PRINCIPAL_URL] == DavHrefs(hrefs=(ALIAS_PRINCIPAL,))
    assert principal.properties()[ADDRESSBOOK_HOME_SET] == DavHrefs(hrefs=(ALIAS_PRINCIPAL + "Contacts/",))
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
    assert root.properties()[CURRENT_USER_PRINCIPAL] == DavHrefs(hrefs=(sogo5_principal,))
    principal = root.children()[0]
    assert principal.properties()[PRINCIPAL_URL] == DavHrefs(hrefs=(sogo5_principal,))
    assert principal.properties()[ADDRESSBOOK_HOME_SET] == DavHrefs(hrefs=(sogo5_principal + "Contacts/",))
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
    assert (ex.value.error, ex.value.href, ex.value.privilege) == (
        err.ERROR_CALENDAR_ACCESS_DENIED,
        PRINCIPAL + "Calendar/personal/k-event.ics",
        "{DAV:}write-content",
    )


def test_delete_lacking_privilege():
    # Removing an object is unbinding it from its calendar (RFC 3744 appendix B)
    interface = FakeCalendarInterface(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(DavPrivilegeException) as ex:
        _calendar_object(interface).delete()
    assert (ex.value.href, ex.value.privilege) == (PRINCIPAL + "Calendar/personal/", "{DAV:}unbind")


def test_create_lacking_privilege():
    interface = FakeCalendarInterface(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    with pytest.raises(DavPrivilegeException) as ex:
        _calendar(interface).create_member(name="new.ics", body=b"VCALENDAR", media_type="text/calendar", charset=None)
    assert (ex.value.href, ex.value.privilege) == (PRINCIPAL + "Calendar/personal/", "{DAV:}bind")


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

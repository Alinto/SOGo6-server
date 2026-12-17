"""Unit tests for DavResourceResolver."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.auth.User import ModuleAccess, User
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavContext import DavContext
from app.dav.resource.DavAddressBookHomeResource import DavAddressBookHomeResource
from app.dav.resource.DavAddressBookResource import DavAddressBookResource
from app.dav.resource.DavAddressObjectResource import DavAddressObjectResource
from app.dav.resource import DavResourceResolver as resolver_module
from app.dav.resource.DavCalendarHomeResource import DavCalendarHomeResource
from app.dav.resource.DavCalendarFileResource import DavCalendarFileResource
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.dav.resource.DavFreeBusyResource import DavFreeBusyResource
from app.dav.resource.DavPrincipalResource import DavPrincipalResource
from app.dav.resource.DavResourceResolver import DavResourceResolver
from app.dav.resource.DavRootResource import DavRootResource
from app.dav.resource.DavScheduleInboxResource import DavScheduleInboxResource
from app.dav.resource.DavScheduleOutboxResource import DavScheduleOutboxResource
from app.dav.serializer.CalCalendarDeserializerDavProps import CalCalendarDeserializerDavProps
from app.dav.serializer.CalCalendarSerializerDavProps import CalCalendarSerializerDavProps
from app.dav.serializer.CalEventsSerializerDavProps import CalEventsSerializerDavProps
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.enums.DavClient import DavClient
from app.module.calendar.model.CalCalendar import CalCalendar
from app.module.calendar.model.CalendarPermissions import CalendarPermissions
from app.utils import errors as err
from app.utils.exceptions import RequestException

# Names found by the interface, the default calendar by "personal" and by its key
CALENDARS = {
    "personal": DavProps(values={DavName(namespace="DAV:", name="displayname"): "Personal"}),
    "k-default": DavProps(values={DavName(namespace="DAV:", name="displayname"): "Personal"}),
    "k-work": DavProps(values={DavName(namespace="DAV:", name="displayname"): "Work"}),
}
# Objects found by the interface, by calendar and name
OBJECTS = {
    ("personal", "k-event.ics"): DavProps(values={DavName(namespace="DAV:", name="getetag"): '"v1"'}),
    ("k-default", "k-event.ics"): DavProps(values={DavName(namespace="DAV:", name="getetag"): '"v1"'}),
}


class FakeCalendarInterface:
    instances = []
    # Whether the server sends the invitations of the user, which gives it its scheduling collections
    scheduling = True

    def schedules(self):
        return FakeCalendarInterface.scheduling

    def __init__(  # pylint: disable=too-many-arguments
        self,
        process_setting,
        user,
        user_domain_settings,
        cache,
        calendar_serializer,
        calendar_deserializer,
        events_serializer,
        default_calendar_name,
    ):
        self.built_with = (process_setting, user, cache)
        self.calendar_serializer = calendar_serializer
        self.calendar_deserializer = calendar_deserializer
        self.events_serializer = events_serializer
        self.default_calendar_name = default_calendar_name
        FakeCalendarInterface.instances.append(self)

    def get_calendar(self, name):
        if name not in CALENDARS:
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        return CALENDARS[name]

    def get_event(self, calendar_name, object_name):
        return OBJECTS.get((calendar_name, object_name))


@pytest.fixture(autouse=True)
def calendar_interface(monkeypatch):
    monkeypatch.setattr(resolver_module, "InterfaceDavCalendar", FakeCalendarInterface)
    FakeCalendarInterface.instances = []


# Address books and objects found by the contact interface, by name
ADDRESSBOOKS = {
    "personal": DavProps(values={DavName(namespace="DAV:", name="displayname"): "Personal contacts"}),
}
CONTACTS = {
    ("personal", "u1.vcf"): DavProps(values={DavName(namespace="DAV:", name="getetag"): '"c1"'}),
}


class FakeContactInterface:
    instances = []
    serving = True

    def __init__(self, **kwargs):
        self.built_with = kwargs
        FakeContactInterface.instances.append(self)

    def serves(self):
        return FakeContactInterface.serving

    def get_addressbook(self, name):
        if name not in ADDRESSBOOKS:
            raise RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND)
        return ADDRESSBOOKS[name]

    def get_contact(self, addressbook_name, object_name):
        return CONTACTS.get((addressbook_name, object_name))


@pytest.fixture(autouse=True)
def contact_interface(monkeypatch):
    monkeypatch.setattr(resolver_module, "InterfaceDavContact", FakeContactInterface)
    FakeContactInterface.instances = []
    FakeContactInterface.serving = True


def _context(alias=None, root="/dav/"):
    return DavContext(
        process_settings=SimpleNamespace(),
        system_settings={},
        user_domain_settings={},
        account=DavAccount(user=User("alice@example.org", "secret"), alias=alias, root=root),
        cache=SimpleNamespace(),
    )


CONTEXT = _context()
ALIAS_CONTEXT = _context(alias="Work")
SOGO5_CONTEXT = _context(root="/SOGo/dav/")

# ========== Tests for resolve ==========


@pytest.mark.parametrize(
    "path, resource_class",
    [
        ("", DavRootResource),
        ("alice@example.org/", DavPrincipalResource),
        ("alice@example.org", DavPrincipalResource),
        ("alice@EXAMPLE.org/", DavPrincipalResource),
        ("alice@example.org/Calendar/", DavCalendarHomeResource),
        ("alice@example.org/Contacts", DavAddressBookHomeResource),
        ("alice@example.org/Calendar/k-work", DavCalendarResource),
    ],
)
def test_resolve(path, resource_class):
    assert isinstance(DavResourceResolver.resolve(path=path, context=CONTEXT), resource_class)


def test_interface_built_from_context():
    DavResourceResolver.resolve(path="", context=CONTEXT)
    interface = FakeCalendarInterface.instances[0]
    assert interface.built_with == (CONTEXT.process_settings, CONTEXT.account.user, CONTEXT.cache)
    assert isinstance(interface.calendar_serializer, CalCalendarSerializerDavProps)
    assert isinstance(interface.events_serializer, CalEventsSerializerDavProps)
    assert interface.default_calendar_name == "personal"


def test_interface_of_the_vendor_of_the_client(monkeypatch):
    """The interface of the vendor of the client serves the request, the generic one for another client (see
    InterfaceDavCalendarApple)."""

    class FakeOutlookInterface(FakeCalendarInterface):
        pass

    monkeypatch.setattr(DavResourceResolver, "_CALENDAR_INTERFACES", {DavClient.OUTLOOK: FakeOutlookInterface})
    DavResourceResolver.resolve(path="", context=replace(CONTEXT, client=DavClient.OUTLOOK))
    DavResourceResolver.resolve(path="", context=CONTEXT)
    assert [type(interface) for interface in FakeCalendarInterface.instances] == [
        FakeOutlookInterface,
        FakeCalendarInterface,
    ]


def test_interface_writes_the_calendars_of_the_user():
    DavResourceResolver.resolve(path="", context=CONTEXT)
    interface = FakeCalendarInterface.instances[0]
    assert isinstance(interface.calendar_deserializer, CalCalendarDeserializerDavProps)
    owned = CalCalendar(user_uid="alice@example.org", name="Work", permissions=CalendarPermissions.owner())
    privileges = interface.calendar_serializer.serialize(owned).values[
        DavName(namespace="DAV:", name="current-user-privilege-set")
    ]
    assert DavPrivilege(name=DavName(namespace="DAV:", name="write-properties")) in privileges.privileges


@pytest.mark.parametrize("name", ["personal", "k-default"])
def test_resolve_default_calendar(name):
    calendar = DavResourceResolver.resolve(path=f"alice@example.org/Calendar/{name}/", context=CONTEXT)
    assert calendar.path == f"/dav/alice@example.org/Calendar/{name}/"
    assert calendar.properties()[DavName(namespace="DAV:", name="displayname")] == "Personal"


@pytest.mark.parametrize(
    "path",
    [
        "bob@example.org/",
        "Alice@example.org/",
        "alice@example.org/Tasks/",
        "alice@example.org/Calendar/unknown/",
        "alice@example.org/Calendar/Personal/",
        "alice@example.org/Calendar/k-work/event.ics",
        "alice@example.org/Calendar/personal/k-event",
        "alice@example.org/Calendar/personal/k-event.ics/more",
        "alice@example.org/Calendar/unknown/k-event.ics",
        "alice@example.org!Work/",
    ],
)
def test_resolve_not_found(path):
    with pytest.raises(RequestException) as ex:
        DavResourceResolver.resolve(path=path, context=CONTEXT)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


# ========== Tests for the account alias ==========


@pytest.mark.parametrize(
    "path, resource_class",
    [
        ("", DavRootResource),
        ("alice@EXAMPLE.org!Work/", DavPrincipalResource),
        ("alice@example.org!Work/Contacts/", DavAddressBookHomeResource),
        ("alice@example.org!Work/Calendar/personal/", DavCalendarResource),
    ],
)
def test_resolve_alias(path, resource_class):
    assert isinstance(DavResourceResolver.resolve(path=path, context=ALIAS_CONTEXT), resource_class)


@pytest.mark.parametrize("path", ["alice@example.org/", "alice@example.org!work/", "alice@example.org!Other/"])
def test_resolve_alias_not_found(path):
    with pytest.raises(RequestException) as ex:
        DavResourceResolver.resolve(path=path, context=ALIAS_CONTEXT)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


# ========== Tests for freebusy.ifb ==========


@pytest.mark.parametrize("context, root", [(CONTEXT, "/dav/"), (SOGO5_CONTEXT, "/SOGo/dav/")])
def test_resolve_freebusy_of_another_address(context, root):
    """The busy time of any address of the server, under the DAV root: the path Outlook reads (%NAME%@%SERVER%)."""
    resource = DavResourceResolver.resolve(path="bob@example.org/freebusy.ifb", context=context)
    assert isinstance(resource, DavFreeBusyResource)
    assert resource.path == f"{root}bob@example.org/freebusy.ifb"


# ========== Tests for the root of SOGo 5 ==========


@pytest.mark.parametrize(
    "path, resource_path",
    [
        ("", "/SOGo/dav/"),
        ("alice@example.org/", "/SOGo/dav/alice@example.org/"),
        ("alice@example.org/Calendar/", "/SOGo/dav/alice@example.org/Calendar/"),
        ("alice@example.org/Calendar/personal", "/SOGo/dav/alice@example.org/Calendar/personal/"),
        ("alice@example.org/Contacts/", "/SOGo/dav/alice@example.org/Contacts/"),
    ],
)
def test_resolve_sogo5_root(path, resource_path):
    assert DavResourceResolver.resolve(path=path, context=SOGO5_CONTEXT).path == resource_path


def test_resolve_sogo5_root_with_alias():
    calendar = DavResourceResolver.resolve(
        path="alice@example.org!Work/Calendar/personal/", context=_context(alias="Work", root="/SOGo/dav/")
    )
    assert calendar.path == "/SOGo/dav/alice@example.org!Work/Calendar/personal/"


# ========== Tests for the calendar objects ==========


@pytest.mark.parametrize(
    "path, resource_path",
    [
        ("alice@example.org/Calendar/personal/k-event.ics", "/dav/alice@example.org/Calendar/personal/k-event.ics"),
        ("alice@example.org/Calendar/k-default/k-event.ics/", "/dav/alice@example.org/Calendar/k-default/k-event.ics"),
    ],
)
def test_resolve_calendar_object(path, resource_path):
    resource = DavResourceResolver.resolve(path=path, context=CONTEXT)
    assert isinstance(resource, DavCalendarObjectResource)
    assert resource.path == resource_path
    assert (
        resource.properties(frozenset({DavName(namespace="DAV:", name="getetag")}))[
            DavName(namespace="DAV:", name="getetag")
        ]
        == '"v1"'
    )


def test_resolve_calendar_object_sogo5_root():
    resource = DavResourceResolver.resolve(
        path="alice@example.org/Calendar/personal/k-event.ics", context=SOGO5_CONTEXT
    )
    assert resource.path == "/SOGo/dav/alice@example.org/Calendar/personal/k-event.ics"


def test_find():
    context = _context()
    assert DavResourceResolver.find(path="alice@example.org/Calendar/personal/k-event.ics", context=context) is not None
    assert DavResourceResolver.find(path="alice@example.org/Calendar/personal/unknown.ics", context=context) is None


# ========== Tests for the scheduling collections ==========


@pytest.mark.parametrize(
    "path, resource_class",
    [
        ("alice@example.org/Calendar/outbox", DavScheduleOutboxResource),
        ("alice@example.org/Calendar/inbox/", DavScheduleInboxResource),
    ],
)
def test_resolve_schedule_box(path, resource_class):
    resource = DavResourceResolver.resolve(path=path, context=CONTEXT)
    assert isinstance(resource, resource_class)
    assert resource.path == "/dav/alice@example.org/Calendar/" + path.rstrip("/").rsplit("/", 1)[1] + "/"


@pytest.mark.parametrize("path", ["alice@example.org/Calendar/outbox/x.ics", "alice@example.org/Calendar/inbox/x.ics"])
def test_resolve_schedule_box_member_not_found(path):
    with pytest.raises(RequestException) as ex:
        DavResourceResolver.resolve(path=path, context=CONTEXT)
    assert ex.value.error == err.ERROR_DAV_RESOURCE_NOT_FOUND


@pytest.mark.parametrize("path", ["alice@example.org/Calendar/outbox/", "alice@example.org/Calendar/inbox/"])
def test_resolve_schedule_box_without_scheduling(monkeypatch, path):
    monkeypatch.setattr(FakeCalendarInterface, "scheduling", False)
    with pytest.raises(RequestException) as ex:
        DavResourceResolver.resolve(path=path, context=CONTEXT)
    assert ex.value.error == err.ERROR_DAV_RESOURCE_NOT_FOUND



# ========== Tests for the files of the objects ==========

FILE_KEY = "0b8a7c1e-3f2d-4b6a-9c5e-1d2f3a4b5c6d"


def test_resolve_file_of_an_object():
    resource = DavResourceResolver.resolve(
        path=f"alice@example.org/Calendar/personal/k-event.ics/{FILE_KEY}", context=CONTEXT
    )
    assert isinstance(resource, DavCalendarFileResource)
    assert resource.path == f"/dav/alice@example.org/Calendar/personal/k-event.ics/{FILE_KEY}"


@pytest.mark.parametrize(
    "path",
    [
        f"alice@example.org/Calendar/personal/unknown.ics/{FILE_KEY}",
        f"alice@example.org/Calendar/personal/k-event/{FILE_KEY}",
        f"alice@example.org/Calendar/personal/k-event.ics/{FILE_KEY.upper()}",
        f"alice@example.org/Calendar/personal/k-event.ics/{FILE_KEY}/more",
    ],
)
def test_resolve_file_not_found(path):
    with pytest.raises(RequestException) as ex:
        DavResourceResolver.resolve(path=path, context=CONTEXT)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


# ========== Tests for the address books ==========


@pytest.mark.parametrize(
    "path, resource_type",
    [
        ("alice@example.org/Contacts/personal", DavAddressBookResource),
        ("alice@example.org/Contacts/personal/u1.vcf", DavAddressObjectResource),
    ],
)
def test_resolve_addressbooks(path, resource_type):
    assert isinstance(DavResourceResolver.resolve(path=path, context=CONTEXT), resource_type)
    [interface] = FakeContactInterface.instances
    assert (interface.built_with["default_addressbook_name"], interface.built_with["addressbook_alias"]) == (
        "personal", None
    )


@pytest.mark.parametrize(
    "path",
    [
        "alice@example.org/Contacts/unknown",
        "alice@example.org/Contacts/personal/unknown.vcf",
        "alice@example.org/Contacts/personal/u1.ics",
        "alice@example.org/Contacts/personal/u1.vcf/x",
    ],
)
def test_resolve_unknown_addressbook_paths(path):
    with pytest.raises(RequestException) as exc_info:
        DavResourceResolver.resolve(path=path, context=CONTEXT)
    assert exc_info.value.error == err.ERROR_DAV_RESOURCE_NOT_FOUND


def test_contact_interface_built_for_the_address_books_only():
    DavResourceResolver.resolve(path="alice@example.org/Calendar/personal", context=CONTEXT)
    assert FakeContactInterface.instances == []


@pytest.mark.parametrize("path", ["alice@example.org/Contacts", "alice@example.org/Contacts/personal/u1.vcf"])
def test_address_books_not_found_without_carddav(path):
    FakeContactInterface.serving = False
    with pytest.raises(RequestException) as exc_info:
        DavResourceResolver.resolve(path=path, context=CONTEXT)
    assert exc_info.value.error == err.ERROR_DAV_RESOURCE_NOT_FOUND


# ========== Tests for the module access ==========


def _context_with_modules(*modules):
    access = ModuleAccess()
    access.calendar, access.contact = "calendar" in modules, "contact" in modules
    return replace(CONTEXT, account=replace(CONTEXT.account, access=access))


@pytest.mark.parametrize(
    "path",
    [
        "alice@example.org/Calendar/",
        "alice@example.org/Calendar/k-work",
        "alice@example.org/Calendar/k-default/k-event.ics",
        "alice@example.org/Calendar/outbox/",
        "alice@example.org/Calendar/inbox/",
        "bob@example.org/freebusy.ifb",
    ],
)
def test_calendars_not_found_without_the_calendar_module(path):
    """A user whose domain or user source refuses the calendar module (SOGO_D_MODULE_ACCESS, US_MODULE_ACCESS)
    reaches no calendar, as over the REST API."""
    with pytest.raises(RequestException) as exc_info:
        DavResourceResolver.resolve(path=path, context=_context_with_modules("contact"))
    assert exc_info.value.error == err.ERROR_DAV_RESOURCE_NOT_FOUND


@pytest.mark.parametrize("path", ["alice@example.org/Contacts", "alice@example.org/Contacts/personal/u1.vcf"])
def test_address_books_not_found_without_the_contact_module(path):
    with pytest.raises(RequestException) as exc_info:
        DavResourceResolver.resolve(path=path, context=_context_with_modules("calendar"))
    assert exc_info.value.error == err.ERROR_DAV_RESOURCE_NOT_FOUND


def test_principal_found_without_any_module():
    resource = DavResourceResolver.resolve(path="alice@example.org/", context=_context_with_modules())
    assert isinstance(resource, DavPrincipalResource)

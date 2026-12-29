"""Unit tests for the calendars and the address books created and deleted over DAV - the interfaces are fakes."""

import pytest

from app.auth.User import User
from app.dav.model.DavAccount import DavAccount
from app.dav.resource.DavAddressBookHomeResource import DavAddressBookHomeResource
from app.dav.resource.DavAddressBookResource import DavAddressBookResource
from app.dav.resource.DavCalendarHomeResource import DavCalendarHomeResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR,
    CARDDAV_ADDRESSBOOK,
    DAV_BIND,
    DAV_COLLECTION,
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_DISPLAYNAME,
    DAV_UNBIND,
    DAV_WRITE_PROPERTIES,
)
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.MkcolRequest import MkcolRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException

ACCOUNT = DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/")
CALENDAR_TYPES = frozenset({DAV_COLLECTION, CALDAV_CALENDAR})
BOOK_TYPES = frozenset({DAV_COLLECTION, CARDDAV_ADDRESSBOOK})
PROPS = DavProps(values={DAV_DISPLAYNAME: DavText(value="Work")})


class FakeInterface:
    """The calendar and the contact interfaces: the collections created and deleted, or the error of a deletion."""

    def __init__(self, error=None):
        self.created = []
        self.deleted = []
        self.error = error

    def schedules(self):
        return False

    def create_calendar(self, name, props):
        self.created.append(("calendar", name, props))

    def create_addressbook(self, name, props):
        if self.error:
            raise RequestException(error=self.error)
        self.created.append(("address book", name, props))

    def delete_calendar(self, calendar_name):
        self._delete(calendar_name)

    def delete_addressbook(self, addressbook_name):
        self._delete(addressbook_name)

    def update_calendar(self, calendar_name, props):
        self._delete(calendar_name)

    def update_addressbook(self, addressbook_name, props):
        self._delete(addressbook_name)

    def _delete(self, name):
        if self.error:
            raise RequestException(error=self.error)
        self.deleted.append(name)


# ========== Tests for create_collection ==========


def test_calendar_created_in_its_home():
    interface = FakeInterface()
    DavCalendarHomeResource(account=ACCOUNT, calendar_interface=interface).create_collection(
        name="1F2E-ab9", mkcol=MkcolRequest(resource_types=CALENDAR_TYPES, props=PROPS)
    )
    assert interface.created == [("calendar", "1F2E-ab9", PROPS)]


def test_address_book_created_in_its_home():
    interface = FakeInterface()
    DavAddressBookHomeResource(account=ACCOUNT, contact_interface=interface).create_collection(
        name="1F2E-ab9", mkcol=MkcolRequest(resource_types=BOOK_TYPES, props=PROPS)
    )
    assert interface.created == [("address book", "1F2E-ab9", PROPS)]


def test_address_book_refused_through_an_alias():
    interface = FakeInterface(error=err.ERROR_CONTACT_ACCESS_DENIED)
    with pytest.raises(DavPrivilegeException) as ex:
        DavAddressBookHomeResource(account=ACCOUNT, contact_interface=interface).create_collection(
            name="1F2E-ab9", mkcol=MkcolRequest(resource_types=BOOK_TYPES)
        )
    assert (ex.value.href.path, ex.value.privilege) == ("/dav/alice@example.org/Contacts/", DAV_BIND)


@pytest.mark.parametrize(
    "resource_types, error",
    [
        (frozenset({DAV_COLLECTION}), err.ERROR_DAV_RESOURCETYPE_INVALID),
        (frozenset({DAV_COLLECTION, CALDAV_CALENDAR, CARDDAV_ADDRESSBOOK}), err.ERROR_DAV_RESOURCETYPE_INVALID),
        (BOOK_TYPES, err.ERROR_DAV_ADDRESSBOOK_LOCATION_INVALID),
    ],
)
def test_collection_refused_in_the_home_of_the_calendars(resource_types, error):
    interface = FakeInterface()
    with pytest.raises(RequestException) as ex:
        DavCalendarHomeResource(account=ACCOUNT, calendar_interface=interface).create_collection(
            name="new", mkcol=MkcolRequest(resource_types=resource_types)
        )
    assert ex.value.error is error
    assert not interface.created


def test_calendar_refused_in_a_calendar():
    interface = FakeInterface()
    calendar = DavCalendarResource(account=ACCOUNT, name="work", properties=DavProps(), calendar_interface=interface)
    with pytest.raises(RequestException) as ex:
        calendar.create_collection(name="new", mkcol=MkcolRequest(resource_types=CALENDAR_TYPES))
    assert ex.value.error is err.ERROR_DAV_CALENDAR_LOCATION_INVALID


@pytest.mark.parametrize("name", ["My calendar", "bob_A_example_D_org_personal", "x" * 65, "café"])
def test_calendar_refused_under_a_name_that_is_no_key(name):
    interface = FakeInterface()
    with pytest.raises(RequestException) as ex:
        DavCalendarHomeResource(account=ACCOUNT, calendar_interface=interface).create_collection(
            name=name, mkcol=MkcolRequest(resource_types=CALENDAR_TYPES)
        )
    assert ex.value.error is err.ERROR_DAV_CALENDAR_LOCATION_INVALID
    assert not interface.created


def test_collection_with_a_value_refused_not_created():
    interface = FakeInterface()
    refused = {DAV_DISPLAYNAME: err.ERROR_DAV_PROPERTY_VALUE_INVALID}
    with pytest.raises(DavPropertyException) as ex:
        DavCalendarHomeResource(account=ACCOUNT, calendar_interface=interface).create_collection(
            name="new", mkcol=MkcolRequest(resource_types=CALENDAR_TYPES, refused=refused)
        )
    assert ex.value.refused == refused
    assert not interface.created


# ========== Tests for delete ==========


def test_calendar_deleted():
    interface = FakeInterface()
    calendar = DavCalendarResource(account=ACCOUNT, name="work", properties=DavProps(), calendar_interface=interface)
    assert "DELETE" in calendar.methods()
    calendar.delete()
    assert interface.deleted == ["work"]


def test_calendar_shared_with_the_user_not_deleted():
    interface = FakeInterface(error=err.ERROR_CALENDAR_ACCESS_DENIED)
    calendar = DavCalendarResource(account=ACCOUNT, name="bob_A_x", properties=DavProps(), calendar_interface=interface)
    with pytest.raises(DavPrivilegeException) as ex:
        calendar.delete()
    assert (ex.value.href.path, ex.value.privilege) == ("/dav/alice@example.org/Calendar/", DAV_UNBIND)


def test_default_calendar_not_deleted():
    interface = FakeInterface(error=err.ERROR_CALENDAR_DEFAULT_NOT_DELETABLE)
    calendar = DavCalendarResource(
        account=ACCOUNT, name="personal", properties=DavProps(), calendar_interface=interface
    )
    with pytest.raises(RequestException) as ex:
        calendar.delete()
    assert ex.value.error is err.ERROR_CALENDAR_DEFAULT_NOT_DELETABLE


def test_address_book_deleted():
    interface = FakeInterface()
    book = DavAddressBookResource(account=ACCOUNT, name="work", properties=DavProps(), contact_interface=interface)
    assert "DELETE" in book.methods()
    book.delete()
    assert interface.deleted == ["work"]


def test_directory_not_deleted():
    interface = FakeInterface(error=err.ERROR_CONTACT_ACCESS_DENIED)
    book = DavAddressBookResource(account=ACCOUNT, name="public", properties=DavProps(), contact_interface=interface)
    with pytest.raises(DavPrivilegeException) as ex:
        book.delete()
    assert (ex.value.href.path, ex.value.privilege) == ("/dav/alice@example.org/Contacts/", DAV_UNBIND)


# ========== Tests for update_properties ==========

WRITABLE = DavProps(values={DAV_CURRENT_USER_PRIVILEGE_SET: DavPrivilegeSet(privileges=(DAV_WRITE_PROPERTIES,))})


def test_default_calendar_not_renamed():
    interface = FakeInterface(error=err.ERROR_CALENDAR_DEFAULT_NOT_RENAMABLE)
    calendar = DavCalendarResource(account=ACCOUNT, name="personal", properties=WRITABLE, calendar_interface=interface)
    with pytest.raises(DavPropertyException) as ex:
        calendar.update_properties(PROPS)
    assert ex.value.refused == {DAV_DISPLAYNAME: err.ERROR_CALENDAR_DEFAULT_NOT_RENAMABLE}


def test_default_address_book_not_renamed():
    interface = FakeInterface(error=err.ERROR_CONTACT_DEFAULT_NOT_RENAMABLE)
    book = DavAddressBookResource(account=ACCOUNT, name="personal", properties=WRITABLE, contact_interface=interface)
    with pytest.raises(DavPropertyException) as ex:
        book.update_properties(PROPS)
    assert ex.value.refused == {DAV_DISPLAYNAME: err.ERROR_CONTACT_DEFAULT_NOT_RENAMABLE}

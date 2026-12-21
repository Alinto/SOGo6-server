"""Unit tests for the resources of the address books - the contact interface is a fake."""

import pytest

from app.auth.User import User
from app.dav.model.DavAccount import DavAccount
from app.dav.resource.DavAddressBookHomeResource import DavAddressBookHomeResource
from app.dav.resource.DavAddressBookResource import DavAddressBookResource
from app.dav.resource.DavAddressObjectResource import DavAddressObjectResource
from app.dav.resource.DavPrincipalResource import DavPrincipalResource
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavProtocolConst import (
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_READ,
    DAV_SUPPORTED_PRIVILEGE_SET,
    DAV_WRITE,
    DAV_WRITE_PROPERTIES,
)
from app.manager.dav.protocol.model.AddressDataRequest import AddressDataRequest
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavText import DavText
from app.utils import errors as err
from app.utils.exceptions import RequestException

ACCOUNT = DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/")
HOME = "/dav/alice@example.org/Contacts/"
GETETAG = DavName(namespace="DAV:", name="getetag")
RESOURCETYPE = DavName(namespace="DAV:", name="resourcetype")
OBJECT = DavProps(values={GETETAG: DavText(value='"c1"')})


class FakeContactInterface:
    def __init__(self):
        self.vcards = []
        self.named = []

    def get_all_addressbooks(self):
        return {"personal": DavProps(values={})}

    def get_addressbook_home(self):
        return DavProps(values={DAV_CURRENT_USER_PRIVILEGE_SET: DavPrivilegeSet(privileges=(DAV_READ, DAV_WRITE))})

    def get_all_contacts(self, addressbook_name, object_names=None):
        self.named.append(object_names)
        found = {"u1.vcf": OBJECT, "l1.vcf": OBJECT}
        return found if object_names is None else {name: found[name] for name in object_names if name in found}

    def create_contact(self, addressbook_name, object_name, body):
        self.written = ("create", object_name, body)
        if object_name == "denied.vcf":
            raise RequestException(error=err.ERROR_CONTACT_ACCESS_DENIED)

    def update_contact(self, addressbook_name, object_name, body):
        self.written = ("update", object_name, body)

    def delete_contact(self, addressbook_name, object_name):
        raise RequestException(error=err.ERROR_CONTACT_ACCESS_DENIED)

    def get_contact_vcard(self, addressbook_name, object_name, version):
        self.vcards.append((addressbook_name, object_name, version))
        return f"BEGIN:VCARD\r\nVERSION:{version}\r\nEND:VCARD\r\n"


def _object(interface):
    return DavAddressObjectResource(
        account=ACCOUNT,
        addressbook_name="personal",
        object_name="u1.vcf",
        properties=OBJECT,
        contact_interface=interface,
    )


# ========== Tests for the home and the address book ==========


def test_home_lists_the_address_books():
    home = DavAddressBookHomeResource(account=ACCOUNT, contact_interface=FakeContactInterface())
    assert [child.path for child in home.children()] == [f"{HOME}personal/"]
    assert DavAddressBookHomeResource(account=ACCOUNT).children() == []


def test_home_has_the_privileges_its_interface_gives():
    home = DavAddressBookHomeResource(account=ACCOUNT, contact_interface=FakeContactInterface())
    assert home.properties()[DAV_CURRENT_USER_PRIVILEGE_SET] == DavPrivilegeSet(privileges=(DAV_READ, DAV_WRITE))
    assert home.properties()[DAV_SUPPORTED_PRIVILEGE_SET] == DavAddressBookResource.SUPPORTED_PRIVILEGES
    assert not {DAV_CURRENT_USER_PRIVILEGE_SET, DAV_SUPPORTED_PRIVILEGE_SET} & set(
        DavAddressBookHomeResource(account=ACCOUNT).properties()
    )


def test_address_book_lists_and_names_its_objects():
    interface = FakeContactInterface()
    book = DavAddressBookResource(
        account=ACCOUNT, name="personal", properties=DavProps(values={}), contact_interface=interface
    )
    assert book.properties()[RESOURCETYPE] == DavResourceType(
        types=(
            DavName(namespace="DAV:", name="collection"),
            DavName(namespace="urn:ietf:params:xml:ns:carddav", name="addressbook"),
        )
    )
    assert [child.path for child in book.children()] == [f"{HOME}personal/u1.vcf", f"{HOME}personal/l1.vcf"]
    named = book.resources_named(
        (
            DavHref(path=f"{HOME}personal/l1.vcf"),
            DavHref(path=f"{HOME}personal/x.ics"),
            DavHref(path=f"{HOME}other/u1.vcf"),
        )
    )
    assert list(named) == [f"{HOME}personal/l1.vcf"]
    assert interface.named[-1] == ["l1.vcf"]


# ========== Tests for the address object ==========


def test_get_answers_vcard_3():
    interface = FakeContactInterface()
    content = _object(interface).content()
    assert (content.content_type, content.etag, interface.vcards) == (
        "text/vcard; charset=utf-8",
        '"c1"',
        [("personal", "u1.vcf", "3.0")],
    )


def test_report_answers_the_version_asked():
    interface = FakeContactInterface()
    assert "VERSION:4.0" in _object(interface).address_data(AddressDataRequest(version="4.0"))


@pytest.mark.parametrize(
    "address_data",
    [AddressDataRequest(version="2.1"), AddressDataRequest(media_type="application/vcard+json", version="4.0")],
)
def test_report_refuses_another_type_or_version(address_data):
    with pytest.raises(RequestException) as exc_info:
        _object(FakeContactInterface()).address_data(address_data)
    assert exc_info.value.error == err.ERROR_DAV_ADDRESS_DATA_CONVERSION_NOT_SUPPORTED


# ========== Tests for the writes ==========


def _book(interface):
    return DavAddressBookResource(
        account=ACCOUNT, name="personal", properties=DavProps(values={}), contact_interface=interface
    )


def test_create_and_replace():
    interface = FakeContactInterface()
    _book(interface).create_member(name="new.vcf", body=b"BEGIN:VCARD", media_type="text/x-vcard", charset=None)
    assert interface.written == ("create", "new.vcf", "BEGIN:VCARD")
    _object(interface).write(body="BEGIN:VCARD é".encode(), media_type="text/vcard", charset="UTF-8")
    assert interface.written == ("update", "u1.vcf", "BEGIN:VCARD é")


def test_object_serves_no_post():
    assert "POST" not in _object(FakeContactInterface()).methods()


def test_create_under_a_name_that_is_no_object():
    with pytest.raises(RequestException) as exc_info:
        _book(FakeContactInterface()).create_member(name="new.ics", body=b"", media_type="text/vcard", charset=None)
    assert exc_info.value.error == err.ERROR_DAV_RESOURCE_NOT_FOUND


@pytest.mark.parametrize(
    "body, media_type, charset, error",
    [
        (b"BEGIN:VCARD", "text/x-vlist", None, err.ERROR_DAV_ADDRESS_DATA_NOT_SUPPORTED),
        (b"BEGIN:VCARD", "text/vcard", "iso-8859-1", err.ERROR_DAV_ADDRESS_DATA_NOT_SUPPORTED),
        (b"\xff\xfe", "text/vcard", None, err.ERROR_DAV_ADDRESS_DATA_INVALID),
        (b"x" * (4 * 1024 * 1024 + 1), "text/vcard", None, err.ERROR_DAV_ADDRESS_OBJECT_TOO_LARGE),
    ],
)
def test_body_refused(body, media_type, charset, error):
    with pytest.raises(RequestException) as exc_info:
        DavAddressObjectResource.read_body(body=body, media_type=media_type, charset=charset)
    assert exc_info.value.error == error


def test_rights_refused_name_the_privilege():
    interface = FakeContactInterface()
    with pytest.raises(DavPrivilegeException) as exc_info:
        _book(interface).create_member(name="denied.vcf", body=b"", media_type="text/vcard", charset=None)
    assert (exc_info.value.href.path, exc_info.value.privilege.name.name) == (f"{HOME}personal/", "bind")
    with pytest.raises(DavPrivilegeException) as exc_info:
        _object(interface).delete()
    assert (exc_info.value.href.path, exc_info.value.privilege.name.name) == (f"{HOME}personal/", "unbind")


# ========== Tests for the directory gateway ==========


class FakeDirectories:
    def __init__(self, directories, serving=True):
        self.directories = directories
        self.serving = serving

    def serves(self):
        return self.serving

    def get_all_directories(self):
        return self.directories


def test_principal_names_the_directories():
    gateway = DavName(namespace="urn:ietf:params:xml:ns:carddav", name="directory-gateway")
    principal = DavPrincipalResource(
        account=ACCOUNT, calendar_interface=FakeCalendarInterface(), contact_interface=FakeDirectories(["public"])
    )
    assert principal.properties()[gateway] == DavHrefs(hrefs=(DavHref(path=f"{HOME}public/"),))
    without = DavPrincipalResource(
        account=ACCOUNT, calendar_interface=FakeCalendarInterface(), contact_interface=FakeDirectories([])
    )
    assert gateway not in without.properties()
    disabled = DavPrincipalResource(account=ACCOUNT, calendar_interface=FakeCalendarInterface(),
                                    contact_interface=FakeDirectories(["public"], serving=False)).properties()
    assert gateway not in disabled
    assert DavName(namespace="urn:ietf:params:xml:ns:carddav", name="addressbook-home-set") not in disabled


class FakeCalendarInterface:
    def schedules(self):
        return False


def test_body_with_a_nul_character_refused():
    with pytest.raises(RequestException) as exc_info:
        DavAddressObjectResource.read_body(body=b"BEGIN:VCARD\x00", media_type="text/vcard", charset=None)
    assert exc_info.value.error == err.ERROR_DAV_ADDRESS_DATA_INVALID


# ========== Tests for PROPPATCH on an address book ==========


class _RenamingInterface(FakeContactInterface):
    """The contacts module refusing or recording the change of the properties of an address book."""

    def __init__(self, error=None):
        super().__init__()
        self.error = error
        self.updated = None

    def update_addressbook(self, addressbook_name, props):
        if self.error is not None:
            raise RequestException(error=self.error)
        self.updated = (addressbook_name, props)


_RENAMED = DavProps(values={DavName(namespace="DAV:", name="displayname"): DavText(value="Work")})


def _book_granted(interface, privileges):
    properties = DavProps(values={DAV_CURRENT_USER_PRIVILEGE_SET: DavPrivilegeSet(privileges=privileges)})
    return DavAddressBookResource(account=ACCOUNT, name="personal", properties=properties, contact_interface=interface)


def test_address_book_properties_lacking_privilege():
    """A user not granted write-properties is refused before anything is written (RFC 3744 section 7.1.1)."""
    interface = _RenamingInterface()
    with pytest.raises(DavPrivilegeException) as ex:
        _book_granted(interface, (DAV_READ,)).update_properties(_RENAMED)
    assert (ex.value.error, ex.value.privilege.name.name) == (err.ERROR_CONTACT_ACCESS_DENIED, "write-properties")
    assert ex.value.href.path.endswith("/Contacts/personal/")
    assert interface.updated is None


def test_address_book_properties_refused_by_the_module():
    interface = _RenamingInterface(error=err.ERROR_CONTACT_ACCESS_DENIED)
    with pytest.raises(DavPrivilegeException) as ex:
        _book_granted(interface, (DAV_READ, DAV_WRITE_PROPERTIES)).update_properties(_RENAMED)
    assert ex.value.privilege.name.name == "write-properties"


def test_address_book_properties_written():
    interface = _RenamingInterface()
    _book_granted(interface, (DAV_READ, DAV_WRITE_PROPERTIES)).update_properties(_RENAMED)
    assert interface.updated == ("personal", _RENAMED)

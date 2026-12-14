"""Unit tests for the serializers of the properties of the address books and of their contacts and lists."""

import pytest

from app.dav.serializer.CardAddressBookSerializerDavProps import CardAddressBookSerializerDavProps
from app.dav.serializer.CardContactSerializerDavProps import CardContactSerializerDavProps
from app.dav.serializer.CardListSerializerDavProps import CardListSerializerDavProps
from app.factory.share.shareContact import FULL_MODIFY_RIGHTS
from app.manager.dav.protocol.model.DavAddressDataTypeSet import DavAddressDataTypeSet
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavText import DavText
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.CardContact import CardContact
from app.module.contact.model.CardList import CardList

PRIVILEGES = DavName(namespace="DAV:", name="current-user-privilege-set")
GETETAG = DavName(namespace="DAV:", name="getetag")


def _dav(name):
    return DavPrivilege(name=DavName(namespace="DAV:", name=name))


def _privileges(book):
    value = CardAddressBookSerializerDavProps().serialize(book).values[PRIVILEGES]
    assert isinstance(value, DavPrivilegeSet)
    return value.privileges


# ========== Tests for CardAddressBookSerializerDavProps ==========


def test_owned_address_book():
    book = CardAddressBook(
        user_uid="alice@example.org",
        name="Personal",
        key="ab-k",
        ctag=7,
        description="Mine",
        rights=dict(FULL_MODIFY_RIGHTS),
    )
    values = CardAddressBookSerializerDavProps().serialize(book).values
    assert values[DavName(namespace="DAV:", name="displayname")] == DavText(value="Personal")
    assert values[DavName(namespace="http://calendarserver.org/ns/", name="getctag")] == DavText(value="7")
    assert values[DavName(namespace="urn:ietf:params:xml:ns:carddav", name="addressbook-description")] == DavText(
        value="Mine"
    )
    assert values[DavName(namespace="urn:ietf:params:xml:ns:carddav", name="supported-address-data")] == (
        DavAddressDataTypeSet(versions=("3.0", "4.0"))
    )
    assert set(_privileges(book)) == {
        _dav("read"),
        _dav("write"),
        _dav("write-properties"),
        _dav("write-content"),
        _dav("bind"),
        _dav("unbind"),
    }


@pytest.mark.parametrize(
    "rights, subscribed, privileges",
    [
        ({"can_view": True}, True, {"read"}),
        ({"can_view": True, "can_edit_objects": True}, True, {"read", "write-properties", "write-content"}),
        ({"can_view": True, "can_edit_objects": True}, False, {"read", "write-content"}),
        ({"can_view": True, "can_create_objects": True, "can_erase_objects": True}, True, {"read", "bind", "unbind"}),
    ],
)
def test_shared_address_book(rights, subscribed, privileges):
    """A user writing the objects of an address book shared with it writes the properties of one it subscribed to:
    its own name for it."""
    book = CardAddressBook(user_uid="bob@example.org", name="Bob", key="ab-b", rights=rights, subscribed=subscribed)
    assert set(_privileges(book)) == {_dav(name) for name in privileges}


def test_without_rights_read_only():
    assert _privileges(CardAddressBook(user_uid="bob@example.org", name="Bob", key="ab-b")) == (_dav("read"),)


# ========== Tests for the entity tags ==========


def test_contact_entity_tag_changes_with_the_contact():
    serializer = CardContactSerializerDavProps()
    contact = CardContact(uid="u1", key="ct-1", display_name="John")
    etag = serializer.serialize(contact).values[GETETAG]
    assert serializer.serialize(CardContact(uid="u1", key="ct-1", display_name="John")).values[GETETAG] == etag
    assert serializer.serialize(CardContact(uid="u1", key="ct-1", display_name="Johnny")).values[GETETAG] != etag


def test_list_entity_tag_changes_with_its_members():
    serializer = CardListSerializerDavProps()
    etag = serializer.serialize(CardList(name="Team", uid="l1", key="lst-1", members=["ct-1"])).values[GETETAG]
    assert (
        serializer.serialize(CardList(name="Team", uid="l1", key="lst-1", members=["ct-1", "ct-2"])).values[GETETAG]
        != etag
    )

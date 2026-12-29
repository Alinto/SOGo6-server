"""Unit tests for InterfaceDavContact - the contacts module is a fake, the serializers are the ones of the server."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

import app.interface.contact.InterfaceDavContact as interface_module
from app.auth.User import User
from app.config.settings.DomainSettings import CalendarContactSettings
from app.dav.serializer.CardAddressBookDeserializerDavProps import CardAddressBookDeserializerDavProps
from app.dav.serializer.CardAddressBookSerializerDavProps import CardAddressBookSerializerDavProps
from app.dav.serializer.CardContactSerializerDavProps import CardContactSerializerDavProps
from app.dav.serializer.CardListSerializerDavProps import CardListSerializerDavProps
from app.factory.share.shareContact import FULL_MODIFY_RIGHTS
from app.interface.contact.InterfaceDavContact import InterfaceDavContact
from app.interface.contact.InterfaceDavContactApple import InterfaceDavContactApple
from app.interface.contact.InterfaceDavContactMacos import InterfaceDavContactMacos
from app.manager.dav.protocol.DavPropertyException import DavPropertyException
from app.manager.dav.protocol.DavProtocolConst import DAV_CURRENT_USER_PRIVILEGE_SET, DAV_GETETAG
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.CardContact import CardContact
from app.module.contact.model.CardList import CardList
from app.module.contact.model.enums.CardSourceType import CardSourceType
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException

ALICE = "alice@example.org"
PHOTOS_LOADED = {
    "sogo:file:photo-1": "data:image/png;base64,iVBORw0KGgo=",
    "sogo:file:photo-2": "data:image/png;base64,R0lGODlh",
}
DISPLAYNAME = DavName(namespace="DAV:", name="displayname")


class FakeModule:
    def __init__(self, process_setting, cache=None):
        self.books = [
            CardAddressBook(user_uid=ALICE, name="Personal", key="ab-p", is_default=True),
            CardAddressBook(user_uid=ALICE, name="Work", key="ab-w"),
            CardAddressBook(user_uid="bob@example.org", name="Bob's", key="ab-b", is_default=True),
        ]
        self.shared = [
            CardAddressBook(
                user_uid="carol@example.org", name="Carol", key="ab-c", subscribed=False, rights={"can_view": True}
            ),
        ]
        self.contacts = [
            CardContact(uid="u1", key="ct-1", object_name="u1.vcf", display_name="John"),
            CardContact(uid="u2", key="ct-2", object_name="card-2.vcf", display_name="Jane"),
        ]
        self.lists = [CardList(name="Team", uid="l1", key="lst-1", object_name="l1.vcf", members=["ct-1"])]
        self.reads = []
        self.photo_reads = []
        self.exports = 0
        self.failure = None

    def set_anyone_scope(self, scope):
        self.anyone_scope = scope

    def get_all_addressbooks(self, user):
        return list(self.books)

    def get_rights_on(self, user, book):
        return dict(FULL_MODIFY_RIGHTS) if book.user_uid == user.uid else {"can_view": True}

    def get_shared_addressbooks(self, user):
        return list(self.shared)

    def get_contacts(
        self,
        user,
        addressbook_key=None,
        resolve_ab=True,
        object_names=None,
        resolve_images=True,
        keep_photo_references=False,
    ):
        self.reads.append((addressbook_key, object_names))
        self.photo_reads.append((object_names, resolve_images, keep_photo_references))
        found = [c for c in self.contacts if object_names is None or c.object_name in object_names]
        if resolve_images:
            found = [replace(c, photos=[PHOTOS_LOADED.get(photo, photo) for photo in c.photos]) for c in found]
        elif not keep_photo_references:
            found = [replace(c, photos=[photo for photo in c.photos if photo not in PHOTOS_LOADED]) for c in found]
        return found, len(found)

    def get_all_lists(self, user, addressbook_key, object_names=None):
        found = [c for c in self.lists if object_names is None or c.object_name in object_names]
        return found, len(found)

    def create_contact(self, user, addressbook_key, contact):
        if self.failure:
            raise RequestException(error=self.failure)
        self.written = ("create_contact", addressbook_key, contact)

    def create_list(self, user, addressbook_key, card_list):
        self.written = ("create_list", addressbook_key, card_list)

    def update_contact(self, user, addressbook_key, key, contact_update):
        self.written = ("update_contact", key, contact_update)

    def update_list(self, user, addressbook_key, key, list_update):
        self.written = ("update_list", key, list_update)

    def delete_contact(self, user, addressbook_key, key):
        self.written = ("delete_contact", key)

    def delete_list(self, user, addressbook_key, key):
        self.written = ("delete_list", key)

    def update_addressbook(self, user, key, updates):
        self.written = ("update_addressbook", key, updates)

    def create_addressbook(self, user, book):
        self.written = ("create_addressbook", user.uid, book)
        return book

    def delete_addressbook(self, user, key):
        self.written = ("delete_addressbook", key)
        return ["<default>", "bob@example.org"]

    def get_list_for_export(self, user, addressbook_key, key):
        self.exports += 1
        card_list = next(c for c in self.lists if c.key == key)
        card_list.member_contacts = [c for c in self.contacts if c.key in card_list.members]
        return card_list


class FakeUserModule:
    def __init__(self, process_setting, user_domain_settings):
        self.renamed = []

    def update_folder_personal_settings(self, uid, resource, folder_id, settings, owner_key="SUBS"):
        self.renamed.append((uid, resource, folder_id, settings["name"], owner_key))

    def add_folder_key(self, uid, folder_type, key):
        self.folders_added = (uid, folder_type, key)

    def remove_folder_key(self, uid, folder_type, key, owner_key="OWNER"):
        self.folders_removed = (uid, folder_type, key, owner_key)


ENTRIES = {
    "jdoe": {
        "key": "jdoe",
        "addressbook_key": "public",
        "uid": "jdoe",
        "kind": "individual",
        "first_name": "John Doe",
        "emails": [{"value": "jdoe@example.org", "types": ["work"], "pref": 1}],
    },
}


class FakeUserSources:
    auto_search = False

    def __init__(self):
        self.all_user_sources = {"public": SimpleNamespace(US_AUTO_SEARCH=FakeUserSources.auto_search)}
        self.searches = []
        self.read_by_uid = []

    @staticmethod
    def init_from_domain_settings(domain_settings):
        return FakeUserSources()

    def list_user_sources(self):
        return [{"key": "public", "name": "Directory", "description": "", "source_type": "ldap"}]

    def search_for_one_us(self, us_uid, search, user, limit=100, offset=0):
        self.searches.append((us_uid, search, limit))
        return 1, [entry for entry in ENTRIES.values() if search.lower() in entry["first_name"].lower()]

    def search_for_one_user_in_one_us(self, user, us_uid, user_uid):
        self.read_by_uid.append(user_uid)
        return ENTRIES.get(user_uid, {})


@pytest.fixture(autouse=True)
def fake_module(monkeypatch):
    monkeypatch.setattr(interface_module, "ModuleContact", FakeModule)
    monkeypatch.setattr(interface_module, "ModuleUserProfile", FakeUserModule)
    monkeypatch.setattr(interface_module, "ModuleUserSource", FakeUserSources)
    FakeUserSources.auto_search = False


def _interface(alias=None, enabled=True):
    return InterfaceDavContact(
        process_setting=None,
        user=User(ALICE, "secret"),
        user_domain_settings={CalendarContactSettings.subparent: {"SOGO_D_CARDAV_ENABLED": enabled}},
        cache=None,
        addressbook_serializer=CardAddressBookSerializerDavProps(),
        addressbook_deserializer=CardAddressBookDeserializerDavProps(),
        contact_serializer=CardContactSerializerDavProps(),
        list_serializer=CardListSerializerDavProps(),
        default_addressbook_name="personal",
        addressbook_alias=alias,
    )


# ========== Tests for the address books ==========


def test_home_names_as_sogo5():
    """The default address book is "personal", the other ones their key, a shared one prefixed with its owner."""
    books = _interface().get_all_addressbooks()
    assert list(books) == ["personal", "ab-w", "bob_A_example_D_org_personal", "public"]
    assert books["ab-w"].values[DISPLAYNAME] == DavText(value="Work")


def test_alias_lists_its_address_book_alone():
    assert list(_interface(alias="ab-w").get_all_addressbooks()) == ["ab-w"]


def test_address_book_by_key_and_shared_not_subscribed():
    interface = _interface()
    assert interface.get_addressbook("ab-p").values[DISPLAYNAME] == DavText(value="Personal")
    assert interface.get_addressbook("carol_A_example_D_org_ab-c").values[DISPLAYNAME] == DavText(value="Carol")


@pytest.mark.parametrize("name", ["unknown", "ab-b", "Personal"])
def test_unknown_address_book(name):
    """A shared address book is not named by its key alone, and the names are case-sensitive."""
    with pytest.raises(RequestException) as exc_info:
        _interface().get_addressbook(name)
    assert exc_info.value.error == err.ERROR_DAV_RESOURCE_NOT_FOUND


def test_domain_without_carddav():
    assert (_interface().serves(), _interface(enabled=False).serves()) == (True, False)


@pytest.mark.parametrize("alias", [None, "ab-w", "bob_A_example_D_org_personal"])
def test_home_has_the_privileges_of_the_address_book_of_the_account(alias):
    """Contacts of macOS reads them on the home when the account is added: it creates contacts in the account only
    when they allow it. An address book shared read only gives a home read only."""
    interface = _interface(alias=alias)
    home = interface.get_addressbook_home().values[DAV_CURRENT_USER_PRIVILEGE_SET]
    assert home == interface.get_addressbook(alias or "personal").values[DAV_CURRENT_USER_PRIVILEGE_SET]
    assert (len(home.privileges) == 1) == (alias == "bob_A_example_D_org_personal")


def test_home_without_the_address_book_of_its_alias():
    assert _interface(alias="unknown").get_addressbook_home().values == {}


def test_home_lets_another_error_through():
    interface = _interface()
    interface.module.get_all_addressbooks = lambda user: (_ for _ in ()).throw(RequestException(error=err.ERROR_UNKOWN))
    with pytest.raises(RequestException):
        interface.get_addressbook_home()


# ========== Tests for the contacts ==========


def test_contacts_and_lists_by_name():
    interface = _interface()
    assert set(interface.get_all_contacts("personal")) == {"u1.vcf", "card-2.vcf", "l1.vcf"}
    assert interface.get_contact("personal", "unknown.vcf") is None
    assert interface.module.reads[-1] == ("ab-p", ["unknown.vcf"])


@pytest.mark.parametrize("version", ["3.0", "4.0"])
def test_vcard_of_a_contact_in_the_version_asked(version):
    interface = _interface()
    interface.get_contact("personal", "u1.vcf")
    vcard = interface.get_contact_vcard("personal", "u1.vcf", version)
    assert f"VERSION:{version}" in vcard and "FN:John" in vcard


def test_vcard_of_a_list_as_a_group_of_its_members():
    interface = _interface()
    interface.get_contact("personal", "l1.vcf")
    vcard = interface.get_contact_vcard("personal", "l1.vcf", "3.0")
    assert "X-ADDRESSBOOKSERVER-KIND:group" in vcard and "X-ADDRESSBOOKSERVER-MEMBER:urn:uuid:u1" in vcard


def test_members_of_the_lists_read_once_per_request():
    interface = _interface()
    interface.get_contact("personal", "l1.vcf")
    for version in ("3.0", "4.0", "3.0"):
        interface.get_contact_vcard("personal", "l1.vcf", version)
    assert (interface.module.reads, interface.module.exports) == ([("ab-p", ["l1.vcf"]), ("ab-p", None)], 0)
    listed = _interface()
    listed.get_all_contacts("personal")
    listed.get_contact_vcard("personal", "l1.vcf", "3.0")
    assert listed.module.reads == [("ab-p", None)]


def test_listing_reads_the_references_of_the_photos_only():
    """A listing loads no photo: the entity tag follows the reference of a photo in the store, which changes with it."""
    first, second = _interface(), _interface()
    first.module.contacts[0].photos = ["sogo:file:photo-1"]
    second.module.contacts[0].photos = ["sogo:file:photo-2"]
    etags = [interface.get_all_contacts("personal")["u1.vcf"].values[DAV_GETETAG] for interface in (first, second)]
    assert etags[0] != etags[1]
    assert first.module.photo_reads == [(None, False, True)]


def test_photos_read_for_the_vcards_served_only():
    interface = _interface()
    interface.module.contacts[0].photos = ["sogo:file:photo-1"]
    interface.get_all_contacts("personal", object_names=["u1.vcf", "card-2.vcf"])
    assert "PHOTO" not in interface.get_contact_vcard("personal", "card-2.vcf", "4.0")
    for version in ("3.0", "4.0"):
        vcard = interface.get_contact_vcard("personal", "u1.vcf", version)
    assert "PHOTO:data:image/png;base64,iVBORw0KGgo=" in vcard
    assert interface.module.photo_reads == [(["card-2.vcf", "u1.vcf"], False, True), (["u1.vcf"], True, False)]


# ========== Tests for the writes ==========

APPLE = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:New\r\nitem1.EMAIL:n@example.org\r\nitem1.X-ABLabel:Home\r\n"
    "UID:u9\r\nEND:VCARD\r\n"
)
GROUP = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Group\r\nX-ADDRESSBOOKSERVER-KIND:group\r\n"
    "X-ADDRESSBOOKSERVER-MEMBER:urn:uuid:u2\r\nX-ADDRESSBOOKSERVER-MEMBER:mailto:x@example.org\r\n"
    "UID:g1\r\nEND:VCARD\r\n"
)


def test_create_a_contact_under_its_name():
    interface = _interface()
    interface.create_contact("personal", "new.vcf", APPLE)
    action, book_key, contact = interface.module.written
    assert (action, book_key, contact.object_name, contact.uid, contact.emails[0].group) == (
        "create_contact",
        "ab-p",
        "new.vcf",
        "u9",
        "item1",
    )


def test_create_a_group_with_the_members_of_its_address_book():
    """A member out of the address book, as a mailto: address, cannot be kept."""
    interface = _interface()
    interface.create_contact("personal", "g1.vcf", GROUP)
    action, _, card_list = interface.module.written
    assert (action, card_list.object_name, card_list.uid, card_list.members) == (
        "create_list",
        "g1.vcf",
        "g1",
        ["ct-2"],
    )


@pytest.mark.parametrize("body", ["", "not a vcard", APPLE + APPLE])
def test_create_refuses_a_body_that_is_not_one_vcard(body):
    with pytest.raises(RequestException) as exc_info:
        _interface().create_contact("personal", "new.vcf", body)
    assert exc_info.value.error == err.ERROR_DAV_ADDRESS_DATA_INVALID


def test_update_and_delete_a_contact_and_a_list():
    interface = _interface()
    interface.get_all_contacts("personal")
    interface.update_contact("personal", "u1.vcf", APPLE.replace("UID:u9", "UID:u1"))
    assert interface.module.written[:2] == ("update_contact", "ct-1")
    interface.update_contact("personal", "l1.vcf", GROUP.replace("UID:g1", "UID:l1"))
    assert interface.module.written[:2] == ("update_list", "lst-1")
    interface.delete_contact("personal", "l1.vcf")
    assert interface.module.written == ("delete_list", "lst-1")
    interface.delete_contact("personal", "u1.vcf")
    assert interface.module.written == ("delete_contact", "ct-1")


@pytest.mark.parametrize("object_name, body", [("u1.vcf", GROUP), ("l1.vcf", APPLE)])
def test_update_refuses_to_turn_a_contact_into_a_list_or_back(object_name, body):
    interface = _interface()
    interface.get_all_contacts("personal")
    with pytest.raises(RequestException) as exc_info:
        interface.update_contact("personal", object_name, body)
    assert exc_info.value.error == err.ERROR_DAV_ADDRESS_DATA_INVALID


@pytest.mark.parametrize(
    "object_name, body, error",
    [("u1.vcf", APPLE, err.ERROR_CONTACT_DUPLICATE), ("l1.vcf", GROUP, err.ERROR_CONTACT_LIST_DUPLICATE)],
)
def test_update_refuses_another_uid(object_name, body, error):
    interface = _interface()
    interface.get_all_contacts("personal")
    with pytest.raises(RequestException) as exc_info:
        interface.update_contact("personal", object_name, body)
    assert exc_info.value.error == error
    interface.update_contact("personal", "u1.vcf", APPLE.replace("UID:u9\r\n", ""))
    assert interface.module.written[:2] == ("update_contact", "ct-1")


def test_photo_too_large_refused_as_an_address_object_too_large():
    interface = _interface()
    interface.module.failure = err.ERROR_FILE_TOO_LARGE
    with pytest.raises(RequestException) as exc_info:
        interface.create_contact("personal", "new.vcf", APPLE)
    assert exc_info.value.error == err.ERROR_DAV_ADDRESS_OBJECT_TOO_LARGE


# ========== Tests for the properties of the address books ==========

DESCRIPTION = DavName(namespace="urn:ietf:params:xml:ns:carddav", name="addressbook-description")


def test_owner_writes_the_name_and_the_description():
    interface = _interface()
    interface.update_addressbook(
        "ab-w", DavProps(values={DISPLAYNAME: DavText(value=" Job "), DESCRIPTION: DavText(value="Colleagues")})
    )
    assert interface.module.written == ("update_addressbook", "ab-w", {"name": "Job", "description": "Colleagues"})


def test_subscriber_names_the_address_book_for_itself_only():
    interface = _interface()
    interface.update_addressbook("bob_A_example_D_org_personal", DavProps(values={DISPLAYNAME: DavText(value="Bob")}))
    assert interface._user_module.renamed == [(ALICE, "ADDRESSBOOKS", "ab-b", "Bob", "SUBS")]
    with pytest.raises(DavPropertyException) as exc_info:
        interface.update_addressbook(
            "bob_A_example_D_org_personal",
            DavProps(values={DISPLAYNAME: DavText(value="Bob"), DESCRIPTION: DavText(value="x")}),
        )
    assert exc_info.value.refused == {DESCRIPTION: err.ERROR_DAV_PROPERTY_NOT_WRITABLE}


@pytest.mark.parametrize(
    "props, refused",
    [
        (DavProps(values={DISPLAYNAME: DavText(value=" ")}), {DISPLAYNAME: err.ERROR_DAV_PROPERTY_VALUE_INVALID}),
        (DavProps(values={DISPLAYNAME: DavText(value="x" * 256)}), {DISPLAYNAME: err.ERROR_DAV_PROPERTY_VALUE_INVALID}),
        (DavProps(removed=frozenset({DISPLAYNAME})), {DISPLAYNAME: err.ERROR_DAV_PROPERTY_NOT_WRITABLE}),
    ],
)
def test_properties_refused(props, refused):
    with pytest.raises(DavPropertyException) as exc_info:
        _interface().update_addressbook("ab-w", props)
    assert exc_info.value.refused == refused


# ========== Tests for the creation and the deletion of the address books ==========


def test_create_addressbook():
    interface = _interface()
    interface.create_addressbook(name="A1-B2", props=DavProps(values={DISPLAYNAME: DavText(value="Friends")}))
    assert interface.module.written == (
        "create_addressbook",
        ALICE,
        CardAddressBook(user_uid=ALICE, name="Friends", key="A1-B2", source_type=CardSourceType.LOCAL),
    )
    assert interface._user_module.folders_added == (ALICE, "ADDRESSBOOKS", "A1-B2")


def test_create_addressbook_refused():
    interface = _interface()
    with pytest.raises(DavPropertyException):
        interface.create_addressbook(name="A1-B2", props=DavProps(values={DISPLAYNAME: DavText(value=" ")}))
    assert getattr(interface.module, "written", None) is None


def test_create_addressbook_with_an_alias_refused():
    """An account signed in with an alias stands for one address book: another one is not created through it."""
    interface = _interface(alias="ab-w")
    with pytest.raises(RequestException) as ex:
        interface.create_addressbook(name="A1-B2", props=DavProps(values={}))
    assert ex.value.error is err.ERROR_CONTACT_ACCESS_DENIED
    assert getattr(interface.module, "written", None) is None


def test_delete_addressbook():
    interface = _interface()
    interface.delete_addressbook(addressbook_name="ab-w")
    assert interface.module.written == ("delete_addressbook", "ab-w")
    assert interface._user_module.folders_removed == ("bob@example.org", "ADDRESSBOOKS", "ab-w", "SUBS")


def test_delete_addressbook_shared_with_anyone_or_unknown_profile():
    """The "anyone" pseudo-user has no folders, a user who never logged in no profile: the others still leave it."""
    interface = _interface()
    asked = []

    def remove_folder_key(uid, folder_type, key, owner_key="OWNER"):
        asked.append(uid)
        if uid != "bob@example.org":
            raise RequestException(error=err.ERROR_USER_PROFILE_NOT_FOUND)

    shared_uids = [cs.ANYONE_TO_USER, "never-logged@example.org", "bob@example.org"]
    interface.module.delete_addressbook = lambda user, key: shared_uids
    interface._user_module.remove_folder_key = remove_folder_key
    interface.delete_addressbook(addressbook_name="ab-w")
    assert asked == ["never-logged@example.org", "bob@example.org"]


def test_delete_directory_refused():
    interface = _interface()
    with pytest.raises(RequestException) as ex:
        interface.delete_addressbook(addressbook_name="public")
    assert ex.value.error is err.ERROR_CONTACT_ACCESS_DENIED
    assert getattr(interface.module, "written", None) is None


# ========== Tests for the directories ==========


def test_directory_read_only_named_by_its_source():
    interface = _interface()
    assert interface.get_addressbook("public").values[DISPLAYNAME] == DavText(value="Directory")
    for write in (
        lambda: interface.create_contact("public", "x.vcf", APPLE),
        lambda: interface.update_addressbook("public", DavProps(values={DISPLAYNAME: DavText(value="x")})),
    ):
        with pytest.raises(RequestException) as exc_info:
            write()
        assert exc_info.value.error == err.ERROR_CONTACT_ACCESS_DENIED


@pytest.mark.parametrize("auto_search, listed", [(False, set()), (True, {"jdoe.vcf"})])
def test_directory_listed_whole_only_when_its_source_allows_it(auto_search, listed):
    FakeUserSources.auto_search = auto_search
    assert set(_interface().get_all_contacts("public")) == listed


def test_directory_searched_and_read_by_name():
    interface = _interface()
    assert set(interface.get_all_contacts("public", search="john")) == {"jdoe.vcf"}
    assert interface._user_sources.searches == [("public", "john", 1000)]
    assert set(interface.get_all_contacts("public", object_names=["jdoe.vcf", "nobody.vcf"])) == {"jdoe.vcf"}
    vcard = interface.get_contact_vcard("public", "jdoe.vcf", "3.0")
    assert "FN:John Doe" in vcard and ":jdoe@example.org" in vcard


def test_directory_listed_read_in_one_search_by_name():
    """The entries of a directory listed whole are read by one search, the ones it does not hold one by one."""
    FakeUserSources.auto_search = True
    interface = _interface()
    assert set(interface.get_all_contacts("public", object_names=["jdoe.vcf", "nobody.vcf"])) == {"jdoe.vcf"}
    assert interface._user_sources.searches == [("public", "", 1000)]
    assert interface._user_sources.read_by_uid == ["nobody"]


# ========== Tests for the clients of Apple ==========


def _apple_interface(interface_class, alias=None):
    return interface_class(
        process_setting=None,
        user=User(ALICE, "secret"),
        user_domain_settings={CalendarContactSettings.subparent: {"SOGO_D_CARDAV_ENABLED": True}},
        cache=None,
        addressbook_serializer=CardAddressBookSerializerDavProps(),
        addressbook_deserializer=CardAddressBookDeserializerDavProps(),
        contact_serializer=CardContactSerializerDavProps(),
        list_serializer=CardListSerializerDavProps(),
        default_addressbook_name="personal",
        addressbook_alias=alias,
    )


def test_ios_leaves_the_directories_out_of_its_home():
    interface = _apple_interface(InterfaceDavContactApple)
    assert list(interface.get_all_addressbooks()) == ["personal", "ab-w", "bob_A_example_D_org_personal"]
    assert interface.get_all_directories() == ["public"]
    assert interface.get_addressbook("public").values[DISPLAYNAME] == DavText(value="Directory")


@pytest.mark.parametrize("alias, listed", [(None, ["personal"]), ("ab-w", ["ab-w"])])
def test_macos_lists_a_single_address_book(alias, listed):
    assert list(_apple_interface(InterfaceDavContactMacos, alias=alias).get_all_addressbooks()) == listed


@pytest.mark.parametrize("interface_class", [InterfaceDavContactApple, InterfaceDavContactMacos])
def test_apple_lists_the_directory_of_its_alias(interface_class):
    """An account per address book: the alias of a directory gives it to Apple Contacts, which syncs its listing."""
    assert list(_apple_interface(interface_class, alias="public").get_all_addressbooks()) == ["public"]


APPLE_BIRTHDAY = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:New\r\nBDAY;X-APPLE-OMIT-YEAR=1604:1604-03-15\r\n"
    "item1.IMPP;X-SERVICE-TYPE=Skype:skype:new\r\nitem1.X-ABLabel:_$!<Other>!$_\r\nUID:u9\r\nEND:VCARD\r\n"
)


@pytest.mark.parametrize("interface_class", [InterfaceDavContactApple, InterfaceDavContactMacos])
def test_apple_reads_and_writes_its_birthday_without_year(interface_class):
    """Apple Contacts writes a date without year in 1604, which a client of the RFCs would read as a year."""
    interface = _apple_interface(interface_class)
    interface.create_contact("personal", "new.vcf", APPLE_BIRTHDAY)
    written = interface.module.written[2]
    assert (written.birthday_yearless, written.impp[0].service) == ("--03-15", "Skype")
    interface.module.contacts.append(replace(written, key="ct-9"))
    interface.get_contact("personal", "new.vcf")
    apple_vcard = interface.get_contact_vcard("personal", "new.vcf", "3.0")
    assert "BDAY;X-APPLE-OMIT-YEAR=1604:1604-03-15" in apple_vcard and "X-SERVICE-TYPE=Skype" in apple_vcard
    generic = _interface()
    generic.module.contacts.append(replace(written, key="ct-9"))
    generic.get_contact("personal", "new.vcf")
    assert "BDAY:--03-15" in generic.get_contact_vcard("personal", "new.vcf", "3.0")


# ========== Tests for the lock of an object ==========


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


@pytest.mark.parametrize("object_name, key", [("card-2.vcf", "ct-2"), ("l1.vcf", "lst-1")])
def test_lock_of_a_contact_or_a_list_by_its_key(object_name, key):
    """A contact or a list is locked by its key, the one the REST API writes it by, whatever its name in the path."""
    interface = _interface()
    interface._cache = _FakeCache()
    interface.get_contact("personal", object_name)
    with interface.lock_contact(addressbook_name="personal", object_name=object_name):
        assert set(interface._cache.keys) == {"contact_lock:" + key}
    assert not interface._cache.keys

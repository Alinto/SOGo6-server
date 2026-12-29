"""Unit tests for InterfaceApiContactContact - shared address book discovery, subscription and share-time subscribe."""
from unittest.mock import MagicMock, patch

from app.auth.User import User
from app.interface.contact.InterfaceApiContactAddressBook import InterfaceApiContactAddressBook
from app.interface.contact.InterfaceApiContactAutocomplete import InterfaceApiContactAutocomplete
from app.interface.contact.InterfaceApiContactContact import InterfaceApiContactContact
from app.module.contact.ModuleContact import ModuleContact
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.module.contact.model.enums.CardSourceType import CardSourceType
from app.module.contact.serializer.CardAddressBookSerializerDict import CardAddressBookSerializerDict
from app.module.contact.serializer.CardAddressBooksSerializerList import CardAddressBooksSerializerList
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.api.paginate_sort_filter import CollectionPaginateArgs
from app.utils.exceptions import RequestException


class _Interfaces(InterfaceApiContactAddressBook, InterfaceApiContactAutocomplete, InterfaceApiContactContact):
    """The contact interfaces of the REST API these tests exercise, as one."""


_ME = "bob@example.com"
_VIEW_RIGHTS = {"can_view": True, "can_create_objects": False, "can_edit_objects": False, "can_erase_objects": False}
_NO_VIEW_RIGHTS = {"can_view": False, "can_create_objects": True, "can_edit_objects": True, "can_erase_objects": True}


def _build_interface(subs=None):
    inter = object.__new__(_Interfaces)
    inter.user = MagicMock()
    inter.user.uid = _ME
    inter.user.folders = {"ADDRESSBOOKS": {"OWNER": {"mine": True}, "SUBS": dict(subs or {})}}
    inter.module = MagicMock()
    inter.module.get_all_addressbooks.return_value = []
    inter.module.get_addressbook_share.return_value = []
    inter.module.get_addressbook.return_value.addressbook = _book("k")
    inter.module.with_personal_name.side_effect = ModuleContact.with_personal_name
    inter.module.get_contacts.return_value = ([], 0)
    inter.module.search_all_lists.return_value = []
    inter.module.get_rights_on.return_value = dict(_VIEW_RIGHTS)
    inter._addressbook_serializer = CardAddressBookSerializerDict()
    inter._addressbooks_serializer = CardAddressBooksSerializerList()
    inter._contacts_serializer = MagicMock(serialize=MagicMock(return_value=[]))
    inter._autocomplete_serializer = MagicMock(serialize=MagicMock(return_value=[]))
    inter._list_autocomplete_serializer = MagicMock(serialize=MagicMock(return_value=[]))
    inter._gab_autocomplete_serializer = MagicMock(serialize=MagicMock(return_value=[]))
    inter._user_source_module = MagicMock()
    inter._user_source_module.list_user_sources.return_value = []
    inter._user_source_module.get_user_source_by_uid.return_value = {}
    inter._user_module_settings = MagicMock(SOGO_D_AUTOCOMPLETION_MIN_LEN=2, SOGO_D_AUTOCOMPLETION_LIMIT=25)
    inter._user_domain_settings = MagicMock()
    inter._user_module = MagicMock()
    inter._share_targets = {}
    # Every uid resolves to itself, "anyone" to the pseudo-user.
    inter._resolve_to_user = lambda entry: cs.ANYONE_TO_USER if entry.get("user_class") == cs.USER_CLASS_ANY else entry["uid"]
    inter._serialize_share_entries = MagicMock(return_value=[])
    return inter


def _book(key, owner="alice@example.com"):
    return CardAddressBook(user_uid=owner, name=key, key=key, source_type=CardSourceType.LOCAL)


def _subs_added(inter):
    return [c.args for c in inter._user_module.add_folder_key.call_args_list]


def _subs_values(inter):
    return [c.kwargs["value"] for c in inter._user_module.add_folder_key.call_args_list]


# ========== listings: passthrough, the module resolves subscriptions ==========

def test_get_all_addressbooks_only_passes_the_user():
    inter = _build_interface(subs={"a": True})
    inter.get_all_addressbooks()
    inter.module.get_all_addressbooks.assert_called_once_with(inter.user)


def test_get_contacts_does_not_pass_subscriptions():
    inter = _build_interface(subs={"a": True})
    inter.get_contacts(None, CollectionPaginateArgs(page=1, page_size=20))
    assert "listed_shared_keys" not in inter.module.get_contacts.call_args.kwargs


def test_autocomplete_does_not_pass_subscriptions():
    inter = _build_interface(subs={"a": True})
    with patch("app.interface.contact.InterfaceApiContactAutocomplete.ModuleUserSource") as module_us:
        module_us.init_from_domain_settings.return_value.search_for_all_us.return_value = []
        inter.autocomplete("ali")
    assert "listed_shared_keys" not in inter.module.get_contacts.call_args.kwargs
    assert "listed_shared_keys" not in inter.module.search_all_lists.call_args.kwargs


# ========== discovery ==========

def _with_owner_names(inter, names):
    """Make the user source resolve each owner uid in names to that cn; any other uid is unknown (ANON)."""
    def resolve(uid):
        target = User(uid=uid, cn=names.get(uid, ""))
        target.user_class = cs.USER_CLASS_USER if uid in names else cs.USER_CLASS_ANON
        return target
    inter._resolve_share_target = resolve


def _shared_users(inter, search=None, page=1, page_size=20):
    total, response, _ = inter.get_shared_addressbook_users(CollectionPaginateArgs(page=page, page_size=page_size), search=search)
    return total, response["data"]["users"]


def _shared_of(inter, account_id):
    response, _ = inter.get_shared_addressbooks_of(account_id)
    return response["data"]["addressbooks"]


def test_get_shared_addressbook_users_lists_each_owner_once():
    inter = _build_interface()
    _with_owner_names(inter, {"alice@example.com": "Alice Liddell"})
    inter.module.get_shared_addressbooks.return_value = [_book("a"), _book("b"), _book("c", owner="ghost@example.com")]
    total, users = _shared_users(inter)
    assert total == 2
    assert users == [{"mail": "ghost@example.com", "username": ""}, {"mail": "alice@example.com", "username": "Alice Liddell"}]


def test_get_shared_addressbook_users_search_matches_mail_or_username_case_insensitive():
    inter = _build_interface()
    _with_owner_names(inter, {"alice@example.com": "Alice", "u42@example.com": "Sogo Admin", "carol@example.com": "Carol"})
    inter.module.get_shared_addressbooks.return_value = [
        _book("by-owner", owner="sogo-tests1@example.com"),
        _book("by-username", owner="u42@example.com"),
        _book("no-match", owner="carol@example.com"),
    ]
    total, users = _shared_users(inter, search=" SOG ")
    assert total == 2
    assert sorted(u["mail"] for u in users) == ["sogo-tests1@example.com", "u42@example.com"]


def test_get_shared_addressbook_users_paginates_sorted_by_username():
    inter = _build_interface()
    _with_owner_names(inter, {f"u{i}@example.com": f"User {i}" for i in range(5)})
    inter.module.get_shared_addressbooks.return_value = [_book(f"k{i}", owner=f"u{i}@example.com") for i in (3, 0, 4, 1, 2)]
    total, users = _shared_users(inter, page=2, page_size=2)
    assert total == 5
    assert [u["mail"] for u in users] == ["u2@example.com", "u3@example.com"]


def test_get_shared_addressbooks_of_asks_the_books_of_the_owner():
    inter = _build_interface()
    _with_owner_names(inter, {"alice@example.com": "Alice Liddell"})
    subscribed, offered = _book("b"), _book("a")
    subscribed.rights, subscribed.subscribed = dict(_VIEW_RIGHTS), True
    offered.rights, offered.subscribed = dict(_VIEW_RIGHTS), False
    inter.module.get_shared_addressbooks.return_value = [subscribed, offered]
    books = _shared_of(inter, "Alice@Example.com")
    inter.module.get_shared_addressbooks.assert_called_once_with(inter.user, "Alice@Example.com")
    assert [(b["key"], b["subscribed"], b["username"]) for b in books] == [
        ("a", False, "Alice Liddell"), ("b", True, "Alice Liddell"),
    ]
    assert books[0]["rights"] == _VIEW_RIGHTS


def test_get_shared_addressbooks_of_unknown_owner_is_empty():
    inter = _build_interface()
    _with_owner_names(inter, {})
    inter.module.get_shared_addressbooks.return_value = []
    assert _shared_of(inter, "nobody@example.com") == []


# ========== subscribe / unsubscribe ==========

def test_subscribe_writes_subs_without_overwriting_and_returns_module_book():
    inter = _build_interface()
    book = _book("a")
    book.rights, book.subscribed = dict(_VIEW_RIGHTS), True
    inter.module.require_subscribable.return_value = book
    response, _ = inter.set_addressbook_subscription("a", {"subscribe": True})
    assert response["error_code"] == "S000000"
    assert response["data"]["subscribed"] is True
    assert response["data"]["rights"] == _VIEW_RIGHTS
    inter._user_module.add_folder_key.assert_called_once_with(_ME, "ADDRESSBOOKS", "a", owner_key="SUBS", keep_existing=True,
                                                              value={"display": True, "name": "a"})


def test_resubscribe_returns_personal_name():
    inter = _build_interface(subs={"a": {"display": False, "name": "Mine"}})
    inter.module.require_subscribable.return_value = _book("a")
    response, _ = inter.set_addressbook_subscription("a", {"subscribe": True})
    assert response["data"]["name"] == "Mine"


def test_subscribe_refused_writes_nothing():
    inter = _build_interface()
    inter.module.require_subscribable.side_effect = RequestException(error=err.ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND)
    response, _ = inter.set_addressbook_subscription("a", {"subscribe": True})
    assert response["error_code"] == err.ERROR_CONTACT_ADDRESSBOOK_NOT_FOUND.c
    inter._user_module.add_folder_key.assert_not_called()


def test_unsubscribe_removes_key_without_access_check():
    inter = _build_interface(subs={"a": True})
    response, _ = inter.set_addressbook_subscription("a", {"subscribe": False})
    assert response["error_code"] == "S000000"
    assert response["data"] == {"key": "a", "subscribed": False}
    inter._user_module.remove_folder_key.assert_called_once_with(_ME, "ADDRESSBOOKS", "a", owner_key="SUBS")
    inter.module.get_addressbook.assert_not_called()
    inter.module.require_subscribable.assert_not_called()


# ========== share-time subscription ==========

def test_patch_share_does_not_subscribe_by_default():
    inter = _build_interface()
    inter.patch_addressbook_share("k", [{"uid": "carol@example.com", "user_class": "user", "rights": _VIEW_RIGHTS}])
    inter._user_module.add_folder_key.assert_not_called()


def test_patch_share_subscribes_when_asked():
    inter = _build_interface()
    inter.patch_addressbook_share("k", [{"uid": "carol@example.com", "user_class": "user",
                                         "rights": _VIEW_RIGHTS, "subscribe": True}])
    assert _subs_added(inter) == [("carol@example.com", "ADDRESSBOOKS", "k")]
    assert _subs_values(inter) == [{"display": True, "name": "k"}]
    assert inter._user_module.add_folder_key.call_args.kwargs["keep_existing"] is True


def test_patch_share_never_subscribes_anyone():
    inter = _build_interface()
    inter.patch_addressbook_share("k", [{"user_class": cs.USER_CLASS_ANY, "rights": _VIEW_RIGHTS, "subscribe": True}])
    inter._user_module.add_folder_key.assert_not_called()


def test_patch_share_does_not_subscribe_without_can_view():
    inter = _build_interface()
    inter.patch_addressbook_share("k", [{"uid": "carol@example.com", "user_class": "user",
                                         "rights": _NO_VIEW_RIGHTS, "subscribe": True}])
    inter._user_module.add_folder_key.assert_not_called()


def test_put_share_subscribes_only_flagged_users():
    inter = _build_interface()
    inter.put_addressbook_share("k", [
        {"uid": "carol@example.com", "user_class": "user", "rights": _VIEW_RIGHTS, "subscribe": True},
        {"uid": "dave@example.com", "user_class": "user", "rights": _VIEW_RIGHTS},
    ])
    assert _subs_added(inter) == [("carol@example.com", "ADDRESSBOOKS", "k")]


def test_post_share_grants_full_rights_and_honours_subscribe():
    inter = _build_interface()
    inter.post_addressbook_share("k", [{"uid": "carol@example.com", "user_class": "user",
                                        "rights": _NO_VIEW_RIGHTS, "subscribe": True}])
    inter.module.grant_addressbook_share.assert_called_once_with(inter.user, "k", ["carol@example.com"])
    assert _subs_added(inter) == [("carol@example.com", "ADDRESSBOOKS", "k")]


# ========== losing a share unsubscribes, best-effort ==========

def _interface_with_profiles(*uids):
    """Interface where only the given users have a profile, as remove_folder_key requires one."""
    inter = object.__new__(_Interfaces)
    inter.user = MagicMock(uid="owner@example.com")
    inter.module = MagicMock()
    inter._user_module = MagicMock()
    removed = []

    def _remove(uid, *_args, **_kwargs):
        if uid not in uids:
            raise RequestException(error=err.ERROR_USER_PROFILE_NOT_FOUND)
        removed.append(uid)

    inter._user_module.remove_folder_key.side_effect = _remove
    return inter, removed


def test_delete_addressbook_shared_with_anyone_or_unknown_profile_succeeds():
    inter, removed = _interface_with_profiles("bob@example.com")
    inter.module.delete_addressbook.return_value = ["<default>", "never-logged@example.com", "bob@example.com"]
    _, status = inter.delete_addressbook("key")
    assert status == 200
    assert removed == ["bob@example.com"]
    assert "<default>" not in [call.args[0] for call in inter._user_module.remove_folder_key.call_args_list]


def test_put_addressbook_share_revoking_unknown_profile_succeeds():
    inter, removed = _interface_with_profiles("bob@example.com")
    inter.module.get_addressbook_share.return_value = [MagicMock(to_user="never-logged@example.com"), MagicMock(to_user="bob@example.com")]
    inter.module.put_addressbook_share.return_value = []
    _, status = inter.put_addressbook_share("key", [])
    assert status == 200
    assert removed == ["bob@example.com"]


# ========== recipient of a share ==========

def test_share_to_a_user_no_source_knows_refused():
    """A uid no user source knows is never granted rights: nothing is written (S001101)."""
    inter = _build_interface()
    del inter._resolve_to_user
    response, _ = inter.patch_addressbook_share(
        "k", [{"uid": "ghost@example.com", "user_class": "user", "rights": _VIEW_RIGHTS}]
    )
    assert response["error_code"] == err.ERROR_SHARE_TARGET_USER_NOT_FOUND.c
    inter.module.patch_addressbook_share.assert_not_called()


def _resource(name, email):
    return {"us_uid": "ldap", "uid": email.split("@")[0], "name": name, "email": email, "description": "",
            "kind": "location", "max_bookings": 1}


def test_search_resources_sorted_and_paginated():
    inter = _build_interface()
    inter._user_source_module.search_resources.return_value = [
        _resource("room b", "b@example.com"), _resource("Room A", "a@example.com"), _resource("Room C", "c@example.com")]

    total, response, status = inter.search_resources(CollectionPaginateArgs(page=2, page_size=2), search=" room ")

    assert (total, status) == (3, 200)
    assert [r["name"] for r in response["data"]["resources"]] == ["Room C"]
    assert inter._user_source_module.search_resources.call_args.args[0] == "room"


def test_search_resources_error():
    inter = _build_interface()
    inter._user_source_module.search_resources.side_effect = RequestException(error=err.ERROR_UNKOWN)
    total, response, _ = inter.search_resources(CollectionPaginateArgs(page=1, page_size=20), search="room")
    assert total == 0
    assert response["error_code"] == err.ERROR_UNKOWN.c

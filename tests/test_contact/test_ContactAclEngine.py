"""Unit tests for ContactAclEngine: owner holds every right, a non-owner only the named rights of their share."""
from unittest.mock import MagicMock

import pytest

from app.factory.share.shareContact import (
    FULL_MODIFY_RIGHTS,
    RIGHT_CREATE,
    RIGHT_EDIT,
    RIGHT_ERASE,
    RIGHT_VIEW,
    ShareContact,
)
from app.module.contact.acl.ContactAclEngine import ContactAclEngine
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.utils import errors as err
from app.utils.exceptions import RequestException

_ALL_RIGHTS = (RIGHT_VIEW, RIGHT_CREATE, RIGHT_EDIT, RIGHT_ERASE)


def _user(uid):
    user = MagicMock()
    user.uid = uid
    return user


def _book(user_uid, key="book-1"):
    return CardAddressBook(user_uid=user_uid, name="Personal", key=key)


def _share_with_rights(rights):
    """Share resolver whose lookup returns an ACL entry carrying ``rights`` (None = no entry)."""
    share = ShareContact.__new__(ShareContact)
    entry = None if rights is None else MagicMock(rights=rights)
    share.get_user_or_anyone = MagicMock(return_value=entry)
    return share


def _no_share():
    share = MagicMock()
    share.get_user_or_anyone.return_value = None
    share.has_right.return_value = False
    return share


def _engine_with_rights(rights):
    return ContactAclEngine(share=_share_with_rights(rights))


def test_owner_holds_every_right():
    engine = ContactAclEngine(share=_no_share())
    for right in _ALL_RIGHTS:
        assert engine.has_right(_book("alice"), _user("alice"), right)
    engine.check_permission(_book("alice"), _user("alice"), *_ALL_RIGHTS)


def test_non_owner_without_entry_is_denied():
    engine = _engine_with_rights(None)
    with pytest.raises(RequestException):
        engine.check_permission(_book("alice"), _user("bob"), RIGHT_VIEW)


def test_create_right_does_not_grant_edit_nor_erase():
    engine = _engine_with_rights({RIGHT_VIEW: True, RIGHT_CREATE: True, RIGHT_ERASE: False})
    book, bob = _book("alice"), _user("bob")
    engine.check_permission(book, bob, RIGHT_VIEW)
    engine.check_permission(book, bob, RIGHT_CREATE)
    for right in (RIGHT_EDIT, RIGHT_ERASE):
        with pytest.raises(RequestException) as exc:
            engine.check_permission(book, bob, right)
        assert exc.value.error == err.ERROR_CONTACT_ACCESS_DENIED


def test_check_permission_requires_every_right():
    engine = _engine_with_rights({RIGHT_VIEW: True, RIGHT_CREATE: True})
    with pytest.raises(RequestException):
        engine.check_permission(_book("alice"), _user("bob"), RIGHT_CREATE, RIGHT_EDIT)


def test_erase_right_alone_grants_erase_only():
    engine = _engine_with_rights({RIGHT_ERASE: True})
    engine.check_permission(_book("alice"), _user("bob"), RIGHT_ERASE)
    with pytest.raises(RequestException):
        engine.check_permission(_book("alice"), _user("bob"), RIGHT_VIEW)


def test_share_resolved_through_user_or_anyone():
    share = _share_with_rights({RIGHT_VIEW: True})
    ContactAclEngine(share=share).check_permission(_book("alice@x.org"), _user("bob@x.org"), RIGHT_VIEW)
    share.get_user_or_anyone.assert_called_once_with("bob@x.org", "book-1")


# ========== shares of an address book ==========


def test_check_owner_refuses_another_user():
    with pytest.raises(RequestException) as exc:
        ContactAclEngine(share=_no_share()).check_owner(_user("bob"), _book("alice"))
    assert exc.value.error == err.ERROR_CONTACT_ACCESS_DENIED


def test_check_owner_lets_the_owner():
    ContactAclEngine(share=_no_share()).check_owner(_user("alice"), _book("alice"))


def test_grant_full_shares_gives_every_right():
    share = _no_share()
    ContactAclEngine(share=share).grant_full_shares(_book("alice"), ["bob"])
    share.add_permissions.assert_called_once_with(
        for_user="bob", on_key="book-1", owner="alice", rights=dict(FULL_MODIFY_RIGHTS)
    )


def test_upsert_shares_writes_each_user():
    share = _no_share()
    ContactAclEngine(share=share).upsert_shares(_book("alice"), [{"uid": "bob", "rights": {RIGHT_VIEW: True}}])
    share.add_permissions.assert_called_once_with(
        for_user="bob", on_key="book-1", owner="alice", rights={RIGHT_VIEW: True}
    )
    share.remove_permissions.assert_not_called()


def test_replace_shares_revokes_the_users_left_out():
    share = _no_share()
    share.get_permissions.return_value = [MagicMock(to_user="old"), MagicMock(to_user="bob")]
    ContactAclEngine(share=share).replace_shares(_book("alice"), [{"uid": "bob", "rights": {RIGHT_VIEW: True}}])
    share.remove_permissions.assert_called_once_with("old", "book-1")
    share.add_permissions.assert_called_once_with(
        for_user="bob", on_key="book-1", owner="alice", rights={RIGHT_VIEW: True}
    )


def test_remove_all_shares_returns_the_users_shared_with_not_anyone():
    share = _no_share()
    share.get_permissions.return_value = [MagicMock(to_user="bob"), MagicMock(to_user="<default>")]
    assert ContactAclEngine(share=share).remove_all_shares(_book("alice")) == ["bob"]
    share.remove_all_permissions_for_key.assert_called_once_with("book-1")


def test_discovery_reads_the_share():
    share = _no_share()
    share.get_shared_with.return_value = [MagicMock(key="k1")]
    share.get_shared_by.return_value = [MagicMock(key="k2")]
    engine = ContactAclEngine(share=share)
    assert engine.get_keys_shared_with("bob") == ["k1"]
    assert engine.get_keys_shared_with("bob", owner_uid="alice") == ["k2"]
    share.get_shared_by.assert_called_once_with("alice", "bob")
    assert engine.is_shared_with("bob", "k1") is False


def test_get_rights_owner_has_every_right():
    assert ContactAclEngine(share=_no_share()).get_rights(_user("alice"), _book("alice")) == dict(FULL_MODIFY_RIGHTS)


def test_get_rights_of_a_sharee_defaults_to_false():
    share = _no_share()
    share.get_user_or_anyone.return_value = MagicMock(rights={RIGHT_VIEW: True})
    rights = ContactAclEngine(share=share).get_rights(_user("bob"), _book("alice"))
    assert rights == {name: name == RIGHT_VIEW for name in FULL_MODIFY_RIGHTS}


def test_has_view_right_reads_the_share_of_the_uid():
    share = _no_share()
    share.has_right.return_value = True
    assert ContactAclEngine(share=share).has_view_right(_book("alice"), "bob") is True
    share.has_right.assert_called_once_with("bob", "book-1", RIGHT_VIEW)


def test_has_view_right_of_the_owner():
    assert ContactAclEngine(share=_no_share()).has_view_right(_book("alice"), "alice") is True

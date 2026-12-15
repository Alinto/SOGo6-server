"""Unit tests for DavLayout."""

import pytest

from app.manager.dav.DavLayout import DavLayout


@pytest.mark.parametrize(
    "root, alias, path",
    [
        ("/dav/", None, "/dav/jdoe@example.org/"),
        ("/dav/", "ab-w", "/dav/jdoe@example.org!ab-w/"),
        ("/SOGo/dav/", None, "/SOGo/dav/jdoe@example.org/"),
    ],
)
def test_principal_path(root, alias, path):
    assert DavLayout.principal_path(root=root, login="jdoe@example.org", alias=alias) == path


def test_account_login():
    assert DavLayout.account_login(login="jdoe@example.org", alias=None) == "jdoe@example.org"
    assert DavLayout.account_login(login="jdoe@example.org", alias="ldap_ex") == "jdoe@example.org!ldap_ex"


@pytest.mark.parametrize(
    "key, is_default, owner_uid, is_directory, name",
    [
        ("k1", True, "jdoe@example.org", False, "personal"),
        ("k2", False, "jdoe@example.org", False, "k2"),
        ("k3", True, "bob@example.org", False, "bob_A_example_D_org_personal"),
        ("k4", False, "bob@example.org", False, "bob_A_example_D_org_k4"),
        ("ldap_ex", False, "", True, "ldap_ex"),
    ],
)
def test_addressbook_name(key, is_default, owner_uid, is_directory, name):
    assert (
        DavLayout.addressbook_name(
            key=key, is_default=is_default, owner_uid=owner_uid, user_uid="jdoe@example.org", is_directory=is_directory
        )
        == name
    )

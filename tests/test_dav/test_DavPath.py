"""Unit tests for DavPath - the name of a calendar object in a path."""

import pytest

from app.auth.User import User
from app.dav.DavPath import DavPath
from app.dav.model.DavAccount import DavAccount

ACCOUNT = DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/")
CALENDAR = "/dav/alice@example.org/Calendar/personal/"


# ========== Tests for calendar_object_name ==========


@pytest.mark.parametrize("object_name, name", [("k-1.ics", "k-1.ics"), ("a/b%2Fc@d.ics", "a%2Fb%252Fc@d.ics")])
def test_calendar_object_name(object_name, name):
    path = DavPath.calendar_object(account=ACCOUNT, calendar_name="personal", object_name=object_name)
    assert path == f"{CALENDAR}{name}"
    assert DavPath.calendar_object_name(account=ACCOUNT, calendar_name="personal", path=path) == object_name


@pytest.mark.parametrize(
    "path",
    [
        "/dav/alice@example.org/Calendar/k-work/k-1.ics",
        f"{CALENDAR}k-1",
        f"{CALENDAR}k-1.ics/x",
        f"{CALENDAR}.ics",
        "/SOGo/dav/alice@example.org/Calendar/personal/k-1.ics",
    ],
)
def test_calendar_object_name_of_another_path(path):
    assert DavPath.calendar_object_name(account=ACCOUNT, calendar_name="personal", path=path) is None


@pytest.mark.parametrize("length, kept", [(512, True), (513, False)])
def test_calendar_object_name_too_long(length, kept):
    # The name of an object, its extension included, holds at most 516 characters
    object_name = "a" * length + ".ics"
    path = DavPath.calendar_object(account=ACCOUNT, calendar_name="personal", object_name=object_name)
    found = DavPath.calendar_object_name(account=ACCOUNT, calendar_name="personal", path=path)
    assert found == (object_name if kept else None)


# ========== Tests for the scheduling collections ==========


@pytest.mark.parametrize(
    "account, home",
    [
        (ACCOUNT, "/dav/alice@example.org/Calendar/"),
        (
            DavAccount(user=User("alice@example.org", "secret"), alias="Work", root="/dav/"),
            "/dav/alice@example.org!Work/Calendar/",
        ),
        (
            DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/SOGo/dav/"),
            "/SOGo/dav/alice@example.org/Calendar/",
        ),
    ],
)
def test_schedule_paths(account, home):
    assert DavPath.schedule_outbox(account) == home + "outbox/"
    assert DavPath.schedule_inbox(account) == home + "inbox/"



def test_calendar_file():
    path = DavPath.calendar_file(account=ACCOUNT, calendar_name="personal", object_name="a/b.ics", file_key="k1")
    assert path == "/dav/alice@example.org/Calendar/personal/a%2Fb.ics/k1"


def test_url_percent_encoded():
    account = DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/", origin="https://h")
    assert DavPath.url(account=account, path="/dav/alice@example.org/Calendar/my cal/a%2Fb.ics/k1") == (
        "https://h/dav/alice@example.org/Calendar/my%20cal/a%252Fb.ics/k1"
    )


# ========== Tests for addressbook_object_name ==========

ADDRESSBOOK = "/dav/alice@example.org/Contacts/personal/"


@pytest.mark.parametrize("object_name, name", [("u-1.vcf", "u-1.vcf"), ("a/b%2Fc@d.vcf", "a%2Fb%252Fc@d.vcf")])
def test_addressbook_object_name(object_name, name):
    path = DavPath.addressbook_object(account=ACCOUNT, addressbook_name="personal", object_name=object_name)
    assert path == f"{ADDRESSBOOK}{name}"
    assert DavPath.addressbook_object_name(account=ACCOUNT, addressbook_name="personal", path=path) == object_name


@pytest.mark.parametrize(
    "path",
    [
        "/dav/alice@example.org/Contacts/k-work/u-1.vcf",
        f"{ADDRESSBOOK}u-1",
        f"{ADDRESSBOOK}u-1.ics",
        f"{ADDRESSBOOK}u-1.vcf/x",
        f"{ADDRESSBOOK}.vcf",
        f"{ADDRESSBOOK}{'x' * 513}.vcf",
    ],
)
def test_addressbook_object_name_of_another_path(path):
    assert DavPath.addressbook_object_name(account=ACCOUNT, addressbook_name="personal", path=path) is None

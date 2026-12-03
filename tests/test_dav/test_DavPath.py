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

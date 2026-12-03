"""Unit tests for DavPath - the UID of a calendar object in a path."""

import pytest

from app.auth.User import User
from app.dav.DavPath import DavPath
from app.dav.model.DavAccount import DavAccount

ACCOUNT = DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/")
CALENDAR = "/dav/alice@example.org/Calendar/personal/"


# ========== Tests for calendar_object_uid ==========


@pytest.mark.parametrize("uid, name", [("k-1", "k-1"), ("a/b%2Fc@d", "a%2Fb%252Fc@d")])
def test_calendar_object_uid(uid, name):
    path = DavPath.calendar_object(account=ACCOUNT, calendar_name="personal", event_uid=uid)
    assert path == f"{CALENDAR}{name}.ics"
    assert DavPath.calendar_object_uid(account=ACCOUNT, calendar_name="personal", path=path) == uid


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
def test_calendar_object_uid_of_another_path(path):
    assert DavPath.calendar_object_uid(account=ACCOUNT, calendar_name="personal", path=path) is None

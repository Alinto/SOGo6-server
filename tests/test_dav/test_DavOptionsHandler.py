"""Unit tests for DavOptionsHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import MagicMock, patch

from app.auth.User import User
from app.dav.handler.DavOptionsHandler import DavOptionsHandler
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavRequest import DavRequest
from app.dav.resource.DavCalendarFileResource import DavCalendarFileResource
from app.dav.resource.DavCalendarHomeResource import DavCalendarHomeResource
from app.dav.resource.DavFreeBusyResource import DavFreeBusyResource
from app.dav.resource.DavPrincipalResource import DavPrincipalResource


class FakeResource:
    def methods(self):
        return frozenset({"PROPFIND", "OPTIONS"})

    def schedules(self):
        return False


def test_options_headers():
    with patch("app.dav.handler.DavOptionsHandler.DavResourceResolver.resolve", return_value=FakeResource()) as resolve:
        response = DavOptionsHandler(authenticator=None).process(
            DavRequest(method="OPTIONS", path="alice@example.org/"), context=None
        )
    assert response.status == HTTPStatus.OK
    assert response.headers["DAV"] == "1, calendar-access, addressbook"
    assert response.headers["Allow"] == "OPTIONS, PROPFIND"
    assert response.body == b""
    assert resolve.call_args.kwargs["path"] == "alice@example.org/"


class FakeSchedulingResource(FakeResource):
    def schedules(self):
        return True


def test_options_announce_the_scheduling_of_the_server():
    with patch("app.dav.handler.DavOptionsHandler.DavResourceResolver.resolve", return_value=FakeSchedulingResource()):
        response = DavOptionsHandler(authenticator=None).process(
            DavRequest(method="OPTIONS", path="alice@example.org/Calendar/personal/"), context=None
        )
    assert response.headers["DAV"] == "1, calendar-access, addressbook, calendar-auto-schedule"


def test_options_announce_the_files_on_the_calendar_home():
    interface = MagicMock()
    interface.schedules.return_value = False
    home = DavCalendarHomeResource(
        account=DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/"),
        calendar_interface=interface,
    )
    with patch("app.dav.handler.DavOptionsHandler.DavResourceResolver.resolve", return_value=home):
        response = DavOptionsHandler(authenticator=None).process(
            DavRequest(method="OPTIONS", path="alice@example.org/Calendar/"), context=None
        )
    assert response.headers["DAV"] == (
        "1, calendar-access, addressbook, calendar-managed-attachments, calendar-managed-attachments-no-recurrence"
    )


def test_options_announce_the_files_on_the_principal():
    interface = MagicMock()
    interface.schedules.return_value = False
    principal = DavPrincipalResource(
        account=DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/"),
        calendar_interface=interface,
    )
    with patch("app.dav.handler.DavOptionsHandler.DavResourceResolver.resolve", return_value=principal):
        response = DavOptionsHandler(authenticator=None).process(
            DavRequest(method="OPTIONS", path="alice@example.org/"), context=None
        )
    assert "calendar-managed-attachments" in response.headers["DAV"]


def test_options_of_a_file_without_dav_class():
    calendar_file = DavCalendarFileResource(
        account=DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/"),
        calendar_name="personal",
        object_name="k-event.ics",
        file_key="k1",
        calendar_interface=MagicMock(),
    )
    with patch("app.dav.handler.DavOptionsHandler.DavResourceResolver.resolve", return_value=calendar_file):
        response = DavOptionsHandler(authenticator=None).process(
            DavRequest(method="OPTIONS", path="alice@example.org/Calendar/personal/k-event.ics/k1"), context=None
        )
    assert response.headers == {"Allow": "GET, HEAD, OPTIONS"}



def test_options_of_freebusy_without_dav_class():
    freebusy = DavFreeBusyResource(
        account=DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/"),
        address="bob@example.org",
        calendar_interface=MagicMock(),
    )
    with patch("app.dav.handler.DavOptionsHandler.DavResourceResolver.resolve", return_value=freebusy):
        response = DavOptionsHandler(authenticator=None).process(
            DavRequest(method="OPTIONS", path="bob@example.org/freebusy.ifb"), context=None
        )
    assert response.headers == {"Allow": "GET, HEAD, OPTIONS"}

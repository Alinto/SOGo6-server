"""Unit tests for DavHandler - the authenticator and the cache client are fakes."""

from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.auth.User import User
from app.dav.handler.DavHandler import DavHandler
from app.dav.model.DavAccount import DavAccount
from app.dav.model.DavRequest import DavRequest
from app.dav.model.DavResponse import DavResponse
from app.dav.resource.DavAddressObjectResource import DavAddressObjectResource
from app.dav.resource.DavCalendarObjectResource import DavCalendarObjectResource
from app.dav.resource.DavCalendarResource import DavCalendarResource
from app.manager.dav.protocol.model.DavProps import DavProps
from app.utils import errors as err
from app.utils.exceptions import RequestException


class FakeAuthenticator:
    def __init__(self, error=None):
        self.error = error
        self.caches = []

    def authenticate(self, request, cache):
        self.caches.append(cache)
        if self.error is not None:
            raise RequestException(error=self.error)
        return "alice context"


class FakePropfindHandler(DavHandler):
    def __init__(self, authenticator, error=None):
        super().__init__(method="PROPFIND", authenticator=authenticator)
        self.error = error
        self.calls = []

    def process(self, request, context):
        self.calls.append((request, context))
        if self.error is not None:
            raise RequestException(error=self.error)
        return DavResponse(status=HTTPStatus.MULTI_STATUS)


@pytest.fixture
def cache():
    fake = SimpleNamespace()
    with patch("app.dav.handler.DavHandler.sogo_cache", return_value=fake):
        yield fake


def _request():
    return DavRequest(method="PROPFIND", path="alice@example.org/")


def test_process_with_authenticated_context(cache):
    authenticator = FakeAuthenticator()
    handler = FakePropfindHandler(authenticator)
    request = _request()
    assert handler.handle(request).status == HTTPStatus.MULTI_STATUS
    assert handler.calls == [(request, "alice context")]
    assert authenticator.caches == [cache]


@pytest.mark.usefixtures("cache")
def test_refused_authentication_not_processed():
    handler = FakePropfindHandler(FakeAuthenticator(error=err.ERROR_LOGIN_FAILED))
    with pytest.raises(RequestException) as ex:
        handler.handle(_request())
    assert ex.value.error is err.ERROR_LOGIN_FAILED
    assert not handler.calls


# ========== Tests for the conditions of a write ==========


@pytest.mark.parametrize(
    "headers, etag, met",
    [
        ({}, None, True),
        ({"if-match": '"v1"'}, '"v1"', True),
        ({"if-match": '"v0", "v1"'}, '"v1"', True),
        ({"if-match": '"v0"'}, '"v1"', False),
        ({"if-match": "*"}, '"v1"', True),
        ({"if-match": "*"}, None, False),
        # A weak tag never matches If-Match, which compares strongly
        ({"if-match": 'W/"v1"'}, '"v1"', False),
        ({"if-none-match": "*"}, None, True),
        ({"if-none-match": "*"}, '"v1"', False),
        ({"if-none-match": 'W/"v1"'}, '"v1"', False),
        ({"if-none-match": '"v0"'}, '"v1"', True),
    ],
)
def test_check_conditions(headers, etag, met):
    request = DavRequest(method="DELETE", path="alice@example.org/Calendar/personal/e.ics", headers=headers)
    if met:
        DavHandler._check_conditions(request=request, etag=etag)
        return
    with pytest.raises(RequestException) as ex:
        DavHandler._check_conditions(request=request, etag=etag)
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED


# ========== Tests for the lock of a write ==========


def test_write_lock():
    """A calendar object is written under the lock of its event, whose copies the answers of its attendees write too,
    an address object under the lock of its contact or list; another resource under none."""
    account = DavAccount(user=User("alice@example.org", "secret"), alias=None, root="/dav/")
    interface = SimpleNamespace(lock_event=lambda calendar_name, object_name: ("lock", calendar_name, object_name))
    calendar_object = DavCalendarObjectResource(
        account=account,
        calendar_name="personal",
        object_name="e.ics",
        properties=DavProps(values={}),
        calendar_interface=interface,
    )
    calendar = DavCalendarResource(
        account=account, name="personal", properties=DavProps(values={}), calendar_interface=interface
    )
    assert DavHandler._write_lock(calendar_object) == ("lock", "personal", "e.ics")
    contacts = SimpleNamespace(
        lock_contact=lambda addressbook_name, object_name: ("lock", addressbook_name, object_name)
    )
    address_object = DavAddressObjectResource(
        account=account,
        addressbook_name="personal",
        object_name="u1.vcf",
        properties=DavProps(values={}),
        contact_interface=contacts,
    )
    assert DavHandler._write_lock(address_object) == ("lock", "personal", "u1.vcf")
    assert DavHandler._write_lock(calendar) is None

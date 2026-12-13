"""Unit tests for DavPublicHandler - the authenticator and the GET handler are fakes."""

from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.dav.handler.DavPublicHandler import DavPublicHandler
from app.dav.model.DavRequest import DavRequest
from app.dav.model.DavResponse import DavResponse
from app.utils import errors as err
from app.utils.exceptions import RequestException

CACHE = SimpleNamespace()
CONTEXT = SimpleNamespace()


class FakeAuthenticator:
    def __init__(self, error=None):
        self.error = error
        self.asked = []

    def public_context(self, request, address, cache):
        self.asked.append((address, cache))
        if self.error is not None:
            raise RequestException(error=self.error)
        return CONTEXT


class FakeGetHandler:
    def __init__(self, error=None):
        self.error = error
        self.processed = []

    def process(self, request, context):
        self.processed.append((request.method, request.path, context))
        if self.error is not None:
            raise RequestException(error=self.error)
        return DavResponse(status=HTTPStatus.OK, body=b"BEGIN:VCALENDAR")


def _handle(request, authenticator=None, get_handler=None):
    with patch("app.dav.handler.DavPublicHandler.sogo_cache", return_value=CACHE):
        return DavPublicHandler(
            authenticator=authenticator or FakeAuthenticator(), get_handler=get_handler or FakeGetHandler()
        ).handle(request)


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_public_freebusy(method):
    """The busy time of the address, as the GET of <address>/freebusy.ifb in the public context of its domain."""
    authenticator, get_handler = FakeAuthenticator(), FakeGetHandler()
    request = DavRequest(method=method, path="public/bob@example.org/freebusy.ifb")
    response = _handle(request, authenticator, get_handler)
    assert (response.status, response.body) == (HTTPStatus.OK, b"BEGIN:VCALENDAR")
    assert authenticator.asked == [("bob@example.org", CACHE)]
    assert get_handler.processed == [(method, "bob@example.org/freebusy.ifb", CONTEXT)]


@pytest.mark.parametrize("method", ["PUT", "DELETE", "POST", "PROPFIND", "PROPPATCH", "OPTIONS", "REPORT"])
def test_public_other_methods_not_allowed(method):
    authenticator, get_handler = FakeAuthenticator(), FakeGetHandler()
    request = DavRequest(method=method, path="public/bob@example.org/freebusy.ifb")
    response = _handle(request, authenticator, get_handler)
    assert (response.status, response.headers) == (HTTPStatus.METHOD_NOT_ALLOWED, {"Allow": "GET, HEAD"})
    assert not authenticator.asked and not get_handler.processed


@pytest.mark.parametrize(
    "path",
    [
        "public",
        "public/bob@example.org/",
        "public/bob@example.org/Calendar/",
        "public/bob@example.org/Calendar/personal/freebusy.ifb",
        "public/bob@example.org/freebusy.ics",
    ],
)
def test_public_other_paths_not_found(path):
    """Nothing else of the server is reached without credentials."""
    authenticator, get_handler = FakeAuthenticator(), FakeGetHandler()
    with pytest.raises(RequestException) as ex:
        _handle(DavRequest(method="GET", path=path), authenticator, get_handler)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND
    assert not authenticator.asked and not get_handler.processed


@pytest.mark.parametrize(
    "authenticator, get_handler",
    [
        (FakeAuthenticator(error=err.ERROR_DAV_RESOURCE_NOT_FOUND), FakeGetHandler()),
        (FakeAuthenticator(), FakeGetHandler(error=err.ERROR_LDAP_BIND_WRONG_CRED)),
    ],
)
def test_public_failure_not_found(authenticator, get_handler):
    """Any failure is answered 404, never a 401 whose challenge would have Outlook ask for a password."""
    with pytest.raises(RequestException) as ex:
        _handle(DavRequest(method="GET", path="public/bob@example.org/freebusy.ifb"), authenticator, get_handler)
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND

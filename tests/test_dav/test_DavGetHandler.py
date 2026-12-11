"""Unit tests for DavGetHandler and DavHeadHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

import pytest

from app.dav.handler.DavGetHandler import DavGetHandler
from app.dav.handler.DavHeadHandler import DavHeadHandler
from app.dav.model.DavContent import DavContent
from app.dav.model.DavRequest import DavRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException

CONTENT = DavContent(body=b"BEGIN:VCALENDAR", content_type="text/calendar; charset=utf-8", etag='"v1"')


class FakeResource:
    def __init__(self, content):
        self._content = content

    def content(self):
        return self._content

    def methods(self):
        return frozenset({"OPTIONS", "PROPFIND"})


def _process(handler, resource=None, error=None):
    with patch("app.dav.handler.DavGetHandler.DavResourceResolver.resolve") as resolve:
        resolve.return_value = resource
        resolve.side_effect = error
        response = handler.process(DavRequest(method=handler.method, path="alice@example.org/"), context=None)
    return response, resolve


# ========== Tests for GET ==========


def test_get_content():
    response, resolve = _process(DavGetHandler(authenticator=None), FakeResource(CONTENT))
    assert response.status == HTTPStatus.OK
    assert response.headers == {"Content-Type": "text/calendar; charset=utf-8", "ETag": '"v1"'}
    assert response.body == b"BEGIN:VCALENDAR"
    assert resolve.call_args.kwargs["path"] == "alice@example.org/"


def test_get_collection_not_allowed():
    response, _ = _process(DavGetHandler(authenticator=None), FakeResource(None))
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "OPTIONS, PROPFIND"}


def test_get_unknown_path():
    with pytest.raises(RequestException) as ex:
        _process(DavGetHandler(authenticator=None), error=RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND))
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


# ========== Tests for HEAD ==========


def test_head_answered_as_get():
    handler = DavHeadHandler(authenticator=None)
    response, _ = _process(handler, FakeResource(CONTENT))
    assert handler.method == "HEAD"
    assert response.headers["ETag"] == '"v1"'


def test_get_content_with_its_headers():
    content = DavContent(
        body=b"pdf", content_type="application/pdf", etag='"k1"', headers={"X-Content-Type-Options": "nosniff"}
    )
    response, _ = _process(DavGetHandler(authenticator=None), resource=FakeResource(content))
    assert response.headers == {
        "X-Content-Type-Options": "nosniff",
        "Content-Type": "application/pdf",
        "ETag": '"k1"',
    }
    assert response.body == b"pdf"

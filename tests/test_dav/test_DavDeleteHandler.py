"""Unit tests for DavDeleteHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

import pytest

from app.dav.handler.DavDeleteHandler import DavDeleteHandler
from app.dav.model.DavRequest import DavRequest
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavText import DavText
from app.utils import errors as err
from app.utils.exceptions import RequestException

GETETAG = DavName(namespace="DAV:", name="getetag")


class FakeResource:
    def __init__(self, methods=frozenset({"DELETE", "GET"}), etag='"v1"'):
        self._methods = methods
        self._etag = etag
        self.deleted = False

    def methods(self):
        return self._methods

    def properties(self, names=None):
        return {GETETAG: DavText(value=self._etag)}

    def delete(self, reply=True):
        self.deleted = True
        self.reply = reply


def _process(resource=None, error=None, headers=None):
    with patch("app.dav.handler.DavDeleteHandler.DavResourceResolver.resolve") as resolve:
        resolve.return_value = resource
        resolve.side_effect = error
        request = DavRequest(method="DELETE", path="alice@example.org/Calendar/personal/e.ics", headers=headers or {})
        return DavDeleteHandler(authenticator=None).process(request, context=None)


def test_delete():
    resource = FakeResource()
    assert _process(resource).status == HTTPStatus.NO_CONTENT
    assert resource.deleted


def test_delete_of_the_version_read():
    resource = FakeResource()
    assert _process(resource, headers={"if-match": '"v1"'}).status == HTTPStatus.NO_CONTENT
    assert resource.deleted


def test_delete_changed_since_read():
    resource = FakeResource()
    with pytest.raises(RequestException) as ex:
        _process(resource, headers={"if-match": '"v0"'})
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
    assert not resource.deleted


def test_delete_collection_not_allowed():
    resource = FakeResource(methods=frozenset({"OPTIONS", "PROPFIND"}))
    response = _process(resource)
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "OPTIONS, PROPFIND"}
    assert not resource.deleted


def test_delete_unknown_path():
    with pytest.raises(RequestException) as ex:
        _process(error=RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND))
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND


def test_delete_without_reply():
    # Schedule-Reply: F asks an attendee removing its copy not to reply (RFC 6638 section 8.1)
    resource = FakeResource()
    _process(resource, headers={"schedule-reply": "F"})
    assert resource.reply is False
    _process(resource)
    assert resource.reply is True

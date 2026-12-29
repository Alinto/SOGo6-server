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
SCHEDULE_TAG = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-tag")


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


class FakeScheduledResource(FakeResource):
    def properties(self, names=None):
        return {**super().properties(names), SCHEDULE_TAG: DavText(value='"s1"')}


def test_delete_of_the_schedule_tag_read():
    resource = FakeScheduledResource()
    assert _process(resource, headers={"if-schedule-tag-match": '"s1"'}).status == HTTPStatus.NO_CONTENT
    assert resource.deleted


@pytest.mark.parametrize("resource", [FakeScheduledResource(), FakeResource()])
def test_delete_with_another_schedule_tag(resource):
    """A schedule tag changed since, or on a resource without one, fails the condition (RFC 6638 section 3.2.10.2)."""
    with pytest.raises(RequestException) as ex:
        _process(resource, headers={"if-schedule-tag-match": '"s0"'})
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
    assert not resource.deleted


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


# ========== Tests for the lock of the object ==========


class _RecordingLock:
    def __init__(self, steps):
        self.steps = steps

    def __enter__(self):
        self.steps.append("locked")

    def __exit__(self, *args):
        self.steps.append("released")


def test_delete_checked_and_deleted_under_the_lock():
    """If-Match is checked against the object read again under the lock of its event, then the object deleted."""
    steps = []
    resource = FakeResource()
    resource.delete = lambda reply=True: steps.append("deleted")

    def resolve(path, context):
        steps.append("read")
        return resource

    path = "alice@example.org/Calendar/personal/e.ics"
    with (
        patch("app.dav.handler.DavDeleteHandler.DavResourceResolver.resolve", side_effect=resolve),
        patch.object(DavDeleteHandler, "_write_lock", side_effect=lambda found: _RecordingLock(steps)),
    ):
        request = DavRequest(method="DELETE", path=path, headers={"if-match": '"v1"'})
        DavDeleteHandler(authenticator=None).process(request, context=None)

    assert steps == ["read", "locked", "read", "deleted", "released"]


class FakeCollection(FakeResource):
    """A calendar or an address book, which has no entity tag."""

    def properties(self, names=None):
        return {}


def test_delete_collection():
    collection = FakeCollection(methods=frozenset({"DELETE", "PROPFIND"}))
    assert _process(collection).status == HTTPStatus.NO_CONTENT
    assert collection.deleted


def test_delete_collection_with_if_match():
    collection = FakeCollection(methods=frozenset({"DELETE", "PROPFIND"}))
    with pytest.raises(RequestException) as ex:
        _process(collection, headers={"if-match": '"v1"'})
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
    assert not collection.deleted

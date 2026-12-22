"""Unit tests for DavPutHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

import pytest

from app.dav.handler.DavPutHandler import DavPutHandler
from app.dav.model.DavRequest import DavRequest
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavText import DavText
from app.utils import errors as err
from app.utils.exceptions import RequestException

GETETAG = DavName(namespace="DAV:", name="getetag")
SCHEDULE_TAG = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-tag")
CALENDAR = "alice@example.org/Calendar/personal"


class FakeResource:
    def __init__(self, methods=frozenset({"GET", "PUT"}), schedule_tag=None):
        self._methods = methods
        self._schedule_tag = schedule_tag
        self.written = []
        self.kept_answers = None

    def methods(self):
        return self._methods

    def properties(self, names=None):
        properties = {GETETAG: DavText(value='"v1"')}
        if self._schedule_tag is not None:
            properties[SCHEDULE_TAG] = DavText(value=self._schedule_tag)
        return properties

    def write(self, body, media_type, charset, keep_answers=False):
        self.written.append((body, media_type, charset))
        self.kept_answers = keep_answers

    def create_member(self, name, body, media_type, charset):
        self.written.append((name, body, media_type, charset))

    def answered_by_creation(self):
        return False


def _process(resources, path=f"{CALENDAR}/e.ics", headers=None):
    with patch(
        "app.dav.handler.DavPutHandler.DavResourceResolver.find", side_effect=lambda path, context: resources.get(path)
    ):
        request = DavRequest(
            method="PUT",
            path=path,
            headers=headers or {},
            body=b"VCALENDAR",
            media_type="text/calendar",
            charset="utf-8",
        )
        return DavPutHandler(authenticator=None).process(request, context=None)


@pytest.mark.parametrize("headers", [{}, {"if-match": '"v1"'}])
def test_put_replaces(headers):
    resource = FakeResource()
    response = _process({f"{CALENDAR}/e.ics": resource}, headers=headers)
    # Without entity tag: the object stored is not the one received
    assert (response.status, response.headers) == (HTTPStatus.NO_CONTENT, {})
    assert resource.written == [(b"VCALENDAR", "text/calendar", "utf-8")]


@pytest.mark.parametrize("headers", [{"if-match": '"v0"'}, {"if-none-match": "*"}])
def test_put_replace_condition_failed(headers):
    resource = FakeResource()
    with pytest.raises(RequestException) as ex:
        _process({f"{CALENDAR}/e.ics": resource}, headers=headers)
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
    assert not resource.written


class FakeAnsweredResource(FakeResource):
    def answered_by_creation(self):
        return True


def test_put_creation_of_a_delivered_invitation_replaces_it():
    # Thunderbird adds the invitation of a mail the server delivered to the calendar: its creation answers it
    resource = FakeAnsweredResource()
    response = _process({f"{CALENDAR}/e.ics": resource}, headers={"if-none-match": "*"})
    assert response.status == HTTPStatus.NO_CONTENT
    assert resource.written == [(b"VCALENDAR", "text/calendar", "utf-8")]


@pytest.mark.parametrize("path", [f"{CALENDAR}/e.ics", f"{CALENDAR}/e.ics/"])
def test_put_creates(path):
    calendar = FakeResource()
    response = _process({CALENDAR: calendar}, path=path, headers={"if-none-match": "*"})
    assert (response.status, response.headers) == (HTTPStatus.CREATED, {})
    assert calendar.written == [("e.ics", b"VCALENDAR", "text/calendar", "utf-8")]


def test_put_deleted_since_read():
    calendar = FakeResource()
    with pytest.raises(RequestException) as ex:
        _process({CALENDAR: calendar}, headers={"if-match": '"v1"'})
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
    assert not calendar.written


def test_put_unknown_calendar():
    with pytest.raises(RequestException) as ex:
        _process({})
    assert ex.value.error is err.ERROR_DAV_PARENT_NOT_FOUND


def test_put_collection_not_allowed():
    calendar = FakeResource(methods=frozenset({"OPTIONS", "PROPFIND"}))
    response = _process({CALENDAR: calendar}, path=CALENDAR)
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "OPTIONS, PROPFIND"}
    assert not calendar.written


# ========== Tests for the schedule tag ==========


def test_put_with_the_schedule_tag():
    """A client writes on the version of its schedule tag: the answers the server applied since are kept, and the
    response gives the schedule tag of the object written (RFC 6638 section 3.2.10)."""
    resource = FakeResource(schedule_tag='"s1"')
    response = _process({f"{CALENDAR}/e.ics": resource}, headers={"if-schedule-tag-match": '"s1"'})
    assert (response.status, response.headers) == (HTTPStatus.NO_CONTENT, {"Schedule-Tag": '"s1"'})
    assert resource.kept_answers


def test_put_without_the_schedule_tag_keeps_no_answer():
    resource = FakeResource(schedule_tag='"s1"')
    response = _process({f"{CALENDAR}/e.ics": resource}, headers={"if-match": '"v1"'})
    assert response.headers == {"Schedule-Tag": '"s1"'}
    assert resource.kept_answers is False


@pytest.mark.parametrize("schedule_tag", ['"s0"', None])
def test_put_schedule_tag_condition_failed(schedule_tag):
    resource = FakeResource(schedule_tag=schedule_tag)
    with pytest.raises(RequestException) as ex:
        _process({f"{CALENDAR}/e.ics": resource}, headers={"if-schedule-tag-match": '"s1"'})
    assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
    assert not resource.written


def test_put_creates_with_the_schedule_tag():
    """The response to the creation of a scheduling object gives its schedule tag (RFC 6638 section 3.2.10)."""
    calendar = FakeResource(methods=frozenset({"PUT", "MKCOL"}))
    created = FakeResource(schedule_tag='"s1"')
    resources = {CALENDAR: calendar}

    def create_member(name, body, media_type, charset):
        resources[f"{CALENDAR}/{name}"] = created

    calendar.create_member = create_member
    response = _process(resources, path=f"{CALENDAR}/new.ics")
    assert (response.status, response.headers) == (HTTPStatus.CREATED, {"Schedule-Tag": '"s1"'})



# ========== Tests for the lock of the object ==========


class _RecordingLock:
    def __init__(self, steps):
        self.steps = steps

    def __enter__(self):
        self.steps.append("locked")

    def __exit__(self, *args):
        self.steps.append("released")


def test_put_checked_and_written_under_the_lock():
    """If-Match is checked against the object read again under the lock of its event, then the object written: the
    write of another request between the check and this one would be lost."""
    steps = []
    resource = FakeResource()
    resource.write = lambda **kwargs: steps.append("written")
    resources = {f"{CALENDAR}/e.ics": resource}

    def find(path, context):
        steps.append("read")
        return resources.get(path)

    with (
        patch("app.dav.handler.DavPutHandler.DavResourceResolver.find", side_effect=find),
        patch.object(DavPutHandler, "_write_lock", side_effect=lambda found: _RecordingLock(steps)),
    ):
        request = DavRequest(method="PUT", path=f"{CALENDAR}/e.ics", headers={"if-match": '"v1"'}, body=b"VCALENDAR")
        DavPutHandler(authenticator=None).process(request, context=None)

    assert steps[:5] == ["read", "locked", "read", "written", "released"]


@pytest.mark.parametrize("headers, status", [({"if-match": '"v1"'}, None), ({}, HTTPStatus.CREATED)])
def test_put_of_an_object_deleted_before_the_lock(headers, status):
    """An object deleted by another request before the lock is taken is created again, unless the client writes the
    version it read."""
    calendar = FakeResource()
    found = iter([FakeResource(), None, calendar, None])
    with (
        patch("app.dav.handler.DavPutHandler.DavResourceResolver.find", side_effect=lambda path, context: next(found)),
        patch.object(DavPutHandler, "_write_lock", side_effect=lambda resource: _RecordingLock([])),
    ):
        request = DavRequest(method="PUT", path=f"{CALENDAR}/e.ics", headers=headers, body=b"VCALENDAR")
        if status is None:
            with pytest.raises(RequestException) as ex:
                DavPutHandler(authenticator=None).process(request, context=None)
            assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED
        else:
            assert DavPutHandler(authenticator=None).process(request, context=None).status == status
    assert calendar.written == ([] if status is None else [("e.ics", b"VCALENDAR", "", None)])


class FakeScheduledResource(FakeResource):
    """A scheduling object whose entity tag carries its schedule tag, an answer of another attendee applied since the
    version "s1-v1" a client read."""

    def properties(self, names=None):
        return {GETETAG: DavText(value='"s1-v2"'), SCHEDULE_TAG: DavText(value='"s1"')}


@pytest.mark.parametrize("if_match, written", [('"s1-v1"', True), ('"s0-v1"', False)])
def test_put_on_a_version_of_the_same_schedule(if_match, written):
    """A client without schedule tag writing on a version read before the answers the server applied since writes on
    its schedule, keeping these answers (RFC 6638 section 3.2.10); one read before a change of the organizer does
    not."""
    resource = FakeScheduledResource()
    if written:
        assert _process({f"{CALENDAR}/e.ics": resource}, headers={"if-match": if_match}).status == HTTPStatus.NO_CONTENT
        assert resource.kept_answers
    else:
        with pytest.raises(RequestException) as ex:
            _process({f"{CALENDAR}/e.ics": resource}, headers={"if-match": if_match})
        assert ex.value.error is err.ERROR_DAV_PRECONDITION_FAILED

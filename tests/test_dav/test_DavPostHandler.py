"""Unit tests for DavPostHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

import pytest

from app.dav.handler.DavPostHandler import DavPostHandler
from app.dav.model.DavRequest import DavRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException

OUTBOX = "alice@example.org/Calendar/outbox/"


class FakeResource:
    def __init__(self, methods=frozenset({"OPTIONS", "PROPFIND", "POST"})):
        self._methods = methods
        self.posted = []

    def methods(self):
        return self._methods

    def post(self, body, media_type, charset):
        self.posted.append((body, media_type, charset))
        return b"<schedule-response/>"


def _process(resource=None, error=None, path=OUTBOX):
    def _resolve(path, context):
        if error is not None:
            raise RequestException(error=error)
        return resource

    with patch("app.dav.handler.DavPostHandler.DavResourceResolver.resolve", side_effect=_resolve):
        request = DavRequest(
            method="POST", path=path, headers={}, body=b"VCALENDAR", media_type="text/calendar", charset="utf-8"
        )
        return DavPostHandler(authenticator=None).process(request, context=None)


# ========== Tests for process ==========


def test_post_outbox_answers_schedule_response():
    outbox = FakeResource()
    response = _process(outbox)
    assert response.status == HTTPStatus.OK
    assert response.headers == {"Content-Type": "application/xml; charset=utf-8"}
    assert response.body == b"<schedule-response/>"
    assert outbox.posted == [(b"VCALENDAR", "text/calendar", "utf-8")]


def test_post_not_allowed_lists_methods():
    calendar = FakeResource(methods=frozenset({"OPTIONS", "PROPFIND"}))
    response = _process(calendar, path="alice@example.org/Calendar/personal/")
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "OPTIONS, PROPFIND"}
    assert not calendar.posted


def test_post_unknown_path_not_found():
    with pytest.raises(RequestException) as ex:
        _process(error=err.ERROR_DAV_RESOURCE_NOT_FOUND, path="bob@example.org/Calendar/outbox/")
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND

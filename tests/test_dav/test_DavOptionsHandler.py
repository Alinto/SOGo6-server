"""Unit tests for DavOptionsHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

from app.dav.handler.DavOptionsHandler import DavOptionsHandler
from app.dav.model.DavRequest import DavRequest


class FakeResource:
    def methods(self):
        return frozenset({"PROPFIND", "OPTIONS"})


def test_options_headers():
    with patch("app.dav.handler.DavOptionsHandler.DavResourceResolver.resolve", return_value=FakeResource()) as resolve:
        response = DavOptionsHandler(authenticator=None).process(
            DavRequest(method="OPTIONS", path="alice@example.org/"), context=None
        )
    assert response.status == HTTPStatus.OK
    assert response.headers["DAV"] == "1, calendar-access"
    assert response.headers["Allow"] == "OPTIONS, PROPFIND"
    assert response.body == b""
    assert resolve.call_args.kwargs["path"] == "alice@example.org/"

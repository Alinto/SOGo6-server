"""Unit tests for DavNotAllowedHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

from app.dav.handler.DavNotAllowedHandler import DavNotAllowedHandler
from app.dav.model.DavRequest import DavRequest


class FakeResource:
    def methods(self):
        return frozenset({"PROPFIND", "OPTIONS"})


def test_not_allowed_with_the_methods_of_the_resource():
    with patch(
        "app.dav.handler.DavNotAllowedHandler.DavResourceResolver.resolve", return_value=FakeResource()
    ) as resolve:
        response = DavNotAllowedHandler(authenticator=None).process(
            DavRequest(method="PUT", path="alice@example.org/Calendar/"), context=None
        )
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.headers == {"Allow": "OPTIONS, PROPFIND"}
    assert resolve.call_args.kwargs["path"] == "alice@example.org/Calendar/"

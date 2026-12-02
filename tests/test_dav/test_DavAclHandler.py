"""Unit tests for DavAclHandler - the resolver is patched."""

from http import HTTPStatus
from unittest.mock import patch

import pytest

from app.dav.handler.DavAclHandler import DavAclHandler
from app.dav.model.DavRequest import DavRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException


class FakeResource:
    path = "/dav/alice@example.org/Calendar/personal/"


def _process(error=None):
    with patch("app.dav.handler.DavAclHandler.DavResourceResolver.resolve") as resolve:
        resolve.return_value = FakeResource()
        resolve.side_effect = error
        return DavAclHandler(authenticator=None).process(
            DavRequest(method="ACL", path="alice@example.org/Calendar/personal/", body=b"<D:acl xmlns:D='DAV:'/>"),
            context=None,
        )


# ========== Tests for process ==========


def test_acl_refused():
    response = _process()
    assert response.status == HTTPStatus.FORBIDDEN
    assert response.headers == {"Content-Type": "application/xml; charset=utf-8"}
    assert b"<D:need-privileges><D:resource><D:href>/dav/alice@example.org/Calendar/personal/</D:href>" in response.body
    assert b"<D:privilege><D:write-acl /></D:privilege>" in response.body


def test_acl_unknown_path():
    with pytest.raises(RequestException) as ex:
        _process(error=RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND))
    assert ex.value.error is err.ERROR_DAV_RESOURCE_NOT_FOUND

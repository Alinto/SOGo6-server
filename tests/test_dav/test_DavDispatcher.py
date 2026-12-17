"""Unit tests for DavDispatcher - handlers are fakes, no WSGI layer involved."""

from http import HTTPStatus
import logging

import pytest

from app.dav.DavConst import DAV_AUTH_CHALLENGE
from app.dav.DavDispatcher import DavDispatcher
from app.dav.model.DavRequest import DavRequest
from app.dav.model.DavResponse import DavResponse
from app.manager.dav.protocol.DavFilterException import DavFilterException
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavRefusedFilter import DavRefusedFilter
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException


class FakePropfindHandler:
    def __init__(self, error=None, exception=None):
        self.method = "PROPFIND"
        self.exception = RequestException(error=error) if error is not None else exception
        self.calls = []

    def handle(self, request):
        self.calls.append(request)
        if self.exception is not None:
            raise self.exception
        return DavResponse(status=HTTPStatus.MULTI_STATUS)


class FakeNotAllowedHandler:
    def __init__(self):
        self.method = "*"
        self.calls = []

    def handle(self, request):
        self.calls.append(request)
        return DavResponse(status=HTTPStatus.METHOD_NOT_ALLOWED, headers={"Allow": "OPTIONS, PROPFIND"})


class FakePublicHandler:
    def __init__(self):
        self.calls = []

    def handle(self, request):
        self.calls.append(request)
        return DavResponse(status=HTTPStatus.OK)


def _dispatch(handler, request, sogo_state=cs.SOGO_OK, not_allowed_handler=None, public_handler=None):
    return DavDispatcher(
        handlers=[handler],
        not_allowed_handler=not_allowed_handler or FakeNotAllowedHandler(),
        public_handler=public_handler or FakePublicHandler(),
        sogo_state=sogo_state,
    ).dispatch(request)


def test_dispatch_to_method_handler():
    handler = FakePropfindHandler()
    request = DavRequest(method="PROPFIND", path="alice@example.org/")
    assert _dispatch(handler, request).status == HTTPStatus.MULTI_STATUS
    assert handler.calls == [request]


def test_method_without_handler_not_allowed():
    not_allowed_handler = FakeNotAllowedHandler()
    request = DavRequest(method="PUT", path="alice@example.org/Calendar/")
    response = _dispatch(FakePropfindHandler(), request, not_allowed_handler=not_allowed_handler)
    assert response.status == HTTPStatus.METHOD_NOT_ALLOWED
    assert not_allowed_handler.calls == [request]


def test_not_configured_unavailable():
    handler = FakePropfindHandler()
    response = _dispatch(handler, DavRequest(method="PROPFIND", path=""), sogo_state=cs.SOGO_NOT_INIT)
    assert response.status == HTTPStatus.SERVICE_UNAVAILABLE
    assert not handler.calls


def test_request_exception_uses_error_status():
    handler = FakePropfindHandler(error=err.ERROR_SHARE_NOT_FOUND)
    response = _dispatch(handler, DavRequest(method="PROPFIND", path="bob@example.org/"))
    assert response.status == HTTPStatus.NOT_FOUND
    assert response.body == b""


def test_failed_condition_named_in_body():
    handler = FakePropfindHandler(error=err.ERROR_DAV_PROPFIND_INFINITE_DEPTH)
    response = _dispatch(handler, DavRequest(method="PROPFIND", path=""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert response.headers == {"Content-Type": "application/xml; charset=utf-8"}
    assert response.body.endswith(b'<D:error xmlns:D="DAV:"><D:propfind-finite-depth /></D:error>')


def test_report_not_supported_named_in_body():
    response = _dispatch(FakePropfindHandler(error=err.ERROR_DAV_REPORT_NOT_SUPPORTED), DavRequest("PROPFIND", ""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert response.body.endswith(b'<D:error xmlns:D="DAV:"><D:supported-report /></D:error>')


def test_filter_invalid_named_in_body():
    response = _dispatch(FakePropfindHandler(error=err.ERROR_DAV_FILTER_INVALID), DavRequest("PROPFIND", ""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert b"<C:valid-filter />" in response.body


def test_timezone_invalid_named_in_body():
    # The time zone of a report refused by the calendar module, which answers 422
    response = _dispatch(FakePropfindHandler(error=err.ERROR_CALENDAR_ICS_PARSE_FAILED), DavRequest("PROPFIND", ""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert b"<C:valid-calendar-data />" in response.body


def test_filter_not_supported_named_in_body():
    refused = DavRefusedFilter(
        element=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="prop-filter"), name="UID"
    )
    response = _dispatch(FakePropfindHandler(exception=DavFilterException(refused)), DavRequest("PROPFIND", ""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert b'<C:supported-filter><C:prop-filter name="UID" /></C:supported-filter>' in response.body


def test_unauthorized_carries_challenge():
    handler = FakePropfindHandler(error=err.ERROR_LOGIN_FAILED)
    response = _dispatch(handler, DavRequest(method="PROPFIND", path=""))
    assert response.status == HTTPStatus.UNAUTHORIZED
    assert response.headers["WWW-Authenticate"] == DAV_AUTH_CHALLENGE


@pytest.mark.parametrize("error", [err.ERROR_AUTHENTICATED_ROUTE, err.ERROR_WRONG_AUTHORIZATION_TYPE])
def test_credentials_missing_or_malformed_carry_challenge(error):
    response = _dispatch(FakePropfindHandler(error=error), DavRequest(method="PROPFIND", path=""))
    assert (response.status, response.headers["WWW-Authenticate"]) == (HTTPStatus.UNAUTHORIZED, DAV_AUTH_CHALLENGE)


def test_credentials_of_the_server_refused_without_challenge(caplog):
    """A user source refusing the credentials of the server, a service account of LDAP, is a fault of the server: a
    401 would have the client ask the user again a password that is right."""
    caplog.set_level(logging.INFO, logger="sogolog.dav")
    handler = FakePropfindHandler(error=err.ERROR_LDAP_BIND_WRONG_CRED)
    response = _dispatch(handler, DavRequest(method="PROPFIND", path=""))
    assert (response.status, response.headers) == (HTTPStatus.INTERNAL_SERVER_ERROR, {})
    assert [record.levelno for record in caplog.records if record.name == "sogolog.dav"] == [logging.ERROR]


def test_insecure_forbidden_without_challenge():
    handler = FakePropfindHandler(error=err.ERROR_DAV_INSECURE_CONNECTION)
    response = _dispatch(handler, DavRequest(method="PROPFIND", path=""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert "WWW-Authenticate" not in response.headers


@pytest.mark.parametrize(
    "error, level",
    [
        (err.ERROR_AUTHENTICATED_ROUTE, logging.INFO),
        (err.ERROR_LOGIN_FAILED, logging.WARNING),
        (err.ERROR_UNKOWN, logging.ERROR),
    ],
)
def test_failure_log_level(caplog, error, level):
    caplog.set_level(logging.INFO, logger="sogolog.dav")
    _dispatch(FakePropfindHandler(error=error), DavRequest(method="PROPFIND", path=""))
    assert [record.levelno for record in caplog.records if record.name == "sogolog.dav"] == [level]


@pytest.mark.parametrize(
    "error, status, condition",
    [
        (err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED, HTTPStatus.FORBIDDEN, b"<C:supported-calendar-data />"),
        (err.ERROR_DAV_CALENDAR_DATA_INVALID, HTTPStatus.FORBIDDEN, b"<C:valid-calendar-data />"),
        (err.ERROR_CALENDAR_ICS_EVENTS_INVALID, HTTPStatus.FORBIDDEN, b"<C:valid-calendar-object-resource />"),
        (err.ERROR_CALENDAR_EVENT_TYPE_CHANGED, HTTPStatus.FORBIDDEN, b"<C:valid-calendar-object-resource />"),
        (err.ERROR_CALENDAR_END_BEFORE_START, HTTPStatus.FORBIDDEN, b"<C:valid-calendar-data />"),
        (err.ERROR_CALENDAR_EVENT_DURATION_TOO_LONG, HTTPStatus.FORBIDDEN, b"<C:valid-calendar-data />"),
        (err.ERROR_CALENDAR_JSON_PARSE_FAILED, HTTPStatus.FORBIDDEN, b"<C:valid-calendar-data />"),
        (err.ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE, HTTPStatus.FORBIDDEN, b"<C:max-resource-size />"),
        (err.ERROR_CALENDAR_EVENT_DUPLICATE, HTTPStatus.CONFLICT, b"<C:no-uid-conflict />"),
        (
            err.ERROR_CALENDAR_NOT_ORGANIZER,
            HTTPStatus.FORBIDDEN,
            b"<C:allowed-attendee-scheduling-object-change />",
        ),
        (err.ERROR_CALENDAR_ACCESS_DENIED, HTTPStatus.FORBIDDEN, b"<D:need-privileges />"),
    ],
)
def test_calendar_object_refused_named_in_body(error, status, condition):
    response = _dispatch(FakePropfindHandler(error=error), DavRequest("PROPFIND", ""))
    assert response.status == status
    assert condition in response.body


def test_organizer_not_owner_named_in_body():
    response = _dispatch(FakePropfindHandler(error=err.ERROR_DAV_ORGANIZER_NOT_OWNER), DavRequest("PROPFIND", ""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert b"<C:valid-organizer />" in response.body


def test_scheduling_message_refused_named_in_body():
    response = _dispatch(
        FakePropfindHandler(error=err.ERROR_CALENDAR_FREEBUSY_INVALID_REQUEST), DavRequest("PROPFIND", "")
    )
    assert response.status == HTTPStatus.BAD_REQUEST
    assert b"<C:valid-scheduling-message />" in response.body


def test_outbox_organizer_refused_named_in_body():
    response = _dispatch(
        FakePropfindHandler(error=err.ERROR_DAV_ORGANIZER_NOT_OUTBOX_OWNER), DavRequest("PROPFIND", "")
    )
    assert response.status == HTTPStatus.FORBIDDEN
    assert b"<C:valid-organizer />" in response.body


def test_too_many_attendees_named_in_body():
    response = _dispatch(
        FakePropfindHandler(error=err.ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES), DavRequest("PROPFIND", "")
    )
    assert response.status == HTTPStatus.FORBIDDEN
    assert b"<C:max-attendees-per-instance />" in response.body


def test_privilege_lacking_named_in_body():
    exception = DavPrivilegeException(
        error=err.ERROR_CALENDAR_ACCESS_DENIED,
        href=DavHref(path="/dav/alice@example.org/Calendar/k-ics/"),
        privilege=DavPrivilege(name=DavName(namespace="DAV:", name="bind")),
    )
    response = _dispatch(FakePropfindHandler(exception=exception), DavRequest("PROPFIND", ""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert (
        b"<D:need-privileges><D:resource><D:href>/dav/alice@example.org/Calendar/k-ics/</D:href>"
        b"<D:privilege><D:bind /></D:privilege></D:resource></D:need-privileges>"
    ) in response.body


@pytest.mark.parametrize(
    "error, condition",
    [
        (err.ERROR_DAV_ACTION_INVALID, b"<C:valid-action />"),
        (err.ERROR_DAV_RID_NOT_SUPPORTED, b"<C:valid-rid />"),
        (err.ERROR_DAV_MANAGED_ID_INVALID, b"<C:valid-managed-id />"),
        (err.ERROR_CALENDAR_EVENT_FILES_TOO_MANY, b"<C:max-attachments-per-resource />"),
        (err.ERROR_CALENDAR_EVENT_FILE_UNKNOWN, b"<C:valid-managed-id-parameter />"),
        (err.ERROR_FILE_TOO_LARGE, b"<C:max-attachment-size />"),
    ],
)
def test_conditions_of_the_files_named_in_body(error, condition):
    response = _dispatch(FakePropfindHandler(error=error), DavRequest(method="PROPFIND", path=""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert condition in response.body


# ========== Tests for the public path ==========


@pytest.mark.parametrize("method", ["GET", "PUT", "PROPFIND"])
@pytest.mark.parametrize("path", ["public/bob@example.org/freebusy.ifb", "public", "public/x/y/"])
def test_public_path_to_public_handler(method, path):
    """Under public/, any method goes to the public handler, without the authentication of the method handlers."""
    handler, public = FakePropfindHandler(), FakePublicHandler()
    response = _dispatch(handler, DavRequest(method=method, path=path), public_handler=public)
    assert response.status == HTTPStatus.OK
    assert [request.path for request in public.calls] == [path]
    assert not handler.calls


def test_public_failure_uses_error_status():
    public = FakePublicHandler()
    public.handle = lambda request: (_ for _ in ()).throw(RequestException(error=err.ERROR_DAV_RESOURCE_NOT_FOUND))
    response = _dispatch(FakePropfindHandler(), DavRequest("GET", "public/x/freebusy.ifb"), public_handler=public)
    assert response.status == HTTPStatus.NOT_FOUND


def test_account_named_public_prefix_not_public():
    """Only the segment "public" itself is the public path."""
    handler, public = FakePropfindHandler(), FakePublicHandler()
    _dispatch(handler, DavRequest(method="PROPFIND", path="publicity@example.org/"), public_handler=public)
    assert handler.calls and not public.calls


def test_collation_not_supported_named_in_body():
    response = _dispatch(FakePropfindHandler(error=err.ERROR_DAV_COLLATION_NOT_SUPPORTED), DavRequest("PROPFIND", ""))
    assert response.status == HTTPStatus.FORBIDDEN
    assert b"<CR:supported-collation />" in response.body

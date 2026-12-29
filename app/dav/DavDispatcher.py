from __future__ import annotations
from typing import TYPE_CHECKING

import logging
from http import HTTPStatus

from app.dav.DavConst import DAV_AUTH_CHALLENGE, DAV_PUBLIC_NAME, DAV_XML_CONTENT_TYPE
from app.dav.model.DavResponse import DavResponse
from app.manager.dav.protocol.DavFilterException import DavFilterException
from app.manager.dav.protocol.DavPrivilegeException import DavPrivilegeException
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_ALLOWED_ATTENDEE_CHANGE,
    CALDAV_MAX_ATTACHMENT_SIZE,
    CALDAV_MAX_ATTACHMENTS_PER_RESOURCE,
    CALDAV_MAX_ATTENDEES_PER_INSTANCE,
    CALDAV_MAX_RESOURCE_SIZE,
    CALDAV_NO_UID_CONFLICT,
    CALDAV_SUPPORTED_CALENDAR_DATA,
    CALDAV_SUPPORTED_FILTER,
    CALDAV_VALID_CALENDAR_DATA,
    CALDAV_VALID_CALENDAR_OBJECT_RESOURCE,
    CALDAV_VALID_ACTION,
    CALDAV_VALID_FILTER,
    CALDAV_VALID_MANAGED_ID,
    CALDAV_VALID_MANAGED_ID_PARAMETER,
    CALDAV_VALID_ORGANIZER,
    CALDAV_VALID_RID,
    CALDAV_VALID_SCHEDULING_MESSAGE,
    CARDDAV_MAX_RESOURCE_SIZE,
    CARDDAV_NO_UID_CONFLICT,
    CARDDAV_SUPPORTED_ADDRESS_DATA,
    CARDDAV_SUPPORTED_ADDRESS_DATA_CONVERSION,
    CARDDAV_SUPPORTED_COLLATION,
    CARDDAV_VALID_ADDRESS_DATA,
    CALDAV_CALENDAR_COLLECTION_LOCATION_OK,
    CARDDAV_ADDRESSBOOK_COLLECTION_LOCATION_OK,
    DAV_NEED_PRIVILEGES,
    DAV_PROPFIND_FINITE_DEPTH,
    DAV_SUPPORTED_REPORT,
    DAV_VALID_RESOURCETYPE,
)
from app.manager.dav.protocol.model.DavError import DavError
from app.manager.dav.protocol.serializer.DavErrorSerializerXml import DavErrorSerializerXml
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_dav

if TYPE_CHECKING:
    from app.dav.handler.DavHandler import DavHandler
    from app.dav.handler.DavPublicHandler import DavPublicHandler
    from app.dav.model.DavRequest import DavRequest
    from app.manager.dav.protocol.model.DavName import DavName


class DavDispatcher:
    """Route a DAV request to the handler of its HTTP method.

    Every request is refused with 503 while SOGo has no configuration, so that clients retry later
    instead of dropping the account. The WSGI layer lets through the methods of ``DAV_RECOGNIZED_METHODS``: a
    method without handler goes to ``not_allowed_handler``, which answers 405 with the methods of the resource. A
    path under ``DAV_PUBLIC_NAME`` goes to ``public_handler`` whatever its method, without authentication. A
    ``RequestException`` raised by a handler, authentication included, is turned into the HTTP status of
    its error, 403 for the data of a client the calendar module refuses, with an XML body naming the condition the
    request failed when the error has one (RFC 4918 section 16); unexpected exceptions are left to the WSGI layer,
    which logs them.
    """

    # Condition named in the body of an error response, by error raised
    _CONDITIONS: dict[err.E, DavName] = {
        err.ERROR_DAV_PROPFIND_INFINITE_DEPTH: DAV_PROPFIND_FINITE_DEPTH,
        err.ERROR_DAV_REPORT_NOT_SUPPORTED: DAV_SUPPORTED_REPORT,
        err.ERROR_DAV_FILTER_NOT_SUPPORTED: CALDAV_SUPPORTED_FILTER,
        err.ERROR_DAV_FILTER_INVALID: CALDAV_VALID_FILTER,
        err.ERROR_DAV_CALENDAR_DATA_NOT_SUPPORTED: CALDAV_SUPPORTED_CALENDAR_DATA,
        err.ERROR_DAV_CALENDAR_DATA_INVALID: CALDAV_VALID_CALENDAR_DATA,
        err.ERROR_DAV_CALENDAR_OBJECT_TOO_LARGE: CALDAV_MAX_RESOURCE_SIZE,
        err.ERROR_CALENDAR_ICS_PARSE_FAILED: CALDAV_VALID_CALENDAR_DATA,
        err.ERROR_CALENDAR_END_BEFORE_START: CALDAV_VALID_CALENDAR_DATA,
        err.ERROR_CALENDAR_EVENT_DURATION_TOO_LONG: CALDAV_VALID_CALENDAR_DATA,
        err.ERROR_CALENDAR_JSON_PARSE_FAILED: CALDAV_VALID_CALENDAR_DATA,
        err.ERROR_CALENDAR_ICS_EVENTS_INVALID: CALDAV_VALID_CALENDAR_OBJECT_RESOURCE,
        err.ERROR_CALENDAR_EVENT_TYPE_CHANGED: CALDAV_VALID_CALENDAR_OBJECT_RESOURCE,
        err.ERROR_CALENDAR_EVENT_DUPLICATE: CALDAV_NO_UID_CONFLICT,
        err.ERROR_CALENDAR_NOT_ORGANIZER: CALDAV_ALLOWED_ATTENDEE_CHANGE,
        err.ERROR_CALENDAR_ACCESS_DENIED: DAV_NEED_PRIVILEGES,
        err.ERROR_DAV_ORGANIZER_NOT_OWNER: CALDAV_VALID_ORGANIZER,
        err.ERROR_DAV_ORGANIZER_NOT_OUTBOX_OWNER: CALDAV_VALID_ORGANIZER,
        err.ERROR_CALENDAR_FREEBUSY_INVALID_REQUEST: CALDAV_VALID_SCHEDULING_MESSAGE,
        err.ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES: CALDAV_MAX_ATTENDEES_PER_INSTANCE,
        # The files of the calendar objects (RFC 8607 section 3.11)
        err.ERROR_DAV_ACTION_INVALID: CALDAV_VALID_ACTION,
        err.ERROR_DAV_RID_NOT_SUPPORTED: CALDAV_VALID_RID,
        err.ERROR_DAV_MANAGED_ID_INVALID: CALDAV_VALID_MANAGED_ID,
        err.ERROR_CALENDAR_EVENT_FILES_TOO_MANY: CALDAV_MAX_ATTACHMENTS_PER_RESOURCE,
        err.ERROR_CALENDAR_EVENT_FILE_UNKNOWN: CALDAV_VALID_MANAGED_ID_PARAMETER,
        err.ERROR_FILE_TOO_LARGE: CALDAV_MAX_ATTACHMENT_SIZE,
        # The reports of CardDAV (RFC 6352 section 8.3)
        err.ERROR_DAV_COLLATION_NOT_SUPPORTED: CARDDAV_SUPPORTED_COLLATION,
        err.ERROR_DAV_ADDRESS_DATA_CONVERSION_NOT_SUPPORTED: CARDDAV_SUPPORTED_ADDRESS_DATA_CONVERSION,
        # The writes of CardDAV (RFC 6352 section 6.3.2.1)
        err.ERROR_DAV_ADDRESS_DATA_NOT_SUPPORTED: CARDDAV_SUPPORTED_ADDRESS_DATA,
        err.ERROR_DAV_ADDRESS_DATA_INVALID: CARDDAV_VALID_ADDRESS_DATA,
        err.ERROR_DAV_ADDRESS_OBJECT_TOO_LARGE: CARDDAV_MAX_RESOURCE_SIZE,
        err.ERROR_CONTACT_DISPLAY_NAME_REQUIRED: CARDDAV_VALID_ADDRESS_DATA,
        err.ERROR_CONTACT_FIELD_TOO_LONG: CARDDAV_VALID_ADDRESS_DATA,
        err.ERROR_CONTACT_DUPLICATE: CARDDAV_NO_UID_CONFLICT,
        err.ERROR_CONTACT_LIST_DUPLICATE: CARDDAV_NO_UID_CONFLICT,
        err.ERROR_CONTACT_ACCESS_DENIED: DAV_NEED_PRIVILEGES,
        # The creation of a calendar or an address book (RFC 5689 section 3.1, RFC 4791 section 5.3.1)
        err.ERROR_DAV_RESOURCETYPE_INVALID: DAV_VALID_RESOURCETYPE,
        err.ERROR_DAV_CALENDAR_LOCATION_INVALID: CALDAV_CALENDAR_COLLECTION_LOCATION_OK,
        err.ERROR_DAV_ADDRESSBOOK_LOCATION_INVALID: CARDDAV_ADDRESSBOOK_COLLECTION_LOCATION_OK,
    }
    # Errors of the calendar module refusing the data of a client, the end of an event before its start, a text over
    # its limit or a busy time request over its attendees included: a failed precondition, answered with 403 rather
    # than their own 400 or 422 (RFC 4791 section 1.3)
    _PRECONDITIONS_FAILED: frozenset[err.E] = frozenset(
        {
            err.ERROR_CALENDAR_ICS_PARSE_FAILED,
            err.ERROR_CALENDAR_END_BEFORE_START,
            err.ERROR_CALENDAR_EVENT_DURATION_TOO_LONG,
            err.ERROR_CALENDAR_JSON_PARSE_FAILED,
            err.ERROR_CALENDAR_ICS_EVENTS_INVALID,
            err.ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES,
            err.ERROR_FILE_TOO_LARGE,
            err.ERROR_CONTACT_DISPLAY_NAME_REQUIRED,
            err.ERROR_CONTACT_FIELD_TOO_LONG,
        }
    )

    # Errors of the credentials of the client, the only ones answered with 401 and its challenge. Another 401 is a user
    # source refusing the credentials of the server, its service account of LDAP: answered 500, a challenge would have
    # the client ask the user again a password that is right
    _CLIENT_CREDENTIALS_REFUSED: frozenset[err.E] = frozenset(
        {err.ERROR_AUTHENTICATED_ROUTE, err.ERROR_WRONG_AUTHORIZATION_TYPE, err.ERROR_LOGIN_FAILED}
    )

    def __init__(
        self,
        handlers: list[DavHandler],
        not_allowed_handler: DavHandler,
        public_handler: DavPublicHandler,
        sogo_state: int,
    ) -> None:
        self._handlers: dict[str, DavHandler] = {handler.method: handler for handler in handlers}
        self._not_allowed_handler: DavHandler = not_allowed_handler
        self._public_handler: DavPublicHandler = public_handler
        self._sogo_state: int = sogo_state
        self._error_serializer: DavErrorSerializerXml = DavErrorSerializerXml()

    def dispatch(self, request: DavRequest) -> DavResponse:
        """Run the handler of the request method and return its response.

        A 401 always carries the Basic challenge, which this status requires (RFC 9110 section 15.5.2): it answers the
        credentials of the client only (see _CLIENT_CREDENTIALS_REFUSED).
        """
        if self._sogo_state != cs.SOGO_OK:
            return DavResponse(status=HTTPStatus.SERVICE_UNAVAILABLE)
        handler: DavHandler | DavPublicHandler = self._handlers.get(request.method, self._not_allowed_handler)
        if request.path.split("/", 1)[0] == DAV_PUBLIC_NAME:
            handler = self._public_handler
        try:
            return handler.handle(request)
        except RequestException as ex:
            status: HTTPStatus = HTTPStatus(ex.http_status)
            if ex.error in DavDispatcher._PRECONDITIONS_FAILED:
                status = HTTPStatus.FORBIDDEN
            elif status == HTTPStatus.UNAUTHORIZED and ex.error not in DavDispatcher._CLIENT_CREDENTIALS_REFUSED:
                status = HTTPStatus.INTERNAL_SERVER_ERROR
            log_level: int = logging.WARNING
            if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
                log_level = logging.ERROR
            elif ex.error is err.ERROR_AUTHENTICATED_ROUTE:
                # Most clients send their first request without credentials and wait for the challenge
                log_level = logging.INFO
            logger_dav.log(
                log_level, "%s %s%s failed: %s %s", request.method, request.root, request.path, ex.error.c, ex.error.m
            )
            if status == HTTPStatus.UNAUTHORIZED:
                return DavResponse(status=status, headers={"WWW-Authenticate": DAV_AUTH_CHALLENGE})
            condition: DavName | None = DavDispatcher._CONDITIONS.get(ex.error)
            if condition is None:
                return DavResponse(status=status)
            error: DavError = DavError(condition=condition)
            if isinstance(ex, DavFilterException):
                error = DavError(condition=condition, refused_filter=ex.refused)
            elif isinstance(ex, DavPrivilegeException):
                error = DavError(condition=condition, href=ex.href, privilege=ex.privilege)
            return DavResponse(
                status=status,
                headers={"Content-Type": DAV_XML_CONTENT_TYPE},
                body=self._error_serializer.serialize(error),
            )

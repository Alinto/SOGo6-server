"""Unit tests for CalFreeBusyRequest - the limit of the attendees of a request."""

from datetime import datetime, timezone

import pytest

from app.module.calendar.CalendarConst import MAX_FREEBUSY_ATTENDEES
from app.module.calendar.model.CalFreeBusyRequest import CalFreeBusyRequest
from app.utils import errors as err
from app.utils.exceptions import RequestException


def _request(attendees):
    return CalFreeBusyRequest(
        start=datetime(2038, 3, 1, tzinfo=timezone.utc),
        end=datetime(2038, 3, 2, tzinfo=timezone.utc),
        attendees=attendees,
    )


def _addresses(count):
    return [f"user{index}@example.org" for index in range(count)]


def test_validate_at_limit():
    _request(_addresses(MAX_FREEBUSY_ATTENDEES)).validate()


def test_validate_over_limit():
    with pytest.raises(RequestException) as ex:
        _request(_addresses(MAX_FREEBUSY_ATTENDEES + 1)).validate()
    assert ex.value.error == err.ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES


def test_validate_counts_duplicates():
    with pytest.raises(RequestException) as ex:
        _request(_addresses(MAX_FREEBUSY_ATTENDEES) + ["USER0@example.org"]).validate()
    assert ex.value.error == err.ERROR_CALENDAR_FREEBUSY_TOO_MANY_ATTENDEES

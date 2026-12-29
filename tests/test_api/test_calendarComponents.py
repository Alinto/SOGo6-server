"""Unit tests for the nested calendar schemas of the API."""
import pytest
from marshmallow import ValidationError

from app.api.v1.calendar.schemas.components import AttendeeSchema


@pytest.mark.parametrize("given", ["resource", "RESOURCE", "Resource"])
def test_attendee_cutype_is_case_insensitive(given):
    """RFC 5545 parameter values are case-insensitive: loaded as the lowercase enum value."""
    assert AttendeeSchema().load({"email": "room1@example.org", "cutype": given})["cutype"] == "resource"


def test_attendee_unknown_cutype_is_refused():
    with pytest.raises(ValidationError):
        AttendeeSchema().load({"email": "room1@example.org", "cutype": "spaceship"})

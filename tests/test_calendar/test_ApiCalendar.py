from flask import Flask, g

from app.api.v1.calendar.ApiCalendar import init_calendar_config
from app.utils.errors import ERROR_CALENDAR_JSON_PARSE_FAILED


def test_nul_in_body_refused():
    with Flask(__name__).test_request_context("/calendars", method="POST", json={"name": "a\x00b"}):
        body, status = init_calendar_config()
        assert (body["error_code"], status) == (ERROR_CALENDAR_JSON_PARSE_FAILED.c, 422)
        assert "inter" not in g

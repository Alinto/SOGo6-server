"""Unit tests for CalAttendee."""

from dataclasses import replace

from app.module.calendar.model.CalAttendee import CalAttendee


def test_addresses_in_lowercase():
    attendee = CalAttendee(
        email="John.Doe@Example.org",
        sent_by="Assistant@Example.org",
        delegated_from="Boss@Example.org",
        delegated_to="Other@Example.org",
        email_param="John.Doe@Example.org",
    )
    assert attendee.email == "john.doe@example.org"
    assert attendee.sent_by == "assistant@example.org"
    assert attendee.delegated_from == "boss@example.org"
    assert attendee.delegated_to == "other@example.org"
    assert attendee.email_param == "John.Doe@Example.org"
    assert replace(attendee, email="Jane@Example.org").email == "jane@example.org"

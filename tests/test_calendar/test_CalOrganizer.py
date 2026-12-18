"""Unit tests for CalOrganizer."""

from app.module.calendar.model.CalOrganizer import CalOrganizer


def test_addresses_in_lowercase():
    organizer = CalOrganizer(email="Boss@Example.org", sent_by="Assistant@Example.org", email_param="Boss@Example.org")
    assert organizer.email == "boss@example.org"
    assert organizer.sent_by == "assistant@example.org"
    assert organizer.email_param == "Boss@Example.org"

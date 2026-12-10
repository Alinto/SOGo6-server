"""Unit tests for DavScheduleResponseSerializerXml - the body is compared to the expected XML."""

from xml.etree.ElementTree import fromstring

from app.manager.dav.protocol.model.DavScheduleRecipient import DavScheduleRecipient
from app.manager.dav.protocol.model.DavScheduleResponse import DavScheduleResponse
from app.manager.dav.protocol.serializer.DavScheduleResponseSerializerXml import DavScheduleResponseSerializerXml

DECLARATION = b"<?xml version='1.0' encoding='utf-8'?>\n"
CALDAV = "{urn:ietf:params:xml:ns:caldav}"

# ========== Tests for serialize ==========


def test_schedule_response_success():
    response = DavScheduleResponse(
        recipients=(DavScheduleRecipient(address="mailto:bob@example.org", status="2.0;Success", calendar_data="ICS"),)
    )
    assert DavScheduleResponseSerializerXml().serialize(response) == DECLARATION + (
        b'<C:schedule-response xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><C:response><C:recipient>'
        b"<D:href>mailto:bob@example.org</D:href></C:recipient><C:request-status>2.0;Success</C:request-status>"
        b"<C:calendar-data>ICS</C:calendar-data></C:response></C:schedule-response>"
    )


def test_schedule_response_without_data():
    response = DavScheduleResponse(
        recipients=(
            DavScheduleRecipient(address="mailto:bob@example.org", status="2.0;Success", calendar_data="ICS"),
            DavScheduleRecipient(address="mailto:who@example.net", status="3.7;Invalid calendar user"),
        )
    )
    root = fromstring(DavScheduleResponseSerializerXml().serialize(response))
    second = root.findall(f"{CALDAV}response")[1]
    assert second.find(f"{CALDAV}recipient/{{DAV:}}href").text == "mailto:who@example.net"
    assert second.find(f"{CALDAV}request-status").text == "3.7;Invalid calendar user"
    assert second.find(f"{CALDAV}calendar-data") is None


def test_schedule_response_escapes_text():
    text = "BEGIN:VCALENDAR\nX-A:<b>&amp</b>\nEND:VCALENDAR\n"
    response = DavScheduleResponse(
        recipients=(DavScheduleRecipient(address="mailto:bob@example.org", status="2.0;Success", calendar_data=text),)
    )
    root = fromstring(DavScheduleResponseSerializerXml().serialize(response))
    assert root.find(f"{CALDAV}response/{CALDAV}calendar-data").text == text

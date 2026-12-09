"""Unit tests for DavMultistatusSerializerXml - the bodies are compared to the expected XML."""

from http import HTTPStatus
from xml.etree.ElementTree import fromstring

from app.manager.dav.protocol.model.DavComponentSet import DavComponentSet
from app.manager.dav.protocol.model.DavExpandedHrefs import DavExpandedHrefs
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavMultistatus import DavMultistatus
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavReportSet import DavReportSet
from app.manager.dav.protocol.model.DavResourceType import DavResourceType
from app.manager.dav.protocol.model.DavScheduleTransp import DavScheduleTransp
from app.manager.dav.protocol.model.DavSupportedPrivilege import DavSupportedPrivilege
from app.manager.dav.protocol.model.DavSupportedPrivilegeSet import DavSupportedPrivilegeSet
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.model.enums.DavComponent import DavComponent
from app.manager.dav.protocol.serializer.DavMultistatusSerializerXml import DavMultistatusSerializerXml

DECLARATION = b"<?xml version='1.0' encoding='utf-8'?>\n"
CALENDAR_HOME_SET = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-home-set")

_serializer = DavMultistatusSerializerXml()


def _serialize(*responses):
    return _serializer.serialize(DavMultistatus(responses=responses))


# ========== Tests for serialize ==========


def test_found_and_missing_properties():
    body = _serialize(
        DavPropResponse(
            href=DavHref(path="/dav/alice@example.org/"),
            found={
                DavName(namespace="DAV:", name="displayname"): DavText(value="Alice"),
                DavName(namespace="DAV:", name="resourcetype"): DavResourceType(
                    types=(DavName(namespace="DAV:", name="collection"),)
                ),
                CALENDAR_HOME_SET: DavHrefs(hrefs=(DavHref(path="/dav/alice@example.org/Calendar/"),)),
            },
            missing=(DavName(namespace="DAV:", name="getetag"),),
        )
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><D:response>'
        b"<D:href>/dav/alice@example.org/</D:href>"
        b"<D:propstat><D:prop><D:displayname>Alice</D:displayname>"
        b"<D:resourcetype><D:collection /></D:resourcetype>"
        b"<C:calendar-home-set><D:href>/dav/alice@example.org/Calendar/</D:href></C:calendar-home-set>"
        b"</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>"
        b"<D:propstat><D:prop><D:getetag /></D:prop><D:status>HTTP/1.1 404 Not Found</D:status></D:propstat>"
        b"</D:response></D:multistatus>"
    )


def test_one_response_per_resource():
    body = _serialize(
        DavPropResponse(href=DavHref(path="/dav/")),
        DavPropResponse(
            href=DavHref(path="/dav/alice@example.org/"),
            found={DavName(namespace="DAV:", name="displayname"): DavText(value="Alice")},
        ),
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:D="DAV:">'
        b"<D:response><D:href>/dav/</D:href>"
        b"<D:propstat><D:prop /><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
        b"<D:response><D:href>/dav/alice@example.org/</D:href>"
        b"<D:propstat><D:prop><D:displayname>Alice</D:displayname></D:prop>"
        b"<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
        b"</D:multistatus>"
    )


def test_missing_properties_only():
    body = _serialize(
        DavPropResponse(
            href=DavHref(path="/dav/alice@example.org/"), missing=(DavName(namespace="DAV:", name="getetag"),)
        )
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:D="DAV:"><D:response>'
        b"<D:href>/dav/alice@example.org/</D:href>"
        b"<D:propstat><D:prop><D:getetag /></D:prop><D:status>HTTP/1.1 404 Not Found</D:status></D:propstat>"
        b"</D:response></D:multistatus>"
    )


def test_forbidden_characters_removed():
    body = _serialize(
        DavPropResponse(
            href=DavHref(path="/dav/"),
            found={DavName(namespace="DAV:", name="displayname"): DavText(value="Week\x01\x0b\ud800ly\tplan")},
        )
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:D="DAV:"><D:response><D:href>/dav/</D:href>'
        b"<D:propstat><D:prop><D:displayname>Weekly\tplan</D:displayname></D:prop>"
        b"<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>"
    )


def test_href_percent_encoded():
    path = "/dav/alice+tag@example.org/Calendar/r\u00e9union 50%/"
    body = _serialize(
        DavPropResponse(href=DavHref(path=path), found={CALENDAR_HOME_SET: DavHrefs(hrefs=(DavHref(path=path),))})
    )
    assert [href.text for href in fromstring(body).iter("{DAV:}href")] == [
        "/dav/alice+tag@example.org/Calendar/r%C3%A9union%2050%25/"
    ] * 2


def test_component_and_privilege_sets():
    body = _serialize(
        DavPropResponse(
            href=DavHref(path="/dav/"),
            found={
                DavName(
                    namespace="urn:ietf:params:xml:ns:caldav", name="supported-calendar-component-set"
                ): DavComponentSet(components=(DavComponent.VEVENT, DavComponent.VTODO)),
                DavName(namespace="DAV:", name="current-user-privilege-set"): DavPrivilegeSet(
                    privileges=(DavPrivilege(name=DavName(namespace="DAV:", name="read")),)
                ),
            },
        )
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><D:response>'
        b"<D:href>/dav/</D:href><D:propstat><D:prop>"
        b'<C:supported-calendar-component-set><C:comp name="VEVENT" /><C:comp name="VTODO" />'
        b"</C:supported-calendar-component-set>"
        b"<D:current-user-privilege-set><D:privilege><D:read /></D:privilege></D:current-user-privilege-set>"
        b"</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>"
    )


def test_report_set():
    reports = DavReportSet(
        reports=(
            DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-multiget"),
            DavName(namespace="DAV:", name="sync-collection"),
        )
    )
    body = _serialize(
        DavPropResponse(
            href=DavHref(path="/dav/"), found={DavName(namespace="DAV:", name="supported-report-set"): reports}
        )
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><D:response>'
        b"<D:href>/dav/</D:href><D:propstat><D:prop><D:supported-report-set>"
        b"<D:supported-report><D:report><C:calendar-multiget /></D:report></D:supported-report>"
        b"<D:supported-report><D:report><D:sync-collection /></D:report></D:supported-report>"
        b"</D:supported-report-set></D:prop>"
        b"<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>"
    )


def test_supported_privilege_tree():
    read_free_busy = DavSupportedPrivilege(
        privilege=DavPrivilege(name=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="read-free-busy")),
        description="Free busy",
    )
    tree = DavSupportedPrivilegeSet(
        privileges=(
            DavSupportedPrivilege(
                privilege=DavPrivilege(name=DavName(namespace="DAV:", name="all")),
                description="All",
                abstract=True,
                contained=(read_free_busy,),
            ),
        )
    )
    body = _serialize(
        DavPropResponse(
            href=DavHref(path="/dav/"), found={DavName(namespace="DAV:", name="supported-privilege-set"): tree}
        )
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><D:response>'
        b"<D:href>/dav/</D:href><D:propstat><D:prop><D:supported-privilege-set>"
        b'<D:supported-privilege><D:privilege><D:all /></D:privilege><D:abstract /><D:description xml:lang="en">All'
        b"</D:description>"
        b"<D:supported-privilege><D:privilege><C:read-free-busy /></D:privilege>"
        b'<D:description xml:lang="en">Free busy</D:description></D:supported-privilege>'
        b"</D:supported-privilege></D:supported-privilege-set>"
        b"</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>"
    )


def test_response_with_its_own_status():
    body = _serialize(
        DavPropResponse(
            href=DavHref(path="/dav/alice@example.org/Calendar/personal/k.ics"), status=HTTPStatus.NOT_FOUND
        )
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:D="DAV:"><D:response>'
        b"<D:href>/dav/alice@example.org/Calendar/personal/k.ics</D:href>"
        b"<D:status>HTTP/1.1 404 Not Found</D:status></D:response></D:multistatus>"
    )


def test_expanded_hrefs():
    home = DavPropResponse(
        href=DavHref(path="/dav/alice@example.org/Calendar/"),
        found={DavName(namespace="DAV:", name="displayname"): DavText(value="Calendar")},
    )
    unknown = DavPropResponse(href=DavHref(path="/elsewhere/"), status=HTTPStatus.NOT_FOUND)
    body = _serialize(
        DavPropResponse(
            href=DavHref(path="/dav/"), found={CALENDAR_HOME_SET: DavExpandedHrefs(responses=(home, unknown))}
        )
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><D:response>'
        b"<D:href>/dav/</D:href><D:propstat><D:prop><C:calendar-home-set>"
        b"<D:response><D:href>/dav/alice@example.org/Calendar/</D:href><D:propstat><D:prop>"
        b"<D:displayname>Calendar</D:displayname></D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat>"
        b"</D:response><D:response><D:href>/elsewhere/</D:href><D:status>HTTP/1.1 404 Not Found</D:status>"
        b"</D:response></C:calendar-home-set></D:prop>"
        b"<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>"
    )


def test_failed_properties_one_propstat_per_status():
    color = DavName(namespace="http://apple.com/ns/ical/", name="calendar-color")
    body = _serialize(
        DavPropResponse(
            href=DavHref(path="/dav/alice@example.org/Calendar/personal/"),
            failed={
                DavName(namespace="DAV:", name="displayname"): HTTPStatus.FAILED_DEPENDENCY,
                DavName(namespace="DAV:", name="getetag"): HTTPStatus.FORBIDDEN,
                color: HTTPStatus.FAILED_DEPENDENCY,
            },
        )
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:D="DAV:" xmlns:IC="http://apple.com/ns/ical/"><D:response>'
        b"<D:href>/dav/alice@example.org/Calendar/personal/</D:href>"
        b"<D:propstat><D:prop><D:displayname /><IC:calendar-color /></D:prop>"
        b"<D:status>HTTP/1.1 424 Failed Dependency</D:status></D:propstat>"
        b"<D:propstat><D:prop><D:getetag /></D:prop><D:status>HTTP/1.1 403 Forbidden</D:status></D:propstat>"
        b"</D:response></D:multistatus>"
    )


def test_schedule_transp():
    transp = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="schedule-calendar-transp")
    body = _serialize(
        DavPropResponse(href=DavHref(path="/dav/a/Calendar/personal/"), found={transp: DavScheduleTransp(opaque=True)}),
        DavPropResponse(href=DavHref(path="/dav/a/Calendar/k-work/"), found={transp: DavScheduleTransp(opaque=False)}),
    )
    assert body == (
        DECLARATION + b'<D:multistatus xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:">'
        b"<D:response><D:href>/dav/a/Calendar/personal/</D:href><D:propstat><D:prop>"
        b"<C:schedule-calendar-transp><C:opaque /></C:schedule-calendar-transp>"
        b"</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
        b"<D:response><D:href>/dav/a/Calendar/k-work/</D:href><D:propstat><D:prop>"
        b"<C:schedule-calendar-transp><C:transparent /></C:schedule-calendar-transp>"
        b"</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response></D:multistatus>"
    )

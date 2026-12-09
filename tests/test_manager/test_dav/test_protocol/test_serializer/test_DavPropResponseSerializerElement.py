"""Unit tests for DavPropResponseSerializerElement - the response of one resource, as an element. The values of
the properties are checked by the tests of DavMultistatusSerializerXml."""

from http import HTTPStatus
from xml.etree.ElementTree import tostring

from app.manager.dav.protocol.model.DavExpandedHrefs import DavExpandedHrefs
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.model.DavText import DavText
from app.manager.dav.protocol.serializer.DavPropResponseSerializerElement import DavPropResponseSerializerElement

_serializer = DavPropResponseSerializerElement()


# ========== Tests for serialize ==========


def test_found_and_missing_properties():
    response = DavPropResponse(
        href=DavHref(path="/dav/a/"),
        found={DavName(namespace="DAV:", name="displayname"): DavText(value="Alice")},
        missing=(DavName(namespace="DAV:", name="getetag"),),
    )
    assert tostring(_serializer.serialize(response)) == (
        b'<D:response xmlns:D="DAV:"><D:href>/dav/a/</D:href>'
        b"<D:propstat><D:prop><D:displayname>Alice</D:displayname></D:prop>"
        b"<D:status>HTTP/1.1 200 OK</D:status></D:propstat>"
        b"<D:propstat><D:prop><D:getetag /></D:prop><D:status>HTTP/1.1 404 Not Found</D:status></D:propstat>"
        b"</D:response>"
    )


def test_expanded_hrefs_nested_responses():
    unknown = DavPropResponse(href=DavHref(path="/elsewhere/"), status=HTTPStatus.NOT_FOUND)
    response = DavPropResponse(
        href=DavHref(path="/dav/"),
        found={DavName(namespace="DAV:", name="owner"): DavExpandedHrefs(responses=(unknown,))},
    )
    assert tostring(_serializer.serialize(response)) == (
        b'<D:response xmlns:D="DAV:"><D:href>/dav/</D:href><D:propstat><D:prop><D:owner>'
        b"<D:response><D:href>/elsewhere/</D:href><D:status>HTTP/1.1 404 Not Found</D:status></D:response>"
        b"</D:owner></D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
    )

"""Unit tests for DavMkcolResponseSerializerXml."""

from http import HTTPStatus

from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPropResponse import DavPropResponse
from app.manager.dav.protocol.serializer.DavMkcolResponseSerializerXml import DavMkcolResponseSerializerXml

DISPLAYNAME = DavName(namespace="DAV:", name="displayname")
COLOR = DavName(namespace="http://apple.com/ns/ical/", name="calendar-color")


def test_serialize():
    body = (
        DavMkcolResponseSerializerXml()
        .serialize(
            DavPropResponse(
                href=DavHref(path="/dav/alice/Contacts/new/"),
                failed={DISPLAYNAME: HTTPStatus.FAILED_DEPENDENCY, COLOR: HTTPStatus.FORBIDDEN},
            )
        )
        .decode()
    )
    assert body.startswith("<?xml version='1.0' encoding='utf-8'?>\n<D:mkcol-response xmlns:D=\"DAV:\"")
    assert "<D:href>" not in body
    assert "<D:prop><D:displayname /></D:prop><D:status>HTTP/1.1 424 Failed Dependency</D:status>" in body
    assert "<D:status>HTTP/1.1 403 Forbidden</D:status>" in body

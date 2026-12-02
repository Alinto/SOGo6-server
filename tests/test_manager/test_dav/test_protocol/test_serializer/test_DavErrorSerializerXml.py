"""Unit tests for DavErrorSerializerXml - the body is compared to the expected XML."""

from app.manager.dav.protocol.model.DavError import DavError
from app.manager.dav.protocol.model.DavRefusedFilter import DavRefusedFilter
from app.manager.dav.protocol.serializer.DavErrorSerializerXml import DavErrorSerializerXml

DECLARATION = b"<?xml version='1.0' encoding='utf-8'?>\n"

# ========== Tests for serialize ==========


def test_condition_in_error():
    body = DavErrorSerializerXml().serialize(DavError(condition="{DAV:}propfind-finite-depth"))
    assert body == DECLARATION + b'<D:error xmlns:D="DAV:"><D:propfind-finite-depth /></D:error>'


def test_refused_filter_in_condition():
    refused_filter = DavRefusedFilter(element="{urn:ietf:params:xml:ns:caldav}prop-filter", name='X-"A&B"')
    error = DavError(condition="{urn:ietf:params:xml:ns:caldav}supported-filter", refused_filter=refused_filter)
    assert DavErrorSerializerXml().serialize(error) == DECLARATION + (
        b'<D:error xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><C:supported-filter>'
        b'<C:prop-filter name="X-&quot;A&amp;B&quot;" /></C:supported-filter></D:error>'
    )


def test_privilege_lacking_in_condition():
    error = DavError(condition="{DAV:}need-privileges", href="/dav/alice@example.org/a b/", privilege="{DAV:}write-acl")
    assert DavErrorSerializerXml().serialize(error) == DECLARATION + (
        b'<D:error xmlns:D="DAV:"><D:need-privileges><D:resource><D:href>/dav/alice@example.org/a%20b/</D:href>'
        b"<D:privilege><D:write-acl /></D:privilege></D:resource></D:need-privileges></D:error>"
    )

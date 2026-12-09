"""Unit tests for DavErrorSerializerXml - the body is compared to the expected XML."""

from app.manager.dav.protocol.model.DavError import DavError
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavRefusedFilter import DavRefusedFilter
from app.manager.dav.protocol.serializer.DavErrorSerializerXml import DavErrorSerializerXml

DECLARATION = b"<?xml version='1.0' encoding='utf-8'?>\n"

# ========== Tests for serialize ==========


def test_condition_in_error():
    body = DavErrorSerializerXml().serialize(
        DavError(condition=DavName(namespace="DAV:", name="propfind-finite-depth"))
    )
    assert body == DECLARATION + b'<D:error xmlns:D="DAV:"><D:propfind-finite-depth /></D:error>'


def test_refused_filter_in_condition():
    refused_filter = DavRefusedFilter(
        element=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="prop-filter"), name='X-"A&B"'
    )
    error = DavError(
        condition=DavName(namespace="urn:ietf:params:xml:ns:caldav", name="supported-filter"),
        refused_filter=refused_filter,
    )
    assert DavErrorSerializerXml().serialize(error) == DECLARATION + (
        b'<D:error xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><C:supported-filter>'
        b'<C:prop-filter name="X-&quot;A&amp;B&quot;" /></C:supported-filter></D:error>'
    )


def test_privilege_lacking_in_condition():
    error = DavError(
        condition=DavName(namespace="DAV:", name="need-privileges"),
        href=DavHref(path="/dav/alice@example.org/a b/"),
        privilege=DavPrivilege(name=DavName(namespace="DAV:", name="write-acl")),
    )
    assert DavErrorSerializerXml().serialize(error) == DECLARATION + (
        b'<D:error xmlns:D="DAV:"><D:need-privileges><D:resource><D:href>/dav/alice@example.org/a%20b/</D:href>'
        b"<D:privilege><D:write-acl /></D:privilege></D:resource></D:need-privileges></D:error>"
    )

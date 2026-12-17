"""Unit tests for DavHrefsDeserializerElement."""

from xml.etree.ElementTree import fromstring

import pytest

from app.manager.dav.protocol.DavProtocolConst import DAV_MAX_HREFS
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.serializer.DavHrefsDeserializerElement import DavHrefsDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException


def _deserialize(hrefs):
    return DavHrefsDeserializerElement().deserialize(fromstring(f'<D:multiget xmlns:D="DAV:">{hrefs}</D:multiget>'))


# ========== Tests for deserialize ==========


def test_hrefs_in_their_order():
    assert _deserialize("<D:href>/b.ics</D:href><D:prop/><D:href>/a.ics</D:href>") == DavHrefs(
        hrefs=(DavHref(path="/b.ics"), DavHref(path="/a.ics"))
    )


def test_href_answered_once():
    """A path named twice, percent-encoded or not, is kept once at its first href (RFC 4918 section 14.24): each one
    is answered with the whole resource."""
    hrefs = (
        "<D:href>/dav/a%40example.org/k-1.ics</D:href><D:href>/b.ics</D:href>"
        "<D:href>/dav/a@example.org/k-1.ics</D:href>"
    )
    assert _deserialize(hrefs).hrefs == (DavHref(path="/dav/a@example.org/k-1.ics"), DavHref(path="/b.ics"))


def test_no_href():
    assert _deserialize("<D:prop/>") == DavHrefs(hrefs=())


def test_too_many_hrefs_refused():
    with pytest.raises(RequestException) as exc_info:
        _deserialize("".join(f"<D:href>/k-{index}.ics</D:href>" for index in range(DAV_MAX_HREFS + 1)))
    assert exc_info.value.error is err.ERROR_DAV_REQUEST_TOO_LARGE

"""Unit tests for DavHrefDeserializerElement - the path of an href, percent-decoded."""

from xml.etree.ElementTree import Element

import pytest

from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.serializer.DavHrefDeserializerElement import DavHrefDeserializerElement
from app.utils import errors as err
from app.utils.exceptions import RequestException


def _href(text):
    element = Element("{DAV:}href")
    element.text = text
    return element


# ========== Tests for deserialize ==========


@pytest.mark.parametrize(
    "text, path",
    [
        (" /dav/alice%40example.org/k%202.ics ", "/dav/alice@example.org/k 2.ics"),
        ("https://dav.example.org/SOGo/dav/alice@example.org/k.ics", "/SOGo/dav/alice@example.org/k.ics"),
    ],
)
def test_path_decoded(text, path):
    assert DavHrefDeserializerElement().deserialize(_href(text)) == DavHref(path=path)


def test_not_a_uri():
    with pytest.raises(RequestException) as ex:
        DavHrefDeserializerElement().deserialize(_href("http://[::1/k.ics"))
    assert ex.value.error == err.ERROR_DAV_XML_INVALID

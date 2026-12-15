"""Unit tests for SafeXml."""

import pytest

from app.utils.xml.SafeXml import SafeXml


def test_parse():
    assert SafeXml.parse(b"<a xmlns='urn:x'><b>text</b></a>").tag == "{urn:x}a"


@pytest.mark.parametrize(
    "body",
    [
        b"<?xml version='1.0'?><!DOCTYPE a [<!ENTITY e 'x'>]><a>&e;</a>",
        b"<a><b></a>",
        b"",
        b"<?xml version='1.0' encoding='unknown-charset'?><a/>",
    ],
)
def test_refused(body):
    with pytest.raises(ValueError):
        SafeXml.parse(body)

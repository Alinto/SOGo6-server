"""Unit tests for the vCard 3.0 serializer and deserializers of Apple Contacts."""
from datetime import date

from app.module.contact.model.CardContact import CardContact
from app.module.contact.model.CardImpp import CardImpp
from app.module.contact.model.enums.CardKind import CardKind
from app.module.contact.serializer.AddressBookContentDeserializerVcardApple import (
    AddressBookContentDeserializerVcardApple,
)
from app.module.contact.serializer.CardContactDeserializerVcard3 import CardContactDeserializerVcard3
from app.module.contact.serializer.CardContactDeserializerVcard3Apple import CardContactDeserializerVcard3Apple
from app.module.contact.serializer.CardContactSerializerVcard3 import CardContactSerializerVcard3
from app.module.contact.serializer.CardContactSerializerVcard3Apple import CardContactSerializerVcard3Apple

_CARD = (
    "BEGIN:VCARD\r\nVERSION:3.0\r\nPRODID:-//Apple Inc.//iOS 18.0//EN\r\nN:Doe;John;;;\r\nFN:John Doe\r\n"
    "BDAY;X-APPLE-OMIT-YEAR=1604:1604-03-15\r\n"
    "item1.IMPP;X-SERVICE-TYPE=Skype;type=HOME;type=pref:skype:johndoe\r\nitem1.X-ABLabel:_$!<Other>!$_\r\n"
    "UID:u-123\r\nEND:VCARD\r\n"
)


def _lines(text):
    return {line for line in text.replace("\r\n ", "").split("\r\n") if line}


def test_birthday_without_year_read():
    contact = CardContactDeserializerVcard3Apple().deserialize(_CARD)
    assert (contact.birthday, contact.birthday_yearless) == (None, "--03-15")


def test_birthday_with_a_year_read_as_written():
    contact = CardContactDeserializerVcard3Apple().deserialize(
        "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:A\r\nBDAY;X-APPLE-OMIT-YEAR=1604:1985-04-12\r\nEND:VCARD\r\n"
    )
    assert (contact.birthday, contact.birthday_yearless) == (date(1985, 4, 12), None)


def test_birthday_without_year_written_in_1604():
    written = CardContactSerializerVcard3Apple().serialize(CardContact(display_name="A", birthday_yearless="--02-29"))
    assert "BDAY;X-APPLE-OMIT-YEAR=1604:1604-02-29" in _lines(written)
    dated = CardContactSerializerVcard3Apple().serialize(CardContact(display_name="A", birthday=date(1985, 4, 12)))
    assert "BDAY:1985-04-12" in _lines(dated)


def test_messaging_service_read_and_written():
    contact = CardContactDeserializerVcard3Apple().deserialize(_CARD)
    assert contact.impp == [CardImpp(uri="skype:johndoe", type="HOME", pref=1, group="item1", service="Skype")]
    written = CardContactSerializerVcard3Apple().serialize(contact)
    assert "item1.IMPP;X-SERVICE-TYPE=Skype;TYPE=HOME,PREF:skype:johndoe" in _lines(written)
    assert CardContactDeserializerVcard3Apple().deserialize(written).impp == contact.impp


def test_other_clients_keep_their_reading():
    """A client of the RFCs reads a date without year, and no messaging service."""
    contact = CardContactDeserializerVcard3().deserialize(_CARD)
    assert (contact.birthday, contact.impp[0].service) == (date(1604, 3, 15), None)
    written = CardContactSerializerVcard3().serialize(CardContactDeserializerVcard3Apple().deserialize(_CARD))
    assert {"BDAY:--03-15", "item1.IMPP;TYPE=HOME,PREF:skype:johndoe"} <= _lines(written)


def test_vcf_of_apple_read_with_its_dates():
    content = AddressBookContentDeserializerVcardApple().deserialize(_CARD)
    assert content.contacts[0].birthday_yearless == "--03-15"


def test_company_read_and_written():
    """Apple Contacts marks a company with X-ABShowAs:COMPANY, vCard 3.0 having no KIND: read as the KIND org, it is
    written back, and a company edited on an iPhone stays one."""
    contact = CardContactDeserializerVcard3Apple().deserialize(
        "BEGIN:VCARD\r\nVERSION:3.0\r\nN:;;;;\r\nFN:Acme\r\nORG:Acme;\r\nX-ABShowAs:COMPANY\r\nEND:VCARD\r\n"
    )
    assert (contact.kind, contact.extra_properties) == (CardKind.ORG, {})
    assert "X-ABShowAs:COMPANY" in _lines(CardContactSerializerVcard3Apple().serialize(contact))
    person = CardContactSerializerVcard3Apple().serialize(CardContact(display_name="A"))
    assert "X-ABShowAs:COMPANY" not in _lines(person)

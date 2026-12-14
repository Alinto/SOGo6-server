"""Unit tests for CardContactSerializerDict."""
from datetime import date

from app.module.contact.model.CardAddress import CardAddress
from app.module.contact.model.CardContact import CardContact
from app.module.contact.model.CardEmail import CardEmail
from app.module.contact.model.CardImpp import CardImpp
from app.module.contact.model.CardPhone import CardPhone
from app.module.contact.model.enums.CardKind import CardKind
from app.module.contact.serializer.CardContactDeserializerDict import CardContactDeserializerDict
from app.module.contact.serializer.CardContactSerializerDict import CardContactSerializerDict

_serializer = CardContactSerializerDict()


def test_serialize_scalar_fields():
    contact = CardContact(key="k1", uid="u1", display_name="John Doe", first_name="John",
                          last_name="Doe", organization="Tech Corp", job_title="Engineer", kind=CardKind.INDIVIDUAL)
    result = _serializer.serialize(contact)
    assert result["key"] == "k1"
    assert result["display_name"] == "John Doe"
    assert result["job_title"] == "Engineer"
    assert result["kind"] == "individual"


def test_serialize_typed_subobjects():
    contact = CardContact(
        display_name="John",
        emails=[CardEmail(value="john@x.com", types=["work"], pref=1)],
        phones=[CardPhone(number="+33123", types=["cell"])],
        addresses=[CardAddress(street="1 Main St", locality="Paris", country="FR", types=["home"])],
    )
    result = _serializer.serialize(contact)
    assert result["emails"] == [{"value": "john@x.com", "types": ["work"], "pref": 1}]
    assert result["phones"][0]["number"] == "+33123"
    assert result["addresses"][0]["locality"] == "Paris"


def test_serialize_dates_as_iso():
    contact = CardContact(display_name="John", birthday=date(1990, 4, 15), anniversary=date(2020, 1, 1))
    result = _serializer.serialize(contact)
    assert result["birthday"] == "1990-04-15"
    assert result["anniversary"] == "2020-01-01"


def test_serialize_yearless_date_in_single_key():
    contact = CardContact(display_name="John", birthday_yearless="--04-15")
    assert _serializer.serialize(contact)["birthday"] == "--04-15"  # year-less merged into one key


def test_serialize_none_dates():
    result = _serializer.serialize(CardContact(display_name="John"))
    assert result["birthday"] is None
    assert result["anniversary"] is None


def test_group_of_an_email_stored_only_when_set():
    from_dict = CardContactDeserializerDict()
    to_dict = CardContactSerializerDict()
    grouped = CardContact(display_name="A", emails=[CardEmail(value="a@b.c", group="item1"), CardEmail(value="d@e.f")])
    emails = to_dict.serialize(grouped)["emails"]
    assert ("group" in emails[0], "group" in emails[1]) == (True, False)
    assert from_dict.deserialize(to_dict.serialize(grouped)).emails == grouped.emails


def test_messaging_address_stored_with_its_parameters_only_when_set():
    from_dict = CardContactDeserializerDict()
    to_dict = CardContactSerializerDict()
    contact = CardContact(
        display_name="A",
        impp=[CardImpp(uri="skype:a", type="home", pref=1, group="item1", service="Skype"), CardImpp(uri="xmpp:a@b.c")],
    )
    impp = to_dict.serialize(contact)["impp"]
    assert impp[1] == {"uri": "xmpp:a@b.c", "type": None}
    assert from_dict.deserialize(to_dict.serialize(contact)).impp == contact.impp

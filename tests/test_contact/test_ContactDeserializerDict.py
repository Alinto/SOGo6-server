"""Unit tests for CardContactDeserializerDict."""
from datetime import date

from app.module.contact.model.CardContact import CardContact
from app.module.contact.model.CardEmail import CardEmail
from app.module.contact.model.CardImpp import CardImpp
from app.module.contact.model.CardPhone import CardPhone
from app.module.contact.model.CardUrl import CardUrl
from app.module.contact.model.enums.CardKind import CardKind
from app.module.contact.serializer.CardContactDeserializerDict import CardContactDeserializerDict
from app.module.contact.serializer.CardContactSerializerDict import CardContactSerializerDict

_deserializer = CardContactDeserializerDict()
_serializer = CardContactSerializerDict()


def test_deserialize_minimal():
    contact = _deserializer.deserialize({"display_name": "Alice"})
    assert contact.display_name == "Alice"
    assert contact.version == "4.0"
    assert contact.kind == CardKind.INDIVIDUAL
    assert contact.emails == []


def test_deserialize_unknown_kind_falls_back_to_individual():
    contact = _deserializer.deserialize({"display_name": "X", "kind": "bogus"})
    assert contact.kind == CardKind.INDIVIDUAL


def test_deserialize_parses_date():
    contact = _deserializer.deserialize({"display_name": "X", "birthday": "1990-04-15"})
    assert contact.birthday == date(1990, 4, 15)
    assert contact.birthday_yearless is None


def test_deserialize_yearless_date_routes_to_yearless():
    contact = _deserializer.deserialize({"display_name": "X", "birthday": "--04-15"})
    assert contact.birthday is None and contact.birthday_yearless == "--04-15"


def test_patch_date_clears_the_counterpart_field():
    origin = CardContact(display_name="X", birthday=date(1990, 4, 15))
    merged = _deserializer.deserialize_with_update(origin, {"birthday": "--04-15"})  # full -> year-less
    assert merged.birthday is None and merged.birthday_yearless == "--04-15"
    back = _deserializer.deserialize_with_update(merged, {"birthday": "2001-02-03"})  # year-less -> full
    assert back.birthday == date(2001, 2, 3) and back.birthday_yearless is None


def test_deserialize_parses_typed_email():
    contact = _deserializer.deserialize({"display_name": "X", "emails": [{"value": "a@b.com", "types": ["work"], "pref": 1}]})
    assert contact.emails == [CardEmail(value="a@b.com", types=["work"], pref=1)]


def test_update_patches_only_present_fields():
    origin = CardContact(uid="u1", key="k1", display_name="John", note="old", organization="ACME")
    merged = _deserializer.deserialize_with_update(origin, {"note": "new"})
    assert merged.note == "new"
    assert merged.display_name == "John"
    assert merged.organization == "ACME"
    assert origin.note == "old"  # origin untouched


def test_update_parses_typed_field():
    origin = CardContact(uid="u1", display_name="John")
    merged = _deserializer.deserialize_with_update(origin, {"emails": [{"value": "a@b.com", "types": ["work"]}]})
    assert merged.emails == [CardEmail(value="a@b.com", types=["work"])]


def test_update_skips_immutable_and_unknown_fields():
    origin = CardContact(uid="u1", key="k1", addressbook_key="ab1", display_name="John")
    merged = _deserializer.deserialize_with_update(origin, {"uid": "hacked", "key": "hacked", "bogus": 1, "note": "n"})
    assert merged.uid == "u1"
    assert merged.key == "k1"
    assert merged.addressbook_key == "ab1"
    assert merged.note == "n"


def test_update_with_card_contact_returns_it_directly():
    origin = CardContact(uid="u1", display_name="John")
    replacement = CardContact(uid="u2", display_name="Jane")
    assert _deserializer.deserialize_with_update(origin, replacement) is replacement


def test_blob_round_trip_preserves_content():
    original = CardContact(
        uid="u1", display_name="John Doe", first_name="John", last_name="Doe",
        organization="Tech Corp", job_title="Engineer", kind=CardKind.ORG,
        emails=[CardEmail(value="john@x.com", types=["work"])],
        categories=["friend"], birthday=date(1990, 4, 15), note="hello",
    )
    restored = _deserializer.deserialize(_serializer.serialize(original))
    assert restored.display_name == original.display_name
    assert restored.organization == original.organization
    assert restored.job_title == original.job_title
    assert restored.kind == original.kind
    assert restored.emails == original.emails
    assert restored.categories == original.categories
    assert restored.birthday == original.birthday
    assert restored.note == original.note


def test_update_keeps_the_group_of_an_entry_sent_back_unchanged():
    """The API never serves the group a DAV client gave an entry (item1.X-ABLabel of Apple): an entry sent back as read
    keeps it, a new or changed one has none."""
    origin = CardContact(
        display_name="John",
        emails=[CardEmail(value="a@b.c", group="item1"), CardEmail(value="x@y.z", group="item2")],
        phones=[CardPhone(number="+331", group="item3")],
        urls=[CardUrl(value="https://a.b", group="item4")],
    )
    merged = _deserializer.deserialize_with_update(origin, {
        "emails": [{"value": "a@b.c", "types": [], "pref": None}, {"value": "new@n.n"}],
        "phones": [{"number": "+332"}],
        "urls": [{"value": "https://a.b", "type": None}],
    })
    assert (
        [email.group for email in merged.emails],
        [phone.group for phone in merged.phones],
        [url.group for url in merged.urls],
    ) == (["item1", None], [None], ["item4"])


def test_update_keeps_the_parameters_of_a_messaging_address_sent_back_unchanged():
    """The API serves a messaging address without the group, the preference and the service of Apple Contacts."""
    origin = CardContact(
        display_name="John", impp=[CardImpp(uri="skype:j", type="home", pref=1, group="item1", service="Skype")]
    )
    merged = _deserializer.deserialize_with_update(
        origin, {"impp": [{"uri": "skype:j", "type": "home"}, {"uri": "xmpp:j@x.y", "type": None}]}
    )
    assert merged.impp == [origin.impp[0], CardImpp(uri="xmpp:j@x.y")]

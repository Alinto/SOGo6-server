"""Unit tests for the multi-card vCard deserializer and the distribution-list vCard serializers."""
from app.module.contact.model.CardContact import CardContact
from app.module.contact.model.CardList import CardList
from app.module.contact.serializer.CardListDeserializerVcard import CardListDeserializerVcard
from app.module.contact.serializer.CardListSerializerVcard3 import CardListSerializerVcard3
from app.module.contact.serializer.CardListSerializerVcard4 import CardListSerializerVcard4
from app.module.contact.serializer.CardContactsDeserializerVcard import CardContactsDeserializerVcard


# ========== multi-card .vcf ==========

def test_contacts_deserializer_skips_group_cards():
    doc = ("BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Alice\r\nEND:VCARD\r\n"
           "BEGIN:VCARD\r\nVERSION:4.0\r\nKIND:group\r\nFN:Team\r\nEND:VCARD\r\n")
    back = CardContactsDeserializerVcard().deserialize(doc)
    assert [c.display_name for c in back] == ["Alice"]  # the group card is not a contact


# ========== distribution list (KIND:group) ==========

def _list():
    return CardList(name="Project Team", uid="list-1", description="The team",
                    member_contacts=[CardContact(uid="m1"), CardContact(uid="m2")])


def test_list_serialize_vcard4():
    text = CardListSerializerVcard4().serialize(_list())
    assert "KIND:group" in text
    assert "FN:Project Team" in text
    assert "MEMBER:urn:uuid:m1" in text and "MEMBER:urn:uuid:m2" in text


def test_list_serialize_vcard3_uses_addressbookserver():
    text = CardListSerializerVcard3().serialize(_list())
    assert "X-ADDRESSBOOKSERVER-KIND:group" in text
    assert "X-ADDRESSBOOKSERVER-MEMBER:urn:uuid:m1" in text
    assert "\r\nKIND:group" not in text  # no bare 4.0 KIND line (only the X-ADDRESSBOOKSERVER- one)


def test_list_round_trip_members_as_uid_refs():
    text = CardListSerializerVcard4().serialize(_list())
    back = CardListDeserializerVcard().deserialize(text)
    assert back.name == "Project Team"
    assert back.description == "The team"
    assert back.uid == "list-1"
    assert back.members == ["m1", "m2"]  # member UIDs, resolved to keys at import time


def test_list_vcard3_names_the_group_in_n():
    """Contacts of macOS reads the name of a group in N, which a vCard 3.0 holds (RFC 2426)."""
    lines = CardListSerializerVcard3().serialize(CardList(name="Team; A", uid="list-1")).split("\r\n")
    assert ("N:Team\\; A" in lines, "FN:Team\\; A" in lines) == (True, True)
    assert not any(line.startswith("N:") for line in CardListSerializerVcard4().serialize(_list()).split("\r\n"))

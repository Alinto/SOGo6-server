from __future__ import annotations

from app.module.contact.serializer.CardListSerializerVcard import CardListSerializerVcard
from app.module.contact.format.vcard import VcardConst as vc
from app.module.contact.format.ContentLine import ContentLine
from app.module.contact.format.vcard.FormatEngineVcard import FormatEngineVcard


class CardListSerializerVcard3(CardListSerializerVcard):
    """Serialize a CardList to a vCard 3.0 group card (Apple X-ADDRESSBOOKSERVER-* convention)."""

    def version(self) -> str:
        return vc.VCARD_VERSION_3

    def _kind_line(self) -> ContentLine:
        return ContentLine(name=vc.PROP_X_ABS_KIND, value=vc.KIND_GROUP)

    def _member_line(self, member_uid: str) -> ContentLine:
        return ContentLine(name=vc.PROP_X_ABS_MEMBER, value=vc.UID_URN_PREFIX + member_uid)

    def _name_lines(self, name: str) -> list[ContentLine]:
        # 3.0 requires N as well (RFC 2426), where Contacts of macOS reads the name of a group: its name alone, as
        # Apple writes it
        return [ContentLine(name=vc.PROP_N, value=FormatEngineVcard.escape_text(name)), *super()._name_lines(name)]

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.module.contact.format.ContentLine import ContentLine
from app.module.contact.format.vcard import VcardAppleConst as apple
from app.module.contact.model.enums.CardKind import CardKind
from app.module.contact.serializer.CardContactSerializerVcard3 import CardContactSerializerVcard3

if TYPE_CHECKING:
    from app.module.contact.model.CardImpp import CardImpp


class CardContactSerializerVcard3Apple(CardContactSerializerVcard3):
    """Serialize a CardContact to the vCard 3.0 of Apple Contacts, of macOS and iOS."""

    def _date_line(self, name: str, value: str) -> ContentLine:
        """Apple Contacts reads a date without year in the year of its X-APPLE-OMIT-YEAR parameter, the one it writes
        (1604, a leap year)."""
        if not value.startswith("--"):
            return super()._date_line(name, value)
        return ContentLine(
            name=name,
            value=f"{apple.APPLE_OMITTED_YEAR}-{value[2:]}",
            params={apple.PARAM_X_APPLE_OMIT_YEAR: [apple.APPLE_OMITTED_YEAR]},
        )

    def _impp_line(self, impp: CardImpp) -> ContentLine:
        """Apple Contacts names the messaging service of an address in its X-SERVICE-TYPE parameter."""
        line: ContentLine = super()._impp_line(impp)
        if impp.service is None:
            return line
        return replace(line, params={apple.PARAM_X_SERVICE_TYPE: [impp.service], **line.params})

    def _kind_lines(self, kind: str) -> list[ContentLine]:
        """Apple Contacts shows a company by its X-ABShowAs, vCard 3.0 having no KIND."""
        if kind != CardKind.ORG.value:
            return super()._kind_lines(kind)
        return [ContentLine(name=apple.PROP_X_ABSHOWAS, value=apple.ABSHOWAS_COMPANY)]

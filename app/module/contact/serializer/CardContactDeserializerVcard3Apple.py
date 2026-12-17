from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.module.contact.format.vcard import VcardAppleConst as apple
from app.module.contact.model.enums.CardKind import CardKind
from app.module.contact.serializer.CardContactDeserializerVcard3 import CardContactDeserializerVcard3
from app.utils.datetime.DateTimeUtils import normalize_partial_date

if TYPE_CHECKING:
    from app.module.contact.format.ContentLine import ContentLine
    from app.module.contact.model.CardContact import CardContact
    from app.module.contact.model.CardImpp import CardImpp


class CardContactDeserializerVcard3Apple(CardContactDeserializerVcard3):
    """Parse a vCard 3.0 card of Apple Contacts, of macOS and iOS, into a CardContact."""

    def deserialize(self, data: str) -> CardContact:
        """Parse a card, the X-ABShowAs:COMPANY of a company read as its KIND org, vCard 3.0 having no KIND: kept among
        the unknown properties, the company would be written back as a person."""
        contact: CardContact = super().deserialize(data)
        show_as: str | None = next(
            (head for head in contact.extra_properties if head.upper() == apple.PROP_X_ABSHOWAS.upper()), None
        )
        if show_as is not None and contact.extra_properties[show_as].strip().upper() == apple.ABSHOWAS_COMPANY:
            del contact.extra_properties[show_as]
            contact.kind = CardKind.ORG
        return contact

    def _date_value(self, line: ContentLine) -> str:
        """Apple Contacts writes a date without year in the year of its X-APPLE-OMIT-YEAR parameter: read as such, it
        would be a birthday in 1604."""
        omitted_year: str | None = line.first_param(apple.PARAM_X_APPLE_OMIT_YEAR)
        canonical: str | None = normalize_partial_date(line.value)
        if omitted_year is None or canonical is None or not canonical.startswith(f"{omitted_year}-"):
            return line.value
        return "--" + canonical[len(omitted_year) + 1 :]

    def _parse_impp(self, line: ContentLine) -> CardImpp:
        """Apple Contacts names the messaging service of an address in its X-SERVICE-TYPE parameter."""
        return replace(super()._parse_impp(line), service=line.first_param(apple.PARAM_X_SERVICE_TYPE))

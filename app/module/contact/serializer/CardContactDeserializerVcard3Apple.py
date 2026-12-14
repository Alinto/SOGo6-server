from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.module.contact.format.vcard import VcardAppleConst as apple
from app.module.contact.serializer.CardContactDeserializerVcard3 import CardContactDeserializerVcard3
from app.utils.datetime.DateTimeUtils import normalize_partial_date

if TYPE_CHECKING:
    from app.module.contact.format.ContentLine import ContentLine
    from app.module.contact.model.CardImpp import CardImpp


class CardContactDeserializerVcard3Apple(CardContactDeserializerVcard3):
    """Parse a vCard 3.0 card of Apple Contacts, of macOS and iOS, into a CardContact."""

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

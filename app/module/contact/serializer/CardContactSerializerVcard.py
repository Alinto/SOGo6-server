from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING

from app.module.contact.serializer.CardContactSerializer import CardContactSerializer
from app.module.contact.format.vcard import VcardConst as vc
from app.module.contact.format.ContentLine import ContentLine
from app.module.contact.format.vcard.FormatEngineVcard import FormatEngineVcard

if TYPE_CHECKING:
    from app.module.contact.model.CardAddress import CardAddress
    from app.module.contact.model.CardContact import CardContact
    from app.module.contact.model.CardImpp import CardImpp


class CardContactSerializerVcard(CardContactSerializer[str], ABC):
    """Abstract base converting a CardContact to a vCard card (RFC 6350 / RFC 2426).

    The field mapping that is identical across versions lives here; the deltas between vCard 3.0 and
    4.0 (VERSION value, TYPE/PREF encoding, KIND, ANNIVERSARY name, GEO form) are delegated to the
    abstract hooks the concrete CardContactSerializerVcard3 / CardContactSerializerVcard4 implement.
    """

    def serialize(self, data: CardContact) -> str:
        """Render a CardContact to a complete BEGIN:VCARD ... END:VCARD block (CRLF-terminated)."""
        lines: list[ContentLine] = [
            ContentLine(name=vc.PROP_BEGIN, value=vc.VALUE_VCARD),
            ContentLine(name=vc.PROP_VERSION, value=self.version()),
        ]
        lines.extend(self._build_lines(data))
        lines.append(ContentLine(name=vc.PROP_END, value=vc.VALUE_VCARD))
        return "\r\n".join(FormatEngineVcard.emit_line(line) for line in lines) + "\r\n"

    #
    # Version-specific hooks
    #
    @abstractmethod
    def version(self) -> str:
        """The VERSION value emitted by this serializer ('3.0' or '4.0')."""

    @abstractmethod
    def _type_params(self, types: list[str], pref: int | None) -> dict[str, list[str]]:
        """Build the TYPE/PREF parameters for a typed property, in this version's encoding."""

    @abstractmethod
    def _kind_lines(self, kind: str) -> list[ContentLine]:
        """Lines expressing the contact KIND (a KIND property in 4.0, nothing in 3.0)."""

    @abstractmethod
    def _anniversary_name(self) -> str:
        """Property name used for the anniversary date (ANNIVERSARY in 4.0, X-ANNIVERSARY in 3.0)."""

    @abstractmethod
    def _geo_value(self, geo: str) -> str:
        """The GEO property value in this version's form."""

    @abstractmethod
    def _format_date(self, value: str) -> str:
        """Format a canonical BDAY / ANNIVERSARY date: basic (YYYYMMDD) in 4.0, extended in 3.0."""

    @abstractmethod
    def _format_uid(self, uid: str) -> str:
        """Render the UID value: a urn:uuid: URI in 4.0, the bare value in 3.0."""

    @abstractmethod
    def _photo_line(self, value: str) -> ContentLine:
        """Render a PHOTO: a data: URI directly in 4.0, ENCODING=b/VALUE=uri in 3.0."""

    #
    # Common mapping
    #
    def _build_lines(self, c: CardContact) -> list[ContentLine]:  # pylint: disable=too-many-branches
        """Build every property line of the card except BEGIN/VERSION/END."""
        lines: list[ContentLine] = list(self._kind_lines(c.kind.value))
        lines.append(self._text_line(vc.PROP_FN, c.display_name or ""))
        lines.append(self._structured_line(
            vc.PROP_N, [c.last_name, c.first_name, c.middle_name, c.prefix, c.suffix]))
        if c.nickname:
            lines.append(self._text_line(vc.PROP_NICKNAME, c.nickname))
        if c.organization or c.department:
            lines.append(self._structured_line(vc.PROP_ORG, [c.organization, c.department]))
        if c.job_title:
            lines.append(self._text_line(vc.PROP_TITLE, c.job_title))
        if c.role:
            lines.append(self._text_line(vc.PROP_ROLE, c.role))
        for email in c.emails:
            lines.append(replace(
                self._typed_line(vc.PROP_EMAIL, email.value, email.types, email.pref), group=email.group))
        for phone in c.phones:
            lines.append(replace(
                self._typed_line(vc.PROP_TEL, phone.number, phone.types, phone.pref), group=phone.group))
        for address in c.addresses:
            lines.append(replace(self._adr_line(address), group=address.group))
        for url in c.urls:
            lines.append(replace(
                self._typed_line(vc.PROP_URL, url.value, self._single_type(url.type), None), group=url.group))
        for impp in c.impp:
            lines.append(self._impp_line(impp))
        if c.categories:
            lines.append(ContentLine(
                name=vc.PROP_CATEGORIES,
                value=",".join(FormatEngineVcard.escape_text(category) for category in c.categories)))
        if c.note:
            lines.append(self._text_line(vc.PROP_NOTE, c.note))
        birthday: str | None = c.birthday.isoformat() if c.birthday else c.birthday_yearless
        if birthday:
            lines.append(self._date_line(vc.PROP_BDAY, birthday))
        anniversary: str | None = c.anniversary.isoformat() if c.anniversary else c.anniversary_yearless
        if anniversary:
            lines.append(self._date_line(self._anniversary_name(), anniversary))
        if c.geo:
            lines.append(ContentLine(name=vc.PROP_GEO, value=self._geo_value(c.geo)))
        if c.public_key:
            lines.append(ContentLine(name=vc.PROP_KEY, value=c.public_key))
        if c.sound:
            lines.append(ContentLine(name=vc.PROP_SOUND, value=c.sound))
        if c.timezone:
            lines.append(self._text_line(vc.PROP_TZ, c.timezone))
        for photo in c.photos:
            lines.append(self._photo_line(photo))
        if c.uid:
            lines.append(ContentLine(name=vc.PROP_UID, value=self._format_uid(c.uid)))
        if c.rev:
            lines.append(ContentLine(name=vc.PROP_REV, value=self._format_timestamp(c.rev)))
        # A property kept with its group and its parameters (see CardContactDeserializerVcard)
        for head, value in c.extra_properties.items():
            lines.append(replace(FormatEngineVcard.parse_line(f"{head}:"), value=FormatEngineVcard.escape_text(value)))
        return lines

    #
    # Line builders shared by the versions
    #
    @staticmethod
    def _text_line(name: str, value: str) -> ContentLine:
        """A TEXT-valued property: the value is escaped (RFC 6350 §3.4)."""
        return ContentLine(name=name, value=FormatEngineVcard.escape_text(value))

    @staticmethod
    def _structured_line(name: str, components: list[str | None], params: dict[str, list[str]] | None = None) -> ContentLine:
        """A structured property (N, ORG, ADR): components escaped and joined by ';'."""
        rendered: str = ";".join(FormatEngineVcard.escape_text(component or "") for component in components)
        return ContentLine(name=name, value=rendered, params=params or {})

    def _typed_line(self, name: str, value: str, types: list[str], pref: int | None) -> ContentLine:
        """A URI/addr property carrying TYPE/PREF (EMAIL, TEL, URL, IMPP): value kept verbatim."""
        return ContentLine(name=name, value=value, params=self._type_params(types, pref))

    def _impp_line(self, impp: CardImpp) -> ContentLine:
        """An IMPP property with its TYPE, its preference and its group. The subclass of a vendor whose client reads
        other parameters overrides this."""
        return replace(
            self._typed_line(vc.PROP_IMPP, impp.uri, self._single_type(impp.type), impp.pref), group=impp.group
        )

    def _date_line(self, name: str, value: str) -> ContentLine:
        """A BDAY or an ANNIVERSARY from a canonical date ("YYYY-MM-DD" or "--MM-DD", see _format_date). The subclass
        of a vendor whose client reads a date without year otherwise overrides this."""
        return ContentLine(name=name, value=self._format_date(value))

    def _adr_line(self, address: CardAddress) -> ContentLine:
        """An ADR property: 7 structured components plus TYPE/PREF parameters."""
        return self._structured_line(
            vc.PROP_ADR,
            [address.po_box, address.extended, address.street, address.locality,
             address.region, address.postal_code, address.country],
            params=self._type_params(address.types, address.pref))

    @staticmethod
    def _single_type(value: str | None) -> list[str]:
        """Wrap a single optional TYPE value into the list shape the typed-line helper expects."""
        return [value] if value else []

    @staticmethod
    def _format_timestamp(moment: datetime) -> str:
        """Format a REV timestamp as the vCard basic UTC form YYYYMMDDTHHMMSSZ."""
        return moment.strftime("%Y%m%dT%H%M%SZ")

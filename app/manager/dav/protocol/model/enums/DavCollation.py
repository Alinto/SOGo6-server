from __future__ import annotations

import unicodedata
from enum import Enum


class DavCollation(Enum):
    """
    Collations of the text matches of an address book report (RFC 6352 section 8.3): the two the RFC requires, ignoring
    the case of the letters, i;unicode-casemap being the default, and i;octet, comparing the octets.
    """

    ASCII_CASEMAP = "i;ascii-casemap"
    UNICODE_CASEMAP = "i;unicode-casemap"
    OCTET = "i;octet"

    def fold(self, text: str) -> str:
        """Return a text as the collation compares it: as is for i;octet, its ASCII letters in lower case for
        i;ascii-casemap, decomposed and case folded for i;unicode-casemap."""
        if self is DavCollation.OCTET:
            return text
        if self is DavCollation.ASCII_CASEMAP:
            return "".join(char.lower() if "A" <= char <= "Z" else char for char in text)
        return unicodedata.normalize("NFKD", text).casefold()

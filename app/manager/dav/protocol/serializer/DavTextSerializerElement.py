from __future__ import annotations

import re

from app.manager.dav.protocol.model.DavText import DavText
from app.utils.serializer.Serializer import Serializer


class DavTextSerializerElement(Serializer[DavText, str]):
    """Write a text value as the text of its property element, without the characters XML 1.0 forbids."""

    # Characters outside the Char production of XML 1.0 (section 2.2), which ElementTree writes as is
    _FORBIDDEN_CHARS: re.Pattern[str] = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")

    def serialize(self, data: DavText) -> str:
        """Return the text of the element."""
        return DavTextSerializerElement._FORBIDDEN_CHARS.sub("", data.value)

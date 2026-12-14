from __future__ import annotations

from typing import Any

from app.module.contact.model.CardImpp import CardImpp
from app.utils.serializer.Serializer import Serializer


class CardImppSerializerDict(Serializer[CardImpp, dict[str, Any]]):
    """Serializes a CardImpp (vCard IMPP) to a dict."""

    def serialize(self, data: CardImpp) -> dict[str, Any]:
        """Convert a CardImpp to its dict representation, its preference, group and service only when set."""
        impp: dict[str, Any] = {"uri": data.uri, "type": data.type}
        for key, value in (("pref", data.pref), ("group", data.group), ("service", data.service)):
            if value is not None:
                impp[key] = value
        return impp

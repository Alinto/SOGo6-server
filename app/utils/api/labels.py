"""Marshmallow field shared by the items carrying labels (event and contact CATEGORIES)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from marshmallow import ValidationError, fields


class LabelListField(fields.List):
    """List of labels (iCal / vCard CATEGORIES), normalized on load.

    Each label is trimmed, empty labels are dropped and duplicates (compared without case) are
    removed, keeping the first spelling and the order. A label longer than max_length, or more than
    max_count labels, is a validation error. The labels are free text: a built-in label is sent as
    its untranslated key (CAL_MEETING, CONTACT_FRIEND), a user label as its name; they are not
    checked against the user preferences.
    """

    def __init__(self, max_length: int, max_count: int, item_name: str, **kwargs: Any) -> None:
        """
        :param max_length: Most characters in one label.
        :param max_count: Most labels on one item.
        :param item_name: Item carrying the labels, for the error message (e.g. "An event").
        """
        super().__init__(fields.String(), **kwargs)
        self.max_length = max_length
        self.max_count = max_count
        self.item_name = item_name

    def _deserialize(self, value: Any, attr: str | None, data: Mapping[str, Any] | None,
                     **kwargs: Any) -> list[Any | None]:
        raw: list[Any | None] = super()._deserialize(value, attr, data, **kwargs)
        labels: list[Any | None] = []
        seen: set[str] = set()
        for label in (str(item).strip() for item in raw if item is not None):
            if not label:
                continue
            if len(label) > self.max_length:
                raise ValidationError(f"A label must not exceed {self.max_length} characters.")
            folded: str = label.casefold()
            if folded in seen:
                continue
            seen.add(folded)
            labels.append(label)
        if len(labels) > self.max_count:
            raise ValidationError(f"{self.item_name} must not have more than {self.max_count} labels.")
        return labels

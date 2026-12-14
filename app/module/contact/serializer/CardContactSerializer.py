from __future__ import annotations

from abc import ABC
from typing import Generic, TYPE_CHECKING, TypeVar

from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.module.contact.model.CardContact import CardContact

T = TypeVar("T")


class CardContactSerializer(Serializer["CardContact", T], ABC, Generic[T]):
    """Abstract base class for contact serializers."""

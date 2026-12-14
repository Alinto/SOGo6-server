from __future__ import annotations

from abc import ABC
from typing import Generic, TYPE_CHECKING, TypeVar

from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.module.contact.model.CardAddressBook import CardAddressBook

T = TypeVar("T")


class CardAddressBooksSerializer(Serializer["list[CardAddressBook]", T], ABC, Generic[T]):
    """Abstract base class for serializers that convert a list of address books."""

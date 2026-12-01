from __future__ import annotations

from abc import ABC
from typing import Generic, TYPE_CHECKING, TypeVar

from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.module.calendar.model.CalEvent import CalEvent

T = TypeVar("T")


class CalEventsDeserializer(Deserializer[T, "list[CalEvent]"], ABC, Generic[T]):
    """Abstract base class for deserializers that parse a string into a list of events."""

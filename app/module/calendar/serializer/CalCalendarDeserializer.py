from __future__ import annotations

from abc import ABC
from typing import Generic, TYPE_CHECKING, TypeVar

from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.module.calendar.model.CalCalendar import CalCalendar

T = TypeVar("T")


class CalCalendarDeserializer(Deserializer[T, "CalCalendar"], ABC, Generic[T]):
    """Abstract base class for deserializers that parse a source into a calendar collection."""

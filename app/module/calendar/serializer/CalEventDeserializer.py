from __future__ import annotations

from abc import ABC
from typing import Generic, TypeVar

from app.module.calendar.model.CalEvent import CalEvent
from app.utils.serializer.Deserializer import Deserializer

T = TypeVar("T")


class CalEventDeserializer(Deserializer[T, CalEvent], ABC, Generic[T]):
    """Abstract base class for calendar event deserializers."""

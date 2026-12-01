from __future__ import annotations

from abc import ABC
from typing import Generic, TYPE_CHECKING, TypeVar

from app.module.calendar.model.CalFreeBusyRequest import CalFreeBusyRequest
from app.utils.serializer.Deserializer import Deserializer

if TYPE_CHECKING:
    from app.module.calendar.model.CalFreeBusyPeriod import CalFreeBusyPeriod

T = TypeVar("T")


class CalFreeBusyRequestDeserializer(Deserializer[T, CalFreeBusyRequest], ABC, Generic[T]):
    """Abstract base class for free/busy deserializers."""

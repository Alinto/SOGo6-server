from __future__ import annotations

from abc import ABC
from typing import Generic, TYPE_CHECKING, TypeVar

from app.utils.serializer.Serializer import Serializer

if TYPE_CHECKING:
    from app.module.calendar.model.CalFreeBusyResult import CalFreeBusyResult

T = TypeVar("T")


class CalFreeBusyResultSerializer(Serializer["CalFreeBusyResult", T], ABC, Generic[T]):
    """Abstract base class for free/busy serializers."""

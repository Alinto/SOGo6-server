from __future__ import annotations
from typing import TYPE_CHECKING

from app.utils import errors as err
from app.utils.exceptions import RequestException

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavRefusedFilter import DavRefusedFilter


class DavFilterException(RequestException):
    """A report asks a filter that is not supported. ``refused`` is this filter, which the response names."""

    def __init__(self, refused: DavRefusedFilter) -> None:
        super().__init__(error=err.ERROR_DAV_FILTER_NOT_SUPPORTED)
        self.refused: DavRefusedFilter = refused

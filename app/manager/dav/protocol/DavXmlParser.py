from __future__ import annotations

from typing import TYPE_CHECKING

from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_dav
from app.utils.xml.SafeXml import SafeXml

if TYPE_CHECKING:
    from xml.etree.ElementTree import Element


class DavXmlParser:
    """Parse the XML body of a DAV request, refusing a document type declaration (see SafeXml)."""

    @staticmethod
    def parse(body: bytes) -> Element:
        """Parse a request body, refusing a document type declaration.

        :raises RequestException: ERROR_DAV_XML_INVALID for a body that is not well-formed XML, or that declares
            a document type
        """
        try:
            return SafeXml.parse(body)
        except ValueError as ex:
            logger_dav.warning("Invalid DAV XML body: %s", ex)
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex

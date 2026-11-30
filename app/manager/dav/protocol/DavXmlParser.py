from __future__ import annotations

from xml.etree.ElementTree import Element, ParseError, TreeBuilder, XMLParser

from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_dav


class _DoctypeRefusingBuilder(TreeBuilder):
    """Tree builder refusing a document type declaration, and so the entities it defines."""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        """Refuse the document type declaration."""
        raise RequestException(error=err.ERROR_DAV_XML_INVALID)


class DavXmlParser:
    """Parse the XML body of a DAV request, refusing a document type declaration."""

    # Small enough to stop early on a refused body, without slowing down the parse of a valid one
    _FEED_CHUNK_BYTES: int = 4096

    @staticmethod
    def parse(body: bytes) -> Element:
        """Parse a request body, refusing a document type declaration.

        Expat raises the refusal only once it has processed all the data it was given, entities included. The
        body is given by chunks, so that the parse stops at the end of the chunk holding the declaration: the
        expansion of the entities of that chunk is bounded by expat.

        :raises RequestException: ERROR_DAV_XML_INVALID for a body that is not well-formed XML, or that declares
            a document type
        """
        chunk: int = DavXmlParser._FEED_CHUNK_BYTES
        parser: XMLParser = XMLParser(target=_DoctypeRefusingBuilder())
        try:
            for start in range(0, len(body), chunk):
                parser.feed(body[start : start + chunk])
            root: Element = parser.close()
        except (ParseError, ValueError, LookupError) as ex:
            # ValueError and LookupError: an encoding expat does not support, or an unknown one
            logger_dav.warning("Invalid DAV XML body: %s", ex)
            raise RequestException(error=err.ERROR_DAV_XML_INVALID) from ex
        return root

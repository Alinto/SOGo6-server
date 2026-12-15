from __future__ import annotations

from xml.etree.ElementTree import Element, ParseError, TreeBuilder, XMLParser


class _DoctypeRefusingBuilder(TreeBuilder):
    """Tree builder refusing a document type declaration, and so the entities it defines."""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        """Refuse the document type declaration."""
        raise ValueError("document type declaration refused")


class SafeXml:
    """Parse an XML document received from a client, refusing a document type declaration: no entity can be
    declared, so none can expand (billion laughs) nor read a file (external entity)."""

    # Small enough to stop early on a refused body, without slowing down the parse of a valid one
    _FEED_CHUNK_BYTES: int = 4096

    @staticmethod
    def parse(body: bytes) -> Element:
        """Parse a document, refusing a document type declaration.

        Expat raises the refusal only once it has processed all the data it was given, entities included. The body is
        given by chunks, so that the parse stops at the end of the chunk holding the declaration: the expansion of the
        entities of that chunk is bounded by expat.

        :raises ValueError: for a body that is not well-formed XML, that declares a document type, or whose encoding
            expat does not support
        """
        chunk: int = SafeXml._FEED_CHUNK_BYTES
        parser: XMLParser = XMLParser(target=_DoctypeRefusingBuilder())
        try:
            for start in range(0, len(body), chunk):
                parser.feed(body[start : start + chunk])
            return parser.close()
        except (ParseError, ValueError, LookupError) as ex:
            # ValueError and LookupError: a declaration refused, or an encoding expat does not support or knows not
            raise ValueError(f"invalid XML document: {ex}") from ex

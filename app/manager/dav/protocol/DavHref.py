from __future__ import annotations

from urllib.parse import quote


class DavHref:
    """The href elements of the responses, shared by the serializers that write them."""

    @staticmethod
    def encode(path: str) -> str:
        """Percent-encode a path into a URI path (RFC 3986 section 3.3), keeping as is the characters a path
        segment allows: the "@" of the logins stays readable."""
        return quote(path, safe="/@:!$&'()*+,;=")

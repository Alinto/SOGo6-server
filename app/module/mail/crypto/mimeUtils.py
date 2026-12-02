"""
Byte-level MIME helpers for signed / encrypted mails.

A signature covers the exact bytes of a MIME entity (RFC 8551 §3.1.1, RFC 3156 §5): those bytes
must never go through a parse + re-serialization of the ``email`` package before being signed or
verified. These helpers work on raw bytes.
"""
from __future__ import annotations

import base64
import re
import secrets
from email.message import Message
from email.utils import getaddresses, parseaddr

from app.module.mail.crypto.MailCryptoProvider import CryptoError, DECRYPT_MALFORMED

_RE_EOL = re.compile(rb"\r?\n")


def to_crlf(data: bytes) -> bytes:
    """
    Convert every line ending to CRLF (canonical form of a MIME entity).

    :param data: MIME bytes
    :type data: bytes
    :return: same bytes with CRLF line endings
    :rtype: bytes
    """
    return _RE_EOL.sub(b"\r\n", data)


def split_headers_body(raw: bytes) -> tuple[bytes, bytes]:
    """
    Split an entity in headers and body (the empty line is in none of them).

    :param raw: entity bytes (CRLF)
    :type raw: bytes
    :return: (headers, body)
    :rtype: tuple[bytes, bytes]
    """
    pos = raw.find(b"\r\n\r\n")
    if pos < 0:
        return raw, b""
    return raw[:pos], raw[pos + 4:]


def split_multipart(raw: bytes, boundary: str) -> list[bytes]:
    """
    Return the exact bytes of each part of a multipart entity.

    Per RFC 2046 §5.1.1 the CRLF preceding a boundary delimiter belongs to the delimiter, not to the part.

    :param raw: the multipart entity (headers + body) in CRLF
    :type raw: bytes
    :param boundary: boundary parameter of its Content-Type
    :type boundary: str
    :raises CryptoError: malformed multipart
    :return: list of parts, each one is headers + body
    :rtype: list[bytes]
    """
    _, body = split_headers_body(raw)
    delimiter = b"--" + boundary.encode("ascii", errors="strict")
    # Make the first delimiter findable with a leading CRLF like the others
    body = b"\r\n" + body
    chunks = body.split(b"\r\n" + delimiter)
    if len(chunks) < 3:
        raise CryptoError(DECRYPT_MALFORMED, "multipart without parts")
    parts = []
    # chunks[0] is the preamble, the last one starts with "--" (close delimiter)
    for chunk in chunks[1:]:
        if chunk.startswith(b"--"):
            break
        # Skip the rest of the delimiter line (transport padding) and its CRLF
        eol = chunk.find(b"\r\n")
        if eol < 0:
            raise CryptoError(DECRYPT_MALFORMED, "malformed boundary line")
        parts.append(chunk[eol + 2:])
    else:
        raise CryptoError(DECRYPT_MALFORMED, "multipart without close delimiter")
    return parts


def build_multipart(content_type: str, params: dict[str, str], parts: list[bytes], preamble: str) -> bytes:
    """
    Build a multipart entity from raw parts, without touching their bytes.

    :param content_type: e.g. "multipart/signed"
    :type content_type: str
    :param params: Content-Type parameters (boundary is added)
    :type params: dict[str, str]
    :param parts: raw parts (headers + body, CRLF)
    :type parts: list[bytes]
    :param preamble: text shown by clients that do not understand MIME
    :type preamble: str
    :return: the multipart entity bytes
    :rtype: bytes
    """
    boundary = f"----=_sogo_{secrets.token_hex(12)}"
    params_str = "".join(f';\r\n\t{name}="{value}"' for name, value in params.items())
    head = (f"Content-Type: {content_type}{params_str};\r\n\tboundary=\"{boundary}\"\r\n"
            "MIME-Version: 1.0\r\n\r\n").encode("ascii")
    out = [head, preamble.encode("ascii"), b"\r\n"]
    for part in parts:
        out += [b"--", boundary.encode("ascii"), b"\r\n", part, b"\r\n"]
    out += [b"--", boundary.encode("ascii"), b"--\r\n"]
    return b"".join(out)


def build_leaf(headers: dict[str, str], body: bytes) -> bytes:
    """
    Build a single part entity.

    :param headers: headers, already formatted (ascii)
    :type headers: dict[str, str]
    :param body: body, already encoded (ascii, CRLF)
    :type body: bytes
    :return: the entity bytes
    :rtype: bytes
    """
    head = "".join(f"{name}: {value}\r\n" for name, value in headers.items()).encode("ascii")
    return head + b"\r\n" + body


def b64_lines(data: bytes) -> bytes:
    """
    Base64 encode with 76 chars lines and CRLF.

    :param data: binary data
    :type data: bytes
    :return: base64 text
    :rtype: bytes
    """
    encoded = base64.b64encode(data)
    return b"\r\n".join(encoded[i:i + 76] for i in range(0, len(encoded), 76)) + b"\r\n"


def normalize_email(address: str) -> str:
    """
    Normalize an email address for comparisons: lowercase, domain in punycode (IDN).

    :param address: an address, possibly with a display name
    :type address: str
    :return: normalized address, or "" if there is none
    :rtype: str
    """
    _, email_addr = parseaddr(address or "")
    email_addr = email_addr.strip().lower()
    if "@" not in email_addr:
        return email_addr
    local, domain = email_addr.rsplit("@", 1)
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        pass
    return f"{local}@{domain}"


def get_from_email(msg: Message) -> str:
    """
    :param msg: a message
    :type msg: Message
    :return: normalized From address of the message
    :rtype: str
    """
    return normalize_email(str(msg.get("From", "")))


def get_all_emails(values: list[str]) -> list[str]:
    """
    Normalize and deduplicate a list of addresses (possibly "Name <addr>").

    :param values: addresses
    :type values: list[str]
    :return: normalized addresses, in the same order, without duplicates
    :rtype: list[str]
    """
    result: list[str] = []
    for _, addr in getaddresses(values):
        norm = normalize_email(addr)
        if norm and norm not in result:
            result.append(norm)
    return result

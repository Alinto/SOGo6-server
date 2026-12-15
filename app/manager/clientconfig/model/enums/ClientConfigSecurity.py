from __future__ import annotations

from enum import Enum


class ClientConfigSecurity(Enum):
    """How a client protects its connection to a mail server: in clear, TLS from the start, or TLS negotiated by
    STARTTLS. The values are the ones of the encryption settings of the domain (SOCK_ENC_LIST)."""

    NONE = "None"
    SSL_TLS = "SSL/TLS"
    STARTTLS = "StartTLS"

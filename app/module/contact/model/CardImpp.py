from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CardImpp:
    """Instant messaging and presence URI of a contact (vCard IMPP, RFC 6350 §6.4.3)."""
    # The IM URI (e.g. "xmpp:alice@example.com", "sip:bob@example.com")
    uri: str
    # Single TYPE parameter value (e.g. "home", "work"); None when unspecified. A multi-valued TYPE
    # (RFC 6350 allows "TYPE=work,home") is not preserved here, unlike CardEmail/CardPhone/CardAddress.
    type: str | None = None
    # PREF parameter (1-100, lower is preferred); None when unspecified
    pref: int | None = None
    # Group of the property (see CardEmail.group); None outside a group
    group: str | None = None
    # Name of the messaging service, which the URI does not always tell (Skype, Jabber...), as Apple Contacts gives it;
    # None when unspecified
    service: str | None = None

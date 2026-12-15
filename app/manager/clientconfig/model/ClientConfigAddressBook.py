from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ClientConfigAddressBook:
    """Address book given its own CardDAV account, for a client syncing a single address book per account (Contacts
    of macOS): the login and the principal of the alias of the address book."""

    display_name: str
    username: str
    principal_path: str

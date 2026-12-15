from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.manager.clientconfig.model.ClientConfigAddressBook import ClientConfigAddressBook
    from app.manager.clientconfig.model.ClientConfigDav import ClientConfigDav
    from app.manager.clientconfig.model.ClientConfigMail import ClientConfigMail


@dataclass(frozen=True)
class ClientConfig:  # pylint: disable=too-many-instance-attributes
    """Configuration of the clients of a user, or of the users of a domain for a configuration discovered from an
    address: its mail account and its CalDAV and CardDAV accounts, each None when the domain does not give it.
    ``organization`` is the domain, the label of the accounts. ``address_books`` are the ones given an account of their
    own by a client syncing a single address book per account."""

    login: str
    address: str
    display_name: str
    organization: str
    mail: ClientConfigMail | None
    caldav: ClientConfigDav | None
    carddav: ClientConfigDav | None
    address_books: tuple[ClientConfigAddressBook, ...] = ()

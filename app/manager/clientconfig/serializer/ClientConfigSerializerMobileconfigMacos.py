from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from app.manager.clientconfig.serializer.ClientConfigSerializerMobileconfig import ClientConfigSerializerMobileconfig

if TYPE_CHECKING:
    from app.manager.clientconfig.model.ClientConfig import ClientConfig
    from app.manager.clientconfig.model.ClientConfigAddressBook import ClientConfigAddressBook
    from app.manager.clientconfig.model.ClientConfigDav import ClientConfigDav


class ClientConfigSerializerMobileconfigMacos(ClientConfigSerializerMobileconfig):
    """Serialize a configuration to the configuration profile of macOS, whose Contacts syncs a single address book per
    account: one CardDAV account per address book, on the alias of the login."""

    def _carddav_accounts(
        self, data: ClientConfig, carddav: ClientConfigDav
    ) -> list[tuple[ClientConfigAddressBook, str]]:
        """Return a CardDAV account per address book of the configuration, identified by its principal, the single
        account without one."""
        if not data.address_books:
            return super()._carddav_accounts(data, carddav)
        return [
            (
                address_book,
                "." + hashlib.md5(address_book.principal_path.encode("utf-8"), usedforsecurity=False).hexdigest(),
            )
            for address_book in data.address_books
        ]

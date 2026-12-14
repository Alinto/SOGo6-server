from __future__ import annotations

from typing import TYPE_CHECKING

from app.interface.contact.InterfaceDavContactApple import InterfaceDavContactApple

if TYPE_CHECKING:
    from app.manager.dav.protocol.model.DavProps import DavProps


class InterfaceDavContactMacos(InterfaceDavContactApple):
    """Address books of the user of a request of Contacts of macOS, which synchronizes a single address book per
    account: its home lists the default address book alone, as SOGo 5 listed "personal", or the address book of the
    alias of a login "<login>!<address book>", an account per address book (see InterfaceDavContact). A directory is
    listed only when the alias names it, as in the home of iOS: the account then syncs it read only, whole when its
    source allows the listing (US_AUTO_SEARCH), empty otherwise."""

    def get_all_addressbooks(self) -> dict[str, DavProps]:
        """Return the default address book, or the one of the alias of the login."""
        books: dict[str, DavProps] = super().get_all_addressbooks()
        if self._addressbook_alias is not None:
            return books
        return {name: props for name, props in books.items() if name == self._default_addressbook_name}

from __future__ import annotations

from enum import Enum


class DavClient(Enum):
    """
    Vendor of the client of a DAV request, recognized by its User-Agent: the server meets the behavior of some with
    classes of their own, which override the generic ones (CalObjectDeserializerIcalApple,
    CalObjectDeserializerIcalOutlook, InterfaceDavContactApple).
    """

    GENERIC = "generic"
    # Calendar of macOS and iOS
    APPLE = "apple"
    # Outlook with CalDav Synchronizer
    OUTLOOK = "outlook"
    # Contacts of macOS, which reads a single address book per account (see InterfaceDavContactMacos)
    APPLE_CONTACTS = "apple-contacts"
    # Thunderbird, which moves an event between two calendars by creating it in one before deleting it from the other
    THUNDERBIRD = "thunderbird"

    @staticmethod
    def from_user_agent(user_agent: str) -> DavClient:
        """Return the vendor of a client by its User-Agent, GENERIC for a client the server does not tell apart. DAVx5
        is never taken for an Apple client."""
        if "CalDavSynchronizer" in user_agent:
            return DavClient.OUTLOOK
        if "dataaccessd" in user_agent or "CalendarAgent" in user_agent:
            return DavClient.APPLE
        if "AddressBook" in user_agent:
            return DavClient.APPLE_CONTACTS
        if "Thunderbird" in user_agent:
            return DavClient.THUNDERBIRD
        return DavClient.GENERIC

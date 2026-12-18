"""Unit tests for DavClient."""
import pytest

from app.manager.dav.protocol.model.enums.DavClient import DavClient


@pytest.mark.parametrize(
    "user_agent, client",
    [
        ("macOS/27.2 (26B123) dataaccessd/1.0", DavClient.APPLE),
        ("iOS/18.4 (22E240) dataaccessd/1.0", DavClient.APPLE),
        ("Mac OS X/10.15.7 (19H2) CalendarAgent/954", DavClient.APPLE),
        ("CalDavSynchronizer/4.7", DavClient.OUTLOOK),
        ("Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Thunderbird/128.0", DavClient.THUNDERBIRD),
        # DAVx5 is never taken for an Apple client
        ("DAVx5/4.4.2-ose (dav4jvm; okhttp/4.12.0) Android/14", DavClient.GENERIC),
        ("", DavClient.GENERIC),
    ],
)
def test_from_user_agent(user_agent, client):
    assert DavClient.from_user_agent(user_agent) == client


@pytest.mark.parametrize(
    "user_agent",
    ["macOS/15.1 (24B83) AddressBookCore/2706", "Mac OS X/10.15.7 (19H2) AddressBook/2452"],
)
def test_contacts_of_macos(user_agent):
    assert DavClient.from_user_agent(user_agent) == DavClient.APPLE_CONTACTS

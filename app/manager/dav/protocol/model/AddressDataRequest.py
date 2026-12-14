from __future__ import annotations

from dataclasses import dataclass

from app.manager.dav.protocol.DavProtocolConst import CARDDAV_VCARD_MEDIA_TYPE, CARDDAV_VCARD_VERSION_DEFAULT


@dataclass(frozen=True)
class AddressDataRequest:
    """The address-data asked by a report (RFC 6352 section 10.4): the media type and the version of the vCard
    answered, vCard 3.0 by default. Its prop elements, asking some properties only, are not read: the whole address
    object is answered, which the RFC allows."""

    media_type: str = CARDDAV_VCARD_MEDIA_TYPE
    version: str = CARDDAV_VCARD_VERSION_DEFAULT

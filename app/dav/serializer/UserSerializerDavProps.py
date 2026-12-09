from app.auth.User import User
from app.manager.dav.protocol.DavProtocolConst import (
    CALDAV_CALENDAR_USER_ADDRESS_SET,
    DAV_ALTERNATE_URI_SET,
    DAV_DISPLAYNAME,
    DAV_GROUP_MEMBERSHIP,
)
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.utils.serializer.Serializer import Serializer


class UserSerializerDavProps(Serializer[User, DavProps]):
    """Convert a user into the properties of its principal, by name. The paths of the principal and of its homes
    depend on the account, not on the user only: DavPrincipalResource adds them."""

    def serialize(self, data: User) -> DavProps:
        """Return the name of the user and its addresses."""
        # The aliases too: an invitation sent to an alias is matched to the principal (RFC 6638 section 2.4.1)
        mails: list[str] = ([data.mail] if data.mail else []) + data.extra_mail
        return DavProps(
            values={
                DAV_DISPLAYNAME: DavText(value=data.cn or data.uid),
                # Required by RFC 3744 section 4, empty: no alternate URI, no group
                DAV_ALTERNATE_URI_SET: DavHrefs(hrefs=()),
                DAV_GROUP_MEMBERSHIP: DavHrefs(hrefs=()),
                CALDAV_CALENDAR_USER_ADDRESS_SET: DavHrefs(
                    hrefs=tuple(DavHref(path=f"mailto:{mail}") for mail in mails)
                ),
            }
        )

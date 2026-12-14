from app.dav.DavConst import DAV_COLLATIONS, DAV_VCARD_VERSIONS
from app.dav.DavTag import DavTag
from app.factory.share.shareContact import RIGHT_CREATE, RIGHT_EDIT, RIGHT_ERASE
from app.manager.dav.protocol.DavProtocolConst import (
    CALENDARSERVER_GETCTAG,
    CARDDAV_ADDRESSBOOK_DESCRIPTION,
    CARDDAV_MAX_RESOURCE_SIZE,
    CARDDAV_SUPPORTED_ADDRESS_DATA,
    CARDDAV_SUPPORTED_COLLATION_SET,
    DAV_BIND,
    DAV_CURRENT_USER_PRIVILEGE_SET,
    DAV_DISPLAYNAME,
    DAV_READ,
    DAV_UNBIND,
    DAV_WRITE,
    DAV_WRITE_CONTENT,
    DAV_WRITE_PROPERTIES,
)
from app.manager.dav.protocol.model.DavAddressDataTypeSet import DavAddressDataTypeSet
from app.manager.dav.protocol.model.DavCollationSet import DavCollationSet
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavPrivilege import DavPrivilege
from app.manager.dav.protocol.model.DavPrivilegeSet import DavPrivilegeSet
from app.manager.dav.protocol.model.DavPropResponse import DavPropValue
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText
from app.module.contact.ContactConst import MAX_CONTACT_VCARD_BYTES
from app.module.contact.model.CardAddressBook import CardAddressBook
from app.utils.serializer.Serializer import Serializer


class CardAddressBookSerializerDavProps(Serializer[CardAddressBook, DavProps]):
    """Convert an address book into the properties of its collection, by name. DavAddressBookResource adds the path,
    the privileges defined and the reports served."""

    # Privileges DAV:write holds (RFC 3744 section 3.12), as DavAddressBookResource defines them
    _WRITE_CONTAINED: frozenset[DavPrivilege] = frozenset(
        {DAV_WRITE_PROPERTIES, DAV_WRITE_CONTENT, DAV_BIND, DAV_UNBIND}
    )

    def serialize(self, data: CardAddressBook) -> DavProps:
        """Return the name, the change tag, the description when it has one, the vCard it reads, the collations of its
        reports, the size of its objects at most, and the privileges of the user, from its rights on the address book
        (the ones of a share, every one for its owner, read only without rights): reading, then writing the objects as
        the rights allow it. The properties are written by a user who writes the objects, on an address book the user
        owns or subscribed to, as on a calendar (see CalendarPermissionsSerializerDavProps): on one the user subscribed
        to, the name it gives the address book for itself only."""
        properties: dict[DavName, DavPropValue] = {
            DAV_DISPLAYNAME: DavText(value=data.name),
            CALENDARSERVER_GETCTAG: DavText(value=DavTag.collection_tag(data.ctag)),
        }
        if data.description:
            properties[CARDDAV_ADDRESSBOOK_DESCRIPTION] = DavText(value=data.description)
        properties[CARDDAV_SUPPORTED_ADDRESS_DATA] = DavAddressDataTypeSet(versions=DAV_VCARD_VERSIONS)
        properties[CARDDAV_SUPPORTED_COLLATION_SET] = DavCollationSet(collations=DAV_COLLATIONS)
        properties[CARDDAV_MAX_RESOURCE_SIZE] = DavText(value=str(MAX_CONTACT_VCARD_BYTES))
        rights: dict[str, bool] = data.rights or {}
        writes: list[DavPrivilege] = []
        if rights.get(RIGHT_EDIT, False):
            # An address book shared with the user and not subscribed to has subscribed False
            if data.subscribed is not False:
                writes.append(DAV_WRITE_PROPERTIES)
            writes.append(DAV_WRITE_CONTENT)
        if rights.get(RIGHT_CREATE, False):
            writes.append(DAV_BIND)
        if rights.get(RIGHT_ERASE, False):
            writes.append(DAV_UNBIND)
        privileges: list[DavPrivilege] = [DAV_READ]
        if CardAddressBookSerializerDavProps._WRITE_CONTAINED <= set(writes):
            privileges.append(DAV_WRITE)
        properties[DAV_CURRENT_USER_PRIVILEGE_SET] = DavPrivilegeSet(privileges=tuple(privileges + writes))
        return DavProps(values=properties)

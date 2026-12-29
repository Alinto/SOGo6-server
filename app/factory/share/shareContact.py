from __future__ import annotations

from typing import TYPE_CHECKING

from app.factory.share.share import Share

if TYPE_CHECKING:
    from app.factory.share.RepositoryAcl import AclEntry

# Discriminant stored in sogo6_acl.type for address book shares.
CONTACT_RESOURCE_TYPE: str = "addressbook"

# Names of the rights stored in an address book rights blob (keys of ContactShareRightsSchema).
RIGHT_VIEW: str = "can_view"
RIGHT_CREATE: str = "can_create_objects"
RIGHT_EDIT: str = "can_edit_objects"
RIGHT_ERASE: str = "can_erase_objects"

# Rights blob granted by POST /addressbooks/{key}/share (full access, per the endpoint's contract).
FULL_MODIFY_RIGHTS: dict = {
    RIGHT_VIEW: True,
    RIGHT_CREATE: True,
    RIGHT_EDIT: True,
    RIGHT_ERASE: True,
}


class ShareContact(Share):
    """Sharing for address books, backed by sogo6_acl (type='addressbook').

    The rights blob stored per (addressbook key, to_user) matches the API's
    ContactShareRightsSchema: ``{"can_view": bool, "can_create_objects": bool,
    "can_edit_objects": bool, "can_erase_objects": bool}``.

    ``rights_needed`` passed to ``check_permissions`` is the name of the right to check
    (e.g. "can_view", "can_edit_objects").
    """

    resource_type: str = CONTACT_RESOURCE_TYPE

    def has_right(self, for_user_uid: str, on_key: str, rights_needed: str) -> bool:
        """Return True if for_user_uid holds the named right on on_key, for ContactAclEngine.

        Same check as ``check_permissions``, but resolved through ``get_user_or_anyone`` so an
        "anyone" share also counts. A missing entry denies.
        """
        entry: AclEntry | None = self.get_user_or_anyone(for_user_uid, on_key)
        return entry is not None and self._rights_satisfy(entry.rights, rights_needed)

    @staticmethod
    def grants_view(rights: dict) -> bool:
        """Return True if the rights blob lets its holder see the address book (can_view).

        This is the condition to subscribe to a shared address book.
        """
        return bool(rights.get(RIGHT_VIEW, False))

    def _rights_satisfy(self, rights: dict, rights_needed: str) -> bool:
        return bool(rights.get(rights_needed, False))

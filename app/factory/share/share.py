from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from app.factory.share.RepositoryAcl import AclEntry, RepositoryAcl
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger

if TYPE_CHECKING:
    from app.factory.share.anyone_scope import AnyoneScope
    from app.manager.db.ClientSQL import ClientSQL


class Share(ABC):
    """Base class for all resource sharing (calendars, addressbooks, mail folders, ...).

    Backed by the single, decentralized ``sogo6_acl`` table (see
    ``app.config.db.tables.TABLE_ACL``): one row per ``(resource_type, key, to_user)``, storing
    that user's rights as a JSON blob whose shape is defined by each concrete subclass.

    "anyone" (``cs.ANYONE_TO_USER``, "<default>") means every user who can see the owner in the
    address book, when the owner's domain allows sharing with anyone. Checked live per owner by the
    viewer's scope (see app.factory.share.anyone_scope and set_anyone_scope), so the "anyone" entries
    are found per owner (get_shared_by), never all at once (get_shared_with lists the named ones).

    Concrete subclasses (one per shareable resource type) must:
    - set the ``resource_type`` class attribute (the discriminant stored in the "type" column)
    - implement ``_rights_satisfy`` to interpret their own rights blob
    """

    #: Discriminant stored in the "type" column of sogo6_acl - must be set by subclasses.
    resource_type: str

    def __init__(self, db: ClientSQL) -> None:
        self._repo: RepositoryAcl = RepositoryAcl(db)
        # Scope of the user of the request, set by an interface (the user sources are not reachable
        # from the modules). None: "anyone" grants nothing.
        self._anyone_scope: AnyoneScope | None = None

    def set_anyone_scope(self, scope: AnyoneScope | None) -> None:
        """
        Give the scope of the user of the request: which owners' "anyone" rows apply to them.

        :param scope: The scope, None: "anyone" grants nothing
        :type scope: AnyoneScope | None
        """
        self._anyone_scope = scope

    def _anyone_applies(self, for_user_uid: str, owner_uid: str) -> bool:
        """
        True when the "anyone" rows of owner_uid reach for_user_uid. Only the user of the scope can be answered:
        for another user nothing is known about what they can see.
        """
        scope: AnyoneScope | None = self._anyone_scope
        if scope is None:
            return False
        if scope.viewer_uid != for_user_uid:
            logger.warning("Share %s: 'anyone' asked for %s with the scope of %s, granting nothing",
                           self.resource_type, for_user_uid, scope.viewer_uid)
            return False
        return scope.applies(owner_uid)

    def get_user_or_anyone(self, for_user_uid: str, on_key: str) -> AclEntry | None:
        """Resolve the ACL entry granting for_user_uid access to on_key.

        Priority: an entry addressed specifically to for_user_uid; failing that, the "anyone"
        entry when it reaches for_user_uid (see set_anyone_scope): one check of its owner, cached.
        """
        entry: AclEntry | None = self.get_entry(for_user_uid, on_key)
        if entry is not None:
            return entry
        anyone: AclEntry | None = self._repo.find_one(self.resource_type, on_key, cs.ANYONE_TO_USER)
        if anyone is None or not self._anyone_applies(for_user_uid, anyone.owner):
            return None
        return anyone

    def get_shared_with(self, for_user_uid: str) -> list[AclEntry]:
        """Return the entries granted to for_user_uid by name, one per resource.

        The "anyone" entries are not listed: deciding which ones reach for_user_uid takes one check per owner.
        They are found per owner (get_shared_by). Resources owned by for_user_uid are left out.
        """
        return [entry for entry in self._repo.find_all_for_to_user(self.resource_type, for_user_uid)
                if entry.owner != for_user_uid]

    def get_shared_by(self, owner_uid: str, for_user_uid: str) -> list[AclEntry]:
        """Return the entries granting for_user_uid access to the resources of owner_uid, one per resource.

        owner_uid is matched exactly (the uid as the directory gives it). Its own entries win over the "anyone" ones, kept only when they
        reach for_user_uid (one check per owner, with the uid stored on the entry).
        """
        seen: set[str] = set()
        result: list[AclEntry] = []
        anyone_applies: dict[str, bool] = {}
        for entry in self._repo.find_all_of_owner_for(self.resource_type, owner_uid, for_user_uid):
            if entry.key in seen or entry.owner == for_user_uid:
                continue
            if entry.to_user == cs.ANYONE_TO_USER:
                if entry.owner not in anyone_applies:
                    anyone_applies[entry.owner] = self._anyone_applies(for_user_uid, entry.owner)
                if not anyone_applies[entry.owner]:
                    continue
            seen.add(entry.key)
            result.append(entry)
        return result

    @abstractmethod
    def _rights_satisfy(self, rights: dict, rights_needed: Any) -> bool:
        """Return True if the stored ``rights`` blob satisfies ``rights_needed``.

        ``rights_needed`` shape is defined by the subclass (e.g. a CalendarPermissionAction for
        calendars). Left abstract because each resource type has its own permission model.
        """

    def check_permissions(self, for_user: str, on_key: str, rights_needed: Any) -> bool:
        """Return True if for_user has rights_needed on the resource identified by on_key.

        A missing ACL entry (resource never shared with for_user) always denies.

        :param for_user: uid of the user whose access is being checked.
        :param on_key: opaque key of the shared resource.
        :param rights_needed: resource-specific description of the required access (see the
            concrete subclass' ``_rights_satisfy`` for its shape).
        """
        entry: AclEntry | None = self._repo.find_one(self.resource_type, on_key, for_user)
        if entry is None:
            return False
        return self._rights_satisfy(entry.rights, rights_needed)

    def get_permissions(self, on_key: str) -> list[AclEntry]:
        """Return every ACL entry (one per user) granted on the resource identified by on_key."""
        return self._repo.find_all_for_key(self.resource_type, on_key)

    def get_entry(self, for_user: str, on_key: str) -> AclEntry | None:
        """Return the single ACL entry for (for_user, on_key), or None if never shared."""
        return self._repo.find_one(self.resource_type, on_key, for_user)

    def add_permissions(self, for_user: str, on_key: str, owner: str, rights: dict) -> None:
        """Grant (or overwrite) for_user's rights on the resource identified by on_key.

        :param for_user: uid of the user receiving the rights.
        :param on_key: opaque key of the shared resource.
        :param owner: uid of the resource owner, stored alongside the entry for reverse lookups.
        :param rights: resource-specific rights blob (see the concrete subclass documentation).
        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF when for_user == owner.
        """
        if for_user == owner:
            raise RequestException(error=err.ERROR_SHARE_CANNOT_SHARE_WITH_SELF)
        self._repo.upsert(AclEntry(resource_type=self.resource_type, key=on_key, owner=owner, to_user=for_user,
                                   rights=rights))

    def update_permissions(self, for_user: str, on_key: str, rights: dict) -> None:
        """Update for_user's existing rights on the resource identified by on_key.

        :raises RequestException: ERROR_SHARE_NOT_FOUND when for_user has no existing entry
            (use add_permissions to create the first grant).
        """
        existing: AclEntry | None = self._repo.find_one(self.resource_type, on_key, for_user)
        if existing is None:
            raise RequestException(error=err.ERROR_SHARE_NOT_FOUND)
        existing.rights = rights
        self._repo.upsert(existing)

    def remove_permissions(self, for_user: str, on_key: str) -> None:
        """Revoke for_user's access to the resource identified by on_key. No-op if absent."""
        self._repo.delete(self.resource_type, on_key, for_user)

    def remove_all_permissions_for_key(self, on_key: str) -> None:
        """Revoke every user's access to the resource identified by on_key.

        Used when the shared resource itself is deleted, to clean up its sogo6_acl rows.
        """
        self._repo.delete_all_for_key(self.resource_type, on_key)

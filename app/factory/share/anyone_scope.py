"""
"anyone" in an ACL = every user who can see the owner in the address book, when the owner's domain allows
sharing with anyone.

The "anyone" rows of sogo6_acl (to_user = "<default>") are plain rows: nothing about the owner is stored.
The check is live, for one owner at a time (AnyoneScope.applies), made by the interface (it needs the user
sources and the domain settings, out of reach of the modules) and cached a few minutes. So "anyone" folders
are never listed all at once: only the ones of an owner the viewer names (GET /shared-calendars/<owner>).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class VisibilityRule:
    """
    Which users of one user source a viewer can see (the address book rule, for one viewer).
    Built by ModuleUserSource.visibility_rule; None there means the viewer sees nobody in the source.
    - unit_field set: same unit only (unit = the viewer's), the domain settings are ignored;
    - else domains_in (when not None): the user's mail domain is one of them;
    - and domains_not_in: the user's mail domain is none of them;
    - hidden_uids: never visible.
    """
    source_id: str
    unit_field: str = ""
    unit: str = ""
    domains_in: tuple[str, ...] | None = None
    domains_not_in: tuple[str, ...] = ()
    hidden_uids: tuple[str, ...] = ()


def _never(_owner_uid: str) -> bool:
    """Default of AnyoneScope.applies: "anyone" grants nothing."""
    return False


@dataclass(frozen=True)
class AnyoneScope:
    """
    Who the viewer is for the "anyone" rows: their uid, and applies(owner_uid), True when the "anyone" shares
    of owner_uid reach them. Built per request by the interface (AnyoneChecker) and given to the shares.
    """
    viewer_uid: str
    applies: Callable[[str], bool] = field(default=_never, compare=False)

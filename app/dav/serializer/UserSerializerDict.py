from __future__ import annotations

from typing import Any

from app.auth.User import User
from app.utils.serializer.Serializer import Serializer


class UserSerializerDict(Serializer[User, dict[str, Any]]):
    """Convert the account a password check found into the entry of DavLoginCache: the fields the user source fills
    (ModuleUserSource.check_login), never the password. The keys name the concepts, not the attributes of User, whose
    names come from LDAP (uid, cn), one user source among others. The contact information (extra_info), which no DAV
    request reads, is not kept."""

    def serialize(self, data: User) -> dict[str, Any]:
        """Return the account, without its password."""
        return {
            "login": data.uid,
            "is_domainless": data.is_domainless,
            "domain": data.domain,
            "source_id": data.source_id,
            "full_name": data.cn,
            "mail": data.mail,
            "aliases": list(data.extra_mail),
            "unit": data.unit,
            "login_mail_server": data.login_mail_server,
            "login_mail_outgoing": data.login_mail_outgoing,
            "login_mail_filtering": data.login_mail_filtering,
            "imap_host": data.imap_host,
            "access": {"calendar": data.access.calendar, "mail": data.access.mail, "contact": data.access.contact},
        }

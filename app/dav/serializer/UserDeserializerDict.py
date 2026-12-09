from __future__ import annotations

from typing import Any

from app.auth.User import User
from app.utils.serializer.Deserializer import Deserializer


class UserDeserializerDict(Deserializer[dict[str, Any], User]):
    """Read back an entry of DavLoginCache written by UserSerializerDict: the account authenticated by a password
    check, without the password, which the request gives again."""

    def deserialize(self, data: dict[str, Any]) -> User:
        """Return the authenticated account, its password empty."""
        user: User = User(data["login"], cn=data["full_name"], is_domainless=data["is_domainless"])
        # Set after the construction: User() takes the domain of the uid when it is given an empty one
        user.domain = data["domain"]
        user.authenticated = True
        user.source_id = data["source_id"]
        user.mail = data["mail"]
        user.extra_mail = list(data["aliases"])
        user.unit = data["unit"]
        user.login_mail_server = data["login_mail_server"]
        user.login_mail_outgoing = data["login_mail_outgoing"]
        user.login_mail_filtering = data["login_mail_filtering"]
        user.imap_host = data["imap_host"]
        user.access.calendar = data["access"]["calendar"]
        user.access.mail = data["access"]["mail"]
        user.access.contact = data["access"]["contact"]
        return user

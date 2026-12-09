"""Unit tests for UserSerializerDavProps."""

from app.auth.User import User
from app.dav.serializer.UserSerializerDavProps import UserSerializerDavProps
from app.manager.dav.protocol.model.DavHref import DavHref
from app.manager.dav.protocol.model.DavHrefs import DavHrefs
from app.manager.dav.protocol.model.DavName import DavName
from app.manager.dav.protocol.model.DavProps import DavProps
from app.manager.dav.protocol.model.DavText import DavText

CALENDAR_USER_ADDRESS_SET = DavName(namespace="urn:ietf:params:xml:ns:caldav", name="calendar-user-address-set")


def _user(mail="alice@example.org", extra_mail=None):
    user = User("alice@example.org", "secret", cn="Alice Martin")
    user.mail = mail
    user.extra_mail = extra_mail or []
    return user


# ========== Tests for serialize ==========


def test_serialize():
    assert UserSerializerDavProps().serialize(_user(extra_mail=["a.martin@example.org"])) == DavProps(
        values={
            DavName(namespace="DAV:", name="displayname"): DavText(value="Alice Martin"),
            DavName(namespace="DAV:", name="alternate-URI-set"): DavHrefs(hrefs=()),
            DavName(namespace="DAV:", name="group-membership"): DavHrefs(hrefs=()),
            CALENDAR_USER_ADDRESS_SET: DavHrefs(
                hrefs=(DavHref(path="mailto:alice@example.org"), DavHref(path="mailto:a.martin@example.org"))
            ),
        }
    )


def test_serialize_without_mail():
    assert UserSerializerDavProps().serialize(_user(mail="")).values[CALENDAR_USER_ADDRESS_SET] == DavHrefs(hrefs=())

"""
Tests of ModuleMailKeys (table sogo6_mail_keys) with an in-memory fake SQL client.
"""
from unittest.mock import MagicMock

import pytest
from cryptography.hazmat.primitives import serialization

from app.config.db.tables import COL_MK_PRIVATE_DATA, TABLE_MAIL_KEYS
from app.module.mail.crypto.ModuleMailKeys import ModuleMailKeys, PROTOCOL_PGP, PROTOCOL_SMIME
from app.utils import errors as err
from app.utils.db.Condition import AndCondition, EqualCondition, OrCondition
from app.utils.exceptions import RequestException

from tests.test_module.test_mail.crypto_fixtures import get_test_ca, pgp_armored, pgp_key


AES_KEY = "a-test-master-key-long-enough-0123456789"


class FakeSQL:
    """Minimal in-memory ClientSQL: rows are dicts, conditions are Equal / And / Or."""

    def __init__(self):
        self.rows: list[dict] = []

    def _match(self, row: dict, condition) -> bool:
        if isinstance(condition, EqualCondition):
            return row.get(condition.param_name) == condition.param_value
        if isinstance(condition, AndCondition):
            return all(self._match(row, c) for c in condition.conditions)
        if isinstance(condition, OrCondition):
            return any(self._match(row, c) for c in condition.conditions)
        raise NotImplementedError(type(condition))

    def select_from_table(self, table, columns, condition, **_kwargs):
        assert table is TABLE_MAIL_KEYS
        for row in self.rows:
            if self._match(row, condition):
                yield tuple(row.get(c.name) for c in columns)

    def insert_in_table(self, table_name, column_tuple, values_tuple):
        for values in values_tuple:
            self.rows.append(dict(zip(column_tuple, values)))
        return len(values_tuple)

    def count_row_in_table(self, table_name, condition, column_name="*"):
        return sum(1 for r in self.rows if self._match(r, condition))

    def delete_row_in_table(self, table_name, condition, expected_row=0):
        kept = [r for r in self.rows if not self._match(r, condition)]
        deleted = len(self.rows) - len(kept)
        self.rows = kept
        return deleted


def make_user(uid="alice", mail="alice@example.org", domain="example.org"):
    user = MagicMock()
    user.uid = uid
    user.mail = mail
    user.cn = uid.title()
    user.domain = domain
    user.extra_mail = []
    user.profile.main_account = {"identities": [{"mail": mail, "name": uid.title()}], "certificates": {}}
    user.profile.external_accounts = {}
    return user


def import_pgp(keys: ModuleMailKeys) -> dict:
    """Import a new OpenPGP key for the main account of the user of `keys`."""
    return keys.import_own_key("0", PROTOCOL_PGP, pgp_armored(keys.user.cn, keys.user.mail), "")


@pytest.fixture
def db():
    return FakeSQL()


def test_import_own_smime_key_and_list_without_private_part(db):
    keys = ModuleMailKeys(db, make_user(), AES_KEY)
    created = keys.import_own_key("0", PROTOCOL_SMIME, get_test_ca().p12("alice@example.org"), "secret")
    assert created["email"] == "alice@example.org"
    assert created["metadata"]["protection"] == "server"
    # Stored encrypted, never in clear
    stored = db.rows[0][COL_MK_PRIVATE_DATA.name]
    assert stored.startswith("v1:0:")
    listed = keys.list_own_keys("0")
    assert len(listed) == 1
    assert "private_data" not in listed[0] and "public_data" not in listed[0]
    assert "BEGIN" not in repr(listed)


def test_import_own_key_errors(db):
    keys = ModuleMailKeys(db, make_user(), AES_KEY)
    ca = get_test_ca()
    with pytest.raises(RequestException) as exc:
        keys.import_own_key("0", PROTOCOL_SMIME, ca.p12("bob@example.org"), "secret")
    assert exc.value.error is err.ERROR_CRYPTO_KEY_EMAIL_MISMATCH
    with pytest.raises(RequestException) as exc:
        keys.import_own_key("0", PROTOCOL_SMIME, ca.p12("alice@example.org"), "bad")
    assert exc.value.error is err.ERROR_CRYPTO_BAD_PASSWORD
    with pytest.raises(RequestException) as exc:
        keys.import_own_key("0", PROTOCOL_SMIME, ca.p12("alice@example.org", days=10, not_before_days=30), "secret")
    assert exc.value.error is err.ERROR_CRYPTO_KEY_EXPIRED
    with pytest.raises(RequestException) as exc:
        keys.import_own_key("0", PROTOCOL_SMIME, ca.p12("alice@example.org", email_protection=False), "secret")
    assert exc.value.error is err.ERROR_CRYPTO_KEY_UNSUPPORTED
    with pytest.raises(RequestException) as exc:
        keys.import_own_key("0", PROTOCOL_SMIME, b"x" * (64 * 1024 + 1), "secret")
    assert exc.value.error is err.ERROR_FILE_TOO_LARGE
    with pytest.raises(RequestException) as exc:
        keys.import_own_key("unknown-account", PROTOCOL_SMIME, ca.p12("alice@example.org"), "secret")
    assert exc.value.error is err.ERROR_EXTERNAL_ACCOUNT_NOT_FOUND
    assert not db.rows


def test_duplicate_key_refused(db):
    keys = ModuleMailKeys(db, make_user(), AES_KEY)
    armored = pgp_armored("Alice", "alice@example.org")
    keys.import_own_key("0", PROTOCOL_PGP, armored, "")
    with pytest.raises(RequestException) as exc:
        keys.import_own_key("0", PROTOCOL_PGP, armored, "")
    assert exc.value.error is err.ERROR_CRYPTO_KEY_ALREADY_EXISTS


def test_one_protocol_per_account(db):
    """An account uses S/MIME or OpenPGP, never both: the other one is refused until its keys are deleted."""
    keys = ModuleMailKeys(db, make_user(), AES_KEY)
    smime = keys.import_own_key("0", PROTOCOL_SMIME, get_test_ca().p12("alice@example.org"), "secret")
    with pytest.raises(RequestException) as exc:
        import_pgp(keys)
    assert exc.value.error is err.ERROR_CRYPTO_PROTOCOL_CONFLICT
    # A second key of the same protocol is still allowed
    keys.import_own_key("0", PROTOCOL_SMIME, get_test_ca().p12("alice@example.org"), "secret")
    for key in keys.list_own_keys("0"):
        keys.delete_own_key("0", key["hash"], confirm=True)
    assert import_pgp(keys)["protocol"] == PROTOCOL_PGP
    assert smime["protocol"] == PROTOCOL_SMIME


def test_import_pgp_key_and_get_signing_key(db):
    keys = ModuleMailKeys(db, make_user(), AES_KEY)
    created = import_pgp(keys)
    assert created["source"] == "import"
    signing = keys.get_signing_key(PROTOCOL_PGP, "0", "alice@example.org")
    assert signing is not None and signing.private_data is not None
    assert keys.get_signing_key(PROTOCOL_PGP, "0", "other@example.org") is None
    assert keys.get_signing_key(PROTOCOL_SMIME, "0", "alice@example.org") is None


def test_private_key_copied_to_another_row_can_not_be_decrypted(db):
    """AAD = owner + hash + protocol: a private key moved to another user's row is useless."""
    alice_keys = ModuleMailKeys(db, make_user(), AES_KEY)
    import_pgp(alice_keys)
    mallory_keys = ModuleMailKeys(db, make_user(uid="mallory", mail="mallory@example.org"), AES_KEY)
    import_pgp(mallory_keys)
    alice_row = next(r for r in db.rows if r["owner"] == "alice")
    mallory_row = next(r for r in db.rows if r["owner"] == "mallory")
    mallory_row[COL_MK_PRIVATE_DATA.name] = alice_row[COL_MK_PRIVATE_DATA.name]
    with pytest.raises(RequestException) as exc:
        mallory_keys.get_own_keys(PROTOCOL_PGP)
    assert exc.value.error is err.ERROR_INVALID_ENCRYPTED_DATA


def test_delete_own_key_needs_confirmation(db):
    keys = ModuleMailKeys(db, make_user(), AES_KEY)
    created = import_pgp(keys)
    with pytest.raises(RequestException) as exc:
        keys.delete_own_key("0", created["hash"], confirm=False)
    assert exc.value.error is err.ERROR_CRYPTO_CONFIRM_REQUIRED
    assert len(db.rows) == 1
    keys.delete_own_key("0", created["hash"], confirm=True)
    assert not db.rows


def test_other_user_can_not_reach_a_key_by_hash(db):
    created = import_pgp(ModuleMailKeys(db, make_user(), AES_KEY))
    other = ModuleMailKeys(db, make_user(uid="bob", mail="bob@example.org"), AES_KEY)
    with pytest.raises(RequestException) as exc:
        other.delete_own_key("0", created["hash"], confirm=True)
    assert exc.value.error is err.ERROR_CRYPTO_KEY_NOT_FOUND
    with pytest.raises(RequestException):
        other.get_own_public_key("0", created["hash"])
    with pytest.raises(RequestException):
        other.delete_contact_key(created["hash"])
    assert len(db.rows) == 1


def test_public_key_download(db):
    keys = ModuleMailKeys(db, make_user(), AES_KEY)
    created = keys.import_own_key("0", PROTOCOL_SMIME, get_test_ca().p12("alice@example.org"), "secret")
    data, filename, mimetype = keys.get_own_public_key("0", created["hash"])
    assert data.count(b"BEGIN CERTIFICATE") == 1
    assert filename == "alice@example.org.pem"
    assert mimetype == "application/x-pem-file"


def test_contact_keys_and_lookup(db):
    alice = ModuleMailKeys(db, make_user(), AES_KEY)
    cert, _ = get_test_ca().issue("carol@external.net")
    created = alice.import_contact_key(cert.public_bytes(serialization.Encoding.PEM))
    assert created["scope"] == "contact" and created["source"] == "manual"
    assert alice.lookup(PROTOCOL_SMIME, ["Carol <CAROL@external.net>", "nobody@external.net"]) == {
        "carol@external.net": True, "nobody@external.net": False}
    # Contact keys are private to their owner
    bob = ModuleMailKeys(db, make_user(uid="bob", mail="bob@example.org"), AES_KEY)
    assert bob.lookup(PROTOCOL_SMIME, ["carol@external.net"]) == {"carol@external.net": False}
    alice.delete_contact_key(created["hash"])
    assert alice.lookup(PROTOCOL_SMIME, ["carol@external.net"]) == {"carol@external.net": False}


def test_contact_key_email_must_be_in_the_key(db):
    keys = ModuleMailKeys(db, make_user(), AES_KEY)
    cert, _ = get_test_ca().issue("carol@external.net")
    with pytest.raises(RequestException) as exc:
        keys.import_contact_key(cert.public_bytes(serialization.Encoding.PEM), "other@external.net")
    assert exc.value.error is err.ERROR_CRYPTO_KEY_EMAIL_MISMATCH


def visible_to_all(_email: str) -> bool:
    return True


def test_internal_user_key_is_authoritative(db):
    """A contact key for an internal address is ignored: the internal user's own key wins."""
    bob = ModuleMailKeys(db, make_user(uid="bob", mail="bob@example.org"), AES_KEY)
    bob.import_own_key("0", PROTOCOL_SMIME, get_test_ca().p12("bob@example.org"), "secret")
    alice = ModuleMailKeys(db, make_user(), AES_KEY, visible_to_all)
    fake_cert, _ = get_test_ca().issue("bob@example.org")
    alice.import_contact_key(fake_cert.public_bytes(serialization.Encoding.PEM))
    found = alice.get_public_keys_for(PROTOCOL_SMIME, ["bob@example.org"])["bob@example.org"]
    assert len(found) == 1
    bob_own = next(r for r in db.rows if r["owner"] == "bob")
    assert found[0].fingerprint == bob_own["fingerprint"]
    assert found[0].private_data is None  # public part only


def test_internal_key_only_for_visible_users(db):
    """To encrypt, the key of another user is only used if the sender can see that user."""
    ModuleMailKeys(db, make_user(uid="bob", mail="bob@other.org", domain="other.org"), AES_KEY).import_own_key(
        "0", PROTOCOL_SMIME, get_test_ca().p12("bob@other.org"), "secret")
    asked: list[str] = []
    def hidden(email: str) -> bool:
        asked.append(email)
        return False
    alice = ModuleMailKeys(db, make_user(), AES_KEY, hidden)
    assert alice.lookup(PROTOCOL_SMIME, ["bob@other.org", "nobody@other.org"]) == {
        "bob@other.org": False, "nobody@other.org": False}
    assert asked == ["bob@other.org"]  # only checked for an address with a key
    # Without a visibility check, the keys of the other users are never used to encrypt
    assert ModuleMailKeys(db, make_user(), AES_KEY).lookup(PROTOCOL_SMIME, ["bob@other.org"]) == {"bob@other.org": False}
    assert ModuleMailKeys(db, make_user(), AES_KEY, visible_to_all).lookup(PROTOCOL_SMIME, ["bob@other.org"]) == {
        "bob@other.org": True}
    # Visibility does not matter to verify a signature
    found = ModuleMailKeys(db, make_user(), AES_KEY).get_public_keys_for(PROTOCOL_SMIME, ["bob@other.org"], for_encryption=False)
    assert len(found["bob@other.org"]) == 1


def test_identity_key_is_not_used_by_the_other_users(db):
    """An identity can carry any address: its key must not stand for the user who really owns the address."""
    mallory_user = make_user(uid="mallory", mail="mallory@example.org")
    mallory_user.profile.main_account["identities"].append({"mail": "ceo@example.org", "name": "CEO"})
    mallory = ModuleMailKeys(db, mallory_user, AES_KEY)
    created = mallory.import_own_key("0", PROTOCOL_SMIME, get_test_ca().p12("ceo@example.org"), "secret")
    assert created["metadata"]["directory"] is False
    alice = ModuleMailKeys(db, make_user(), AES_KEY, visible_to_all)
    assert alice.lookup(PROTOCOL_SMIME, ["ceo@example.org"]) == {"ceo@example.org": False}
    assert alice.get_public_keys_for(PROTOCOL_SMIME, ["ceo@example.org"], for_encryption=False) == {"ceo@example.org": []}
    # ... but the user can still use it (its own key)
    assert mallory.get_public_keys_for(PROTOCOL_SMIME, ["ceo@example.org"])["ceo@example.org"]


def test_external_account_key_is_not_used_by_the_other_users(db):
    bob_user = make_user(uid="bob", mail="bob@example.org")
    bob_user.profile.external_accounts = {"ext1": {"identities": [{"mail": "bob@example.org"}]}}
    created = ModuleMailKeys(db, bob_user, AES_KEY).import_own_key("ext1", PROTOCOL_SMIME, get_test_ca().p12("bob@example.org"), "secret")
    assert created["metadata"]["directory"] is False
    assert ModuleMailKeys(db, make_user(), AES_KEY, visible_to_all).lookup(PROTOCOL_SMIME, ["bob@example.org"]) == {
        "bob@example.org": False}


def test_collect_smime_certificate(db):
    alice = ModuleMailKeys(db, make_user(), AES_KEY)
    cert, _ = get_test_ca().issue("carol@external.net")
    pem = cert.public_bytes(serialization.Encoding.PEM)
    assert alice.collect_smime_certificate(pem, "Carol <Carol@External.net>") is True
    collected = alice.list_contact_keys(PROTOCOL_SMIME)
    assert [(k["email"], k["source"]) for k in collected] == [("carol@external.net", "collected")]
    # Already known: not saved twice
    assert alice.collect_smime_certificate(pem, "carol@external.net") is False
    # Not issued for the From address, own address, unreadable: skipped, never raises
    other, _ = get_test_ca().issue("dave@external.net")
    assert alice.collect_smime_certificate(other.public_bytes(serialization.Encoding.PEM), "carol@external.net") is False
    mine, _ = get_test_ca().issue("alice@example.org")
    assert alice.collect_smime_certificate(mine.public_bytes(serialization.Encoding.PEM), "alice@example.org") is False
    assert alice.collect_smime_certificate(b"not a certificate", "carol@external.net") is False
    # A SOGo user with its own key: that key is used, nothing to collect
    ModuleMailKeys(db, make_user(uid="bob", mail="bob@example.org"), AES_KEY).import_own_key(
        "0", PROTOCOL_SMIME, get_test_ca().p12("bob@example.org"), "secret")
    bob_cert, _ = get_test_ca().issue("bob@example.org")
    assert alice.collect_smime_certificate(bob_cert.public_bytes(serialization.Encoding.PEM), "bob@example.org") is False
    assert len(alice.list_contact_keys()) == 1
    assert alice.lookup(PROTOCOL_SMIME, ["carol@external.net"]) == {"carol@external.net": True}


def test_lookup_limit(db):
    keys = ModuleMailKeys(db, make_user(), AES_KEY)
    with pytest.raises(RequestException):
        keys.lookup(PROTOCOL_SMIME, [f"u{i}@example.org" for i in range(101)])


def test_preview_contact_key_saves_nothing(db):
    """A key attached to a mail is shown (fingerprint, addresses) before the user adds it."""
    alice = ModuleMailKeys(db, make_user(), AES_KEY)
    armored = pgp_key("Carol", "carol@external.net").public_data.encode("ascii")
    preview = alice.preview_contact_key(armored)
    assert preview["protocol"] == PROTOCOL_PGP and preview["email"] == "carol@external.net"
    assert preview["emails"] == ["carol@external.net"] and preview["fingerprint"]
    assert preview["already_known"] is False and "hash" not in preview
    assert not db.rows
    created = alice.import_contact_key(armored)
    assert created["fingerprint"] == preview["fingerprint"]
    assert alice.preview_contact_key(armored)["already_known"] is True
    with pytest.raises(RequestException) as exc:
        alice.preview_contact_key(armored, "other@external.net")
    assert exc.value.error is err.ERROR_CRYPTO_KEY_EMAIL_MISMATCH

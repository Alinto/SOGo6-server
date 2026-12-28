"""
Storage of the S/MIME certificates and OpenPGP keys (table sogo6_mail_keys).

Two kinds of rows:
* ``own``: key of the user for one of its mail accounts, with its private part encrypted at rest
  (encrypt_bytes, AES-256-GCM, associated data = owner + hash + protocol);
* ``contact``: public key of a correspondent, imported by the user or collected from a valid
  S/MIME signature.

The private part never leaves this module except as a KeyMaterial, in memory, for one request.

The own key of another user is only used when it is filed under one of that user's addresses in the
user sources (``directory`` metadata, set at import): an identity or an external account can carry any
address, so its key proves nothing to the other users.
"""
from __future__ import annotations

import secrets
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable

from app.config.db.tables import (
    COL_HASH, COL_MK_ACCOUNT_ID, COL_MK_CREATED_AT, COL_MK_EMAIL, COL_MK_EXPIRES_AT,
    COL_MK_FINGERPRINT, COL_MK_METADATA, COL_MK_OWNER, COL_MK_PRIVATE_DATA, COL_MK_PROTOCOL,
    COL_MK_PUBLIC_DATA, COL_MK_SCOPE, COL_MK_SOURCE, COL_MK_UPDATED_AT, TABLE_MAIL_KEYS,
)
from app.module.mail.crypto.MailCryptoProvider import CryptoError, KeyMaterial
from app.module.mail.crypto.ProviderPgp import ProviderPgp
from app.module.mail.crypto.ProviderSmime import ProviderSmime
from app.module.mail.crypto.mimeUtils import normalize_email
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.db.Condition import AndCondition, Condition, EqualCondition, OrCondition
from app.utils.exceptions import RequestException, SogoException
from app.utils.logger.logger import logger_user_profile
from app.utils.maths.crypto_utils import decrypt_bytes, encrypt_bytes

if TYPE_CHECKING:
    from app.auth.User import User
    from app.manager.db.ClientSQL import ClientSQL
    from app.module.mail.crypto.MailCryptoProvider import MailCryptoProvider


PROTOCOL_SMIME = "smime"
PROTOCOL_PGP = "pgp"
PROTOCOLS = (PROTOCOL_SMIME, PROTOCOL_PGP)
PROVIDERS: dict[str, MailCryptoProvider] = {PROTOCOL_SMIME: ProviderSmime(), PROTOCOL_PGP: ProviderPgp()}

SCOPE_OWN = "own"
SCOPE_CONTACT = "contact"

MAX_KEY_FILE_SIZE = 64 * 1024
MAX_OWN_KEYS = 50
MAX_CONTACT_KEYS = 1000
MAX_LOOKUP_EMAILS = 100
KEY_HASH_SIZE = 32

# Columns read for everything but the private part
_PUBLIC_COLUMNS = [COL_HASH, COL_MK_OWNER, COL_MK_SCOPE, COL_MK_SOURCE, COL_MK_PROTOCOL, COL_MK_ACCOUNT_ID,
                   COL_MK_EMAIL, COL_MK_FINGERPRINT, COL_MK_PUBLIC_DATA, COL_MK_METADATA, COL_MK_EXPIRES_AT,
                   COL_MK_CREATED_AT]

_CRYPTO_ERRORS: dict[str, err.E] = {
    "bad_file": err.ERROR_CRYPTO_BAD_KEY_FILE,
    "bad_password": err.ERROR_CRYPTO_BAD_PASSWORD,
    "unsupported": err.ERROR_CRYPTO_KEY_UNSUPPORTED,
}


def crypto_error_to_request(exc: CryptoError) -> RequestException:
    """
    :return: the API error matching a key reading error
    """
    error = _CRYPTO_ERRORS.get(exc.reason, err.ERROR_CRYPTO_BAD_KEY_FILE)
    return RequestException(f"{error.m}: {exc}", error=error)


def get_private_data_aad(owner: str, key_hash: str, protocol: str) -> bytes:
    """Associated data binding an encrypted private key to its row."""
    return f"{owner}\x00{key_hash}\x00{protocol}".encode("utf-8")


class ModuleMailKeys:
    """
    CRUD on the mail keys of a user, and lookup of the keys needed to sign / encrypt / read a mail.
    """

    def __init__(self, db: ClientSQL, user: User, aes_key: str,
                 is_email_visible: Callable[[str], bool] | None = None) -> None:
        """
        :param db: connected client of the SOGo database
        :param user: owner of the keys
        :param aes_key: SOGO_AES_ENC_KEY of the process settings, encrypts the private parts at rest
        :param is_email_visible: tells if an address is the one of a user this user can see (user
            source visibility rules). Needed to encrypt for other SOGo users: without it, their keys
            are not used to encrypt.
        """
        self._db = db
        self.user = user
        self._aes_key = aes_key
        self._is_email_visible = is_email_visible

    ###########
    # HELPERS #
    ###########

    @staticmethod
    def get_provider(protocol: str) -> MailCryptoProvider:
        """
        :raises RequestException: unknown protocol
        """
        if protocol not in PROVIDERS:
            raise RequestException(f"Unknown protocol {protocol}", error=err.ERROR_CRYPTO_KEY_UNSUPPORTED)
        return PROVIDERS[protocol]

    def get_account_emails(self, account_id: str) -> list[str]:
        """
        All the addresses a mail account can send from (identities, and the user's addresses for the main account).

        :raises RequestException: the external account does not exist
        """
        emails: list[str] = []
        if account_id == cs.DEFAULT_IDENTITY_KEY_VALUE:
            emails += [self.user.mail, *self.user.extra_mail]
            identities = self.user.profile.main_account.get("identities", []) or []
        else:
            external_accounts = self.user.profile.external_accounts or {}
            if account_id not in external_accounts:
                raise RequestException(err.ERROR_EXTERNAL_ACCOUNT_NOT_FOUND.m, error=err.ERROR_EXTERNAL_ACCOUNT_NOT_FOUND)
            identities = external_accounts[account_id].get("identities", []) or []
        emails += [identity.get("mail", "") for identity in identities if isinstance(identity, dict)]
        return list(dict.fromkeys(e for e in (normalize_email(x) for x in emails) if e))

    def _directory_emails(self) -> set[str]:
        """Addresses of the user in the user sources (not the identities, which can carry any address)."""
        return {e for e in (normalize_email(x) for x in [self.user.mail, *self.user.extra_mail]) if e}

    @staticmethod
    def _row_to_dict(row: tuple[Any, ...]) -> dict[str, Any]:
        """Public view of a row (never the private part)."""
        (key_hash, _owner, scope, source, protocol, account_id, email, fingerprint, _public, metadata,
         expires_at, created_at) = row
        return {
            "hash": key_hash,
            "scope": scope,
            "source": source,
            "protocol": protocol,
            "account_id": account_id,
            "email": email,
            "emails": (metadata or {}).get("emails", [email]),
            "fingerprint": fingerprint,
            "expires_at": expires_at,
            "created_at": created_at,
            "metadata": {k: v for k, v in (metadata or {}).items() if k != "emails"},
        }

    def _select(self, condition: Condition, with_private: bool = False) -> list[tuple[Any, ...]]:
        columns = _PUBLIC_COLUMNS + ([COL_MK_PRIVATE_DATA] if with_private else [])
        return list(self._db.select_from_table(TABLE_MAIL_KEYS, columns, condition))

    def _row_to_material(self, row: tuple[Any, ...], with_private: bool) -> KeyMaterial:
        """Build the KeyMaterial of a row, decrypting its private part if asked."""
        (key_hash, owner, scope, source, protocol, _account_id, _email, fingerprint, public_data, metadata,
         expires_at, _created_at) = row[:12]
        private_data = None
        if with_private and len(row) > 12 and row[12]:
            private_data = decrypt_bytes(row[12], get_private_data_aad(owner, key_hash, protocol), self._aes_key)
        metadata = metadata or {}
        not_before = metadata.get("not_before")
        return KeyMaterial(
            protocol=protocol,
            fingerprint=fingerprint,
            emails=metadata.get("emails", []),
            public_data=public_data,
            private_data=private_data,
            not_before=datetime.fromtimestamp(not_before, timezone.utc) if not_before else None,
            not_after=datetime.fromtimestamp(expires_at, timezone.utc) if expires_at else None,
            can_encrypt=metadata.get("can_encrypt", True),
            # Own keys come from the database (not from a mail), contact keys were imported by the user
            trusted=scope == SCOPE_OWN or source == "manual" or bool(metadata.get("verified")),
            metadata={**metadata, "hash": key_hash},
        )

    def _count(self, scope: str) -> int:
        return self._db.count_row_in_table(TABLE_MAIL_KEYS.name, AndCondition(
            EqualCondition(COL_MK_OWNER.name, self.user.uid), EqualCondition(COL_MK_SCOPE.name, scope)))

    def _insert(self, material: KeyMaterial, scope: str, source: str, account_id: str | None, email_addr: str) -> dict[str, Any]:
        """Insert a key, encrypting its private part. Refuses a duplicate fingerprint."""
        duplicates = self._select(AndCondition(
            EqualCondition(COL_MK_OWNER.name, self.user.uid),
            EqualCondition(COL_MK_SCOPE.name, scope),
            EqualCondition(COL_MK_FINGERPRINT.name, material.fingerprint)))
        if duplicates:
            raise RequestException(err.ERROR_CRYPTO_KEY_ALREADY_EXISTS.m, error=err.ERROR_CRYPTO_KEY_ALREADY_EXISTS)

        key_hash = secrets.token_hex(KEY_HASH_SIZE // 2)
        private_data = None
        if material.private_data is not None:
            private_data = encrypt_bytes(material.private_data, get_private_data_aad(self.user.uid, key_hash, material.protocol), self._aes_key)
        metadata = {**material.metadata, "emails": material.emails, "can_encrypt": material.can_encrypt}
        if private_data is not None:
            metadata["protection"] = "server"
        if scope == SCOPE_OWN:
            metadata["directory"] = account_id == cs.DEFAULT_IDENTITY_KEY_VALUE and email_addr in self._directory_emails()
        if material.not_before is not None:
            metadata["not_before"] = int(material.not_before.timestamp())
        now = int(time.time())
        expires_at = int(material.not_after.timestamp()) if material.not_after else None
        inserted = self._db.insert_in_table(
            TABLE_MAIL_KEYS.name,
            (COL_HASH.name, COL_MK_OWNER.name, COL_MK_SCOPE.name, COL_MK_SOURCE.name,
             COL_MK_PROTOCOL.name, COL_MK_ACCOUNT_ID.name, COL_MK_EMAIL.name, COL_MK_FINGERPRINT.name,
             COL_MK_PUBLIC_DATA.name, COL_MK_PRIVATE_DATA.name, COL_MK_METADATA.name, COL_MK_EXPIRES_AT.name,
             COL_MK_CREATED_AT.name, COL_MK_UPDATED_AT.name),
            [[key_hash, self.user.uid, scope, source, material.protocol, account_id,
              email_addr, material.fingerprint, material.public_data, private_data, metadata, expires_at, now, now]],
        )
        if inserted != 1:
            raise RequestException(err.ERROR_CRYPTO_OPERATION_FAILED.m, error=err.ERROR_CRYPTO_OPERATION_FAILED)
        logger_user_profile.info("Mail key added: uid=%s scope=%s protocol=%s fingerprint=%s", self.user.uid, scope, material.protocol, material.fingerprint)
        return {
            "hash": key_hash, "scope": scope, "source": source, "protocol": material.protocol,
            "account_id": account_id, "email": email_addr, "emails": material.emails,
            "fingerprint": material.fingerprint, "expires_at": expires_at, "created_at": now,
            "metadata": {k: v for k, v in metadata.items() if k != "emails"},
        }

    ############
    # OWN KEYS #
    ############

    def list_own_keys(self, account_id: str) -> list[dict[str, Any]]:
        """
        :return: the own keys of an account, newest first, without private part
        """
        rows = self._select(AndCondition(
            EqualCondition(COL_MK_OWNER.name, self.user.uid),
            EqualCondition(COL_MK_SCOPE.name, SCOPE_OWN),
            EqualCondition(COL_MK_ACCOUNT_ID.name, account_id)))
        return sorted((self._row_to_dict(r) for r in rows), key=lambda k: k["created_at"], reverse=True)

    def _check_own_key(self, material: KeyMaterial, account_id: str) -> str:
        """
        Check an own key before storing it.

        :return: the account address the key is for
        :raises RequestException: key expired, or for no address of the account
        """
        if not material.is_valid_at(datetime.now(timezone.utc)):
            raise RequestException(err.ERROR_CRYPTO_KEY_EXPIRED.m, error=err.ERROR_CRYPTO_KEY_EXPIRED)
        if material.protocol == PROTOCOL_SMIME and not material.metadata.get("email_protection", True):
            raise RequestException(f"{err.ERROR_CRYPTO_KEY_UNSUPPORTED.m}: no emailProtection usage", error=err.ERROR_CRYPTO_KEY_UNSUPPORTED)
        account_emails = self.get_account_emails(account_id)
        matching = [e for e in material.emails if e in account_emails]
        if not matching:
            raise RequestException(err.ERROR_CRYPTO_KEY_EMAIL_MISMATCH.m, error=err.ERROR_CRYPTO_KEY_EMAIL_MISMATCH)
        # One protocol per account: S/MIME or OpenPGP, never both
        if any(k["protocol"] != material.protocol for k in self.list_own_keys(account_id)):
            raise RequestException(err.ERROR_CRYPTO_PROTOCOL_CONFLICT.m, error=err.ERROR_CRYPTO_PROTOCOL_CONFLICT)
        if self._count(SCOPE_OWN) >= MAX_OWN_KEYS:
            raise RequestException(err.ERROR_CRYPTO_KEY_LIMIT.m, error=err.ERROR_CRYPTO_KEY_LIMIT)
        # Prefer an address of the user sources: the key is then usable by the other users
        directory = self._directory_emails()
        return next((e for e in matching if e in directory), matching[0])

    def import_own_key(self, account_id: str, protocol: str, data: bytes, password: str) -> dict[str, Any]:
        """
        Import a private key for an account (PKCS#12 for S/MIME, armored secret key for PGP).
        The password is only used to read the file, never stored for S/MIME.

        :raises RequestException: bad file, bad password, expired, no matching address...
        """
        if len(data) > MAX_KEY_FILE_SIZE:
            raise RequestException(err.ERROR_FILE_TOO_LARGE.m, error=err.ERROR_FILE_TOO_LARGE)
        provider = self.get_provider(protocol)
        try:
            material = provider.load_own_key(data, password)
        except CryptoError as e:
            logger_user_profile.warning("Mail key import refused for uid=%s protocol=%s: %s", self.user.uid, protocol, e.reason)
            raise crypto_error_to_request(e) from e
        email_addr = self._check_own_key(material, account_id)
        return self._insert(material, SCOPE_OWN, "import", account_id, email_addr)

    def _get_own_row(self, account_id: str, key_hash: str) -> tuple[Any, ...]:
        rows = self._select(AndCondition(
            EqualCondition(COL_HASH.name, key_hash),
            EqualCondition(COL_MK_OWNER.name, self.user.uid),
            EqualCondition(COL_MK_SCOPE.name, SCOPE_OWN),
            EqualCondition(COL_MK_ACCOUNT_ID.name, account_id)))
        if not rows:
            raise RequestException(err.ERROR_CRYPTO_KEY_NOT_FOUND.m, error=err.ERROR_CRYPTO_KEY_NOT_FOUND)
        return rows[0]

    def get_own_public_key(self, account_id: str, key_hash: str) -> tuple[bytes, str, str]:
        """
        :return: (data, filename, mimetype) of the public part of an own key, to share it
        """
        row = self._get_own_row(account_id, key_hash)
        protocol, email_addr, public_data = row[4], row[6], row[8]
        if protocol == PROTOCOL_SMIME:
            # Only the user certificate (first of the chain)
            end = public_data.find("-----END CERTIFICATE-----") + len("-----END CERTIFICATE-----")
            return (public_data[:end] + "\n").encode("ascii"), f"{email_addr}.pem", "application/x-pem-file"
        return public_data.encode("ascii"), f"{email_addr}.asc", "application/pgp-keys"

    def delete_own_key(self, account_id: str, key_hash: str, confirm: bool) -> None:
        """
        Delete an own key. The mails encrypted for it become unreadable, so a confirmation is required.
        """
        row = self._get_own_row(account_id, key_hash)
        if not confirm:
            raise RequestException(err.ERROR_CRYPTO_CONFIRM_REQUIRED.m, error=err.ERROR_CRYPTO_CONFIRM_REQUIRED)
        self._db.delete_row_in_table(TABLE_MAIL_KEYS.name, AndCondition(
            EqualCondition(COL_HASH.name, key_hash), EqualCondition(COL_MK_OWNER.name, self.user.uid)), expected_row=1)
        logger_user_profile.info("Mail key deleted: uid=%s scope=own protocol=%s fingerprint=%s", self.user.uid, row[4], row[7])

    def get_own_keys(self, protocol: str, account_id: str | None = None) -> list[KeyMaterial]:
        """
        Own keys of the user with their private part (old ones included, to read old mails).

        :param account_id: limit to one account, None for all of them
        """
        conditions: list[Condition] = [
            EqualCondition(COL_MK_OWNER.name, self.user.uid),
            EqualCondition(COL_MK_SCOPE.name, SCOPE_OWN),
            EqualCondition(COL_MK_PROTOCOL.name, protocol)]
        if account_id is not None:
            conditions.append(EqualCondition(COL_MK_ACCOUNT_ID.name, account_id))
        rows = self._select(AndCondition(*conditions), with_private=True)
        rows.sort(key=lambda r: r[11], reverse=True)
        return [self._row_to_material(r, with_private=True) for r in rows]

    def get_signing_key(self, protocol: str, account_id: str, from_email: str) -> KeyMaterial | None:
        """
        :return: the newest valid own key of the account for the From address, with its private part
        """
        now = datetime.now(timezone.utc)
        for key in self.get_own_keys(protocol, account_id):
            if from_email in key.emails and key.is_valid_at(now):
                return key
        return None

    ################
    # CONTACT KEYS #
    ################

    def list_contact_keys(self, protocol: str | None = None) -> list[dict[str, Any]]:
        """
        :return: the public keys of correspondents imported by the user
        """
        conditions: list[Condition] = [EqualCondition(COL_MK_OWNER.name, self.user.uid), EqualCondition(COL_MK_SCOPE.name, SCOPE_CONTACT)]
        if protocol:
            conditions.append(EqualCondition(COL_MK_PROTOCOL.name, protocol))
        rows = self._select(AndCondition(*conditions))
        return sorted((self._row_to_dict(r) for r in rows), key=lambda k: (k["email"], -k["created_at"]))

    def import_contact_key(self, data: bytes, email_addr: str | None = None) -> dict[str, Any]:
        """
        Import the public key of a correspondent (.cer / .pem / .asc), the protocol is detected.

        :param email_addr: address to file the key under, default to the first address of the key
        """
        material, wanted = self._read_contact_key(data, email_addr)
        if self._count(SCOPE_CONTACT) >= MAX_CONTACT_KEYS:
            raise RequestException(err.ERROR_CRYPTO_KEY_LIMIT.m, error=err.ERROR_CRYPTO_KEY_LIMIT)
        return self._insert(material, SCOPE_CONTACT, "manual", None, wanted)

    def preview_contact_key(self, data: bytes, email_addr: str | None = None) -> dict[str, Any]:
        """
        Read the public key of a correspondent without saving it, so the user checks it first
        (fingerprint, addresses), e.g. a key attached to a mail.

        :return: the key as import_contact_key would save it (without ``hash``), plus ``already_known``
        """
        material, wanted = self._read_contact_key(data, email_addr)
        known = self._db.count_row_in_table(TABLE_MAIL_KEYS.name, AndCondition(
            EqualCondition(COL_MK_OWNER.name, self.user.uid),
            EqualCondition(COL_MK_SCOPE.name, SCOPE_CONTACT),
            EqualCondition(COL_MK_FINGERPRINT.name, material.fingerprint)))
        return {
            "protocol": material.protocol, "email": wanted, "emails": material.emails,
            "fingerprint": material.fingerprint,
            "expires_at": int(material.not_after.timestamp()) if material.not_after else None,
            "can_encrypt": material.can_encrypt,
            "metadata": {k: v for k, v in material.metadata.items() if k != "emails"},
            "already_known": bool(known),
        }

    @staticmethod
    def _read_contact_key(data: bytes, email_addr: str | None) -> tuple[KeyMaterial, str]:
        """
        :return: the key, the address to file it under (*email_addr*, default the first one of the key)
        :raises RequestException: too large, unreadable, address not in the key
        """
        if len(data) > MAX_KEY_FILE_SIZE:
            raise RequestException(err.ERROR_FILE_TOO_LARGE.m, error=err.ERROR_FILE_TOO_LARGE)
        protocol = PROTOCOL_PGP if b"-----BEGIN PGP" in data else PROTOCOL_SMIME
        try:
            material = PROVIDERS[protocol].load_public_key(data)
        except CryptoError as e:
            raise crypto_error_to_request(e) from e
        wanted = normalize_email(email_addr) if email_addr else (material.emails[0] if material.emails else "")
        if not wanted or wanted not in material.emails:
            raise RequestException(err.ERROR_CRYPTO_KEY_EMAIL_MISMATCH.m, error=err.ERROR_CRYPTO_KEY_EMAIL_MISMATCH)
        return material, wanted

    def collect_smime_certificate(self, pem: bytes, from_email: str) -> bool:
        """
        Save the certificate of a valid S/MIME signature as a correspondent key (``source = collected``),
        to encrypt the next mails to its sender. The caller has checked the signature is valid: trusted
        chain, certificate issued for the From address. Never raises: reading a mail must not fail on it.

        Skipped: own addresses, SOGo users with their own key (it is used instead), certificate already known,
        expired or not able to encrypt, key limit reached.

        :param pem: signer certificate (PEM)
        :param from_email: From address of the mail
        :return: True if the certificate was saved
        """
        email_addr = normalize_email(from_email)
        if not email_addr or email_addr in self.get_account_emails(cs.DEFAULT_IDENTITY_KEY_VALUE):
            return False
        try:
            material = PROVIDERS[PROTOCOL_SMIME].load_public_key(pem)
        except CryptoError as e:
            logger_user_profile.warning("Signer certificate not collected for uid=%s: %s", self.user.uid, e)
            return False
        if (email_addr not in material.emails or not material.can_encrypt
                or not material.is_valid_at(datetime.now(timezone.utc))):
            return False
        if self._usable_own_rows(self._select_by_emails(PROTOCOL_SMIME, [email_addr]), for_encryption=False):
            return False
        known = self._db.count_row_in_table(TABLE_MAIL_KEYS.name, AndCondition(
            EqualCondition(COL_MK_OWNER.name, self.user.uid),
            EqualCondition(COL_MK_SCOPE.name, SCOPE_CONTACT),
            EqualCondition(COL_MK_FINGERPRINT.name, material.fingerprint)))
        if known or self._count(SCOPE_CONTACT) >= MAX_CONTACT_KEYS:
            return False
        try:
            self._insert(material, SCOPE_CONTACT, "collected", None, email_addr)
        except SogoException as e:
            # e.g. inserted meanwhile by another request reading the same mail (unique index)
            logger_user_profile.info("Signer certificate not collected for uid=%s: %s", self.user.uid, e)
            return False
        return True

    def delete_contact_key(self, key_hash: str) -> None:
        """Delete a correspondent key."""
        deleted = self._db.delete_row_in_table(TABLE_MAIL_KEYS.name, AndCondition(
            EqualCondition(COL_HASH.name, key_hash),
            EqualCondition(COL_MK_OWNER.name, self.user.uid),
            EqualCondition(COL_MK_SCOPE.name, SCOPE_CONTACT)))
        if deleted != 1:
            raise RequestException(err.ERROR_CRYPTO_KEY_NOT_FOUND.m, error=err.ERROR_CRYPTO_KEY_NOT_FOUND)

    ##########
    # LOOKUP #
    ##########

    def _select_by_emails(self, protocol: str, emails: list[str]) -> list[tuple[Any, ...]]:
        """
        Every key of *protocol* for *emails* this user may use, in one query: own keys of the main accounts
        (the user's own keys of every account), and the contact keys of this user.
        """
        if not emails:
            return []
        email_conditions: list[Condition] = [EqualCondition(COL_MK_EMAIL.name, e) for e in emails]
        email_condition = email_conditions[0] if len(email_conditions) == 1 else OrCondition(*email_conditions)
        visibility = OrCondition(
            AndCondition(EqualCondition(COL_MK_SCOPE.name, SCOPE_OWN), OrCondition(
                EqualCondition(COL_MK_ACCOUNT_ID.name, cs.DEFAULT_IDENTITY_KEY_VALUE),
                EqualCondition(COL_MK_OWNER.name, self.user.uid))),
            AndCondition(EqualCondition(COL_MK_SCOPE.name, SCOPE_CONTACT), EqualCondition(COL_MK_OWNER.name, self.user.uid)),
        )
        return self._select(AndCondition(EqualCondition(COL_MK_PROTOCOL.name, protocol), visibility, email_condition))

    def _usable_own_rows(self, rows: list[tuple[Any, ...]], for_encryption: bool) -> list[tuple[Any, ...]]:
        """
        Own keys this user may use: its own ones, and those of the other users filed under one of their
        addresses in the user sources. To encrypt, the other user must also be visible to this user;
        each address is checked once, and only when a key exists for it.
        """
        visible: dict[str, bool] = {}
        usable = []
        for row in rows:
            if row[2] != SCOPE_OWN:
                continue
            if row[1] != self.user.uid:
                email_addr = row[6]
                if not (row[9] or {}).get("directory"):
                    continue
                if for_encryption:
                    if email_addr not in visible:
                        visible[email_addr] = self._is_email_visible is not None and self._is_email_visible(email_addr)
                    if not visible[email_addr]:
                        continue
            usable.append(row)
        return usable

    def get_public_keys_for(self, protocol: str, emails: list[str], for_encryption: bool = True) -> dict[str, list[KeyMaterial]]:
        """
        Public keys usable for each address, best first.

        Rules: the own key of a SOGo user is authoritative (a contact key for that address is ignored,
        it could hijack mails between colleagues); then the contact keys of this user, newest first.
        To encrypt, "SOGo user" means a user this user can see (user source visibility rules); expired
        keys and keys that can't encrypt are dropped.

        :param for_encryption: False to verify a signature: no visibility check, expired keys kept
        :return: {email: [keys]} for every requested address (empty list if none)
        """
        emails = [normalize_email(e) for e in emails]
        result: dict[str, list[KeyMaterial]] = {e: [] for e in emails}
        selected = self._select_by_emails(protocol, emails)
        own_rows = self._usable_own_rows(selected, for_encryption)
        internal = {r[6] for r in own_rows}
        rows = own_rows + [r for r in selected if r[2] == SCOPE_CONTACT and r[6] not in internal]
        rows.sort(key=lambda r: (r[2] != SCOPE_OWN, -(r[11] or 0)))
        now = datetime.now(timezone.utc)
        for row in rows:
            email_addr = row[6]
            if email_addr not in result:
                continue
            material = self._row_to_material(row, with_private=False)
            if for_encryption and (not material.can_encrypt or not material.is_valid_at(now)):
                continue
            result[email_addr].append(material)
        return result

    def lookup(self, protocol: str, emails: list[str]) -> dict[str, bool]:
        """
        Tell the composer which recipients have a usable encryption key.
        """
        if len(emails) > MAX_LOOKUP_EMAILS:
            raise RequestException(f"At most {MAX_LOOKUP_EMAILS} addresses", error=err.ERROR_VALIDATION_ERROR)
        found = self.get_public_keys_for(protocol, emails)
        return {email_addr: bool(keys) for email_addr, keys in found.items()}

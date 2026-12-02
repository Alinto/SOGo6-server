from __future__ import annotations
from typing import TYPE_CHECKING, Any, Callable

from app.config.settings.DomainSettings import MailSettings, MailSettingsObj
from app.module.mail.crypto.ModuleMailCrypto import ModuleMailCrypto
from app.module.mail.crypto.ModuleMailKeys import PROTOCOL_PGP, PROTOCOL_SMIME
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting


class InterfaceApiMailKeys:
    """
    Interface for the S/MIME certificates and OpenPGP keys of a user: its own keys (per mail account)
    and the public keys of its correspondents.

    Importing or generating keys and the recipient lookup need the protocol to be enabled for the
    domain (403 otherwise). Listing, downloading and deleting stay possible to clean up.
    """

    def __init__(self, process_setting: ProcessSetting, user: User, user_domain: dict) -> None:
        self.user = user
        self.mail_settings = MailSettingsObj(user_domain[MailSettings.subparent])
        self.crypto = ModuleMailCrypto(user, self.mail_settings, process_setting)

    def _call(self, action: str, func: Callable[[], Any]) -> tuple[dict, int]:
        try:
            return create_api_base_response(func())
        except RequestException as ex:
            logger_api.error("Request exception in %s for user %s: %s", action, self.user.uid, str(ex))
            return create_api_base_response(None, ex.error, error_msg=str(ex))

    ############
    # OWN KEYS #
    ############

    def list_own_keys(self, account_id: str) -> tuple[dict, int]:
        """List the own keys of a mail account (never the private part)."""
        def run() -> Any:
            self.crypto.keys.get_account_emails(account_id) # 404 if the account does not exist
            return self.crypto.keys.list_own_keys(account_id)
        return self._call("list_own_keys", run)

    def import_smime_key(self, account_id: str, data: bytes, password: str) -> tuple[dict, int]:
        """Import a PKCS#12 file (certificate + private key) for a mail account."""
        def run() -> Any:
            self.crypto.check_enabled(PROTOCOL_SMIME)
            return self.crypto.keys.import_own_key(account_id, PROTOCOL_SMIME, data, password)
        return self._call("import_smime_key", run)

    def import_or_generate_pgp_key(self, account_id: str, key_data: dict) -> tuple[dict, int]:
        """Import an armored OpenPGP secret key, or generate one, for a mail account."""
        def run() -> Any:
            self.crypto.check_enabled(PROTOCOL_PGP)
            if key_data.get("generate"):
                return self.crypto.keys.generate_pgp_key(account_id)
            return self.crypto.keys.import_own_key(account_id, PROTOCOL_PGP, key_data["armored"].encode("utf-8"),
                                                   key_data.get("passphrase") or "")
        return self._call("import_or_generate_pgp_key", run)

    def download_own_public_key(self, account_id: str, key_hash: str) -> tuple[bytes, str, str] | tuple[dict, int]:
        """
        :return: (data, filename, mimetype) of the public part of an own key, or an error response
        """
        try:
            return self.crypto.keys.get_own_public_key(account_id, key_hash)
        except RequestException as ex:
            logger_api.error("Request exception in download_own_public_key for user %s: %s", self.user.uid, str(ex))
            return create_api_base_response(None, ex.error)

    def delete_own_key(self, account_id: str, key_hash: str, confirm: bool) -> tuple[dict, int]:
        """Delete an own key (the mails encrypted for it become unreadable)."""
        return self._call("delete_own_key", lambda: self.crypto.keys.delete_own_key(account_id, key_hash, confirm))

    ################
    # CONTACT KEYS #
    ################

    def list_contact_keys(self, protocol: str | None) -> tuple[dict, int]:
        """List the public keys of the correspondents."""
        return self._call("list_contact_keys", lambda: self.crypto.keys.list_contact_keys(protocol))

    def import_contact_key(self, data: bytes, email_addr: str | None) -> tuple[dict, int]:
        """Import the public key (.cer/.pem/.asc) of a correspondent."""
        def run() -> Any:
            protocol = PROTOCOL_PGP if b"-----BEGIN PGP" in data else PROTOCOL_SMIME
            self.crypto.check_enabled(protocol)
            return self.crypto.keys.import_contact_key(data, email_addr)
        return self._call("import_contact_key", run)

    def delete_contact_key(self, key_hash: str) -> tuple[dict, int]:
        """Delete the key of a correspondent."""
        return self._call("delete_contact_key", lambda: self.crypto.keys.delete_contact_key(key_hash))

    def lookup(self, protocol: str, emails: list[str]) -> tuple[dict, int]:
        """Tell which recipients have a usable encryption key (for the composer)."""
        def run() -> Any:
            self.crypto.check_enabled(protocol)
            return self.crypto.keys.lookup(protocol, emails)
        return self._call("lookup", run)

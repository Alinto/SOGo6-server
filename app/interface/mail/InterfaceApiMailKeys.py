from __future__ import annotations
from typing import TYPE_CHECKING, Any, Callable

from app.config.settings.DomainSettings import MailSettings, MailSettingsObj
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.mail.crypto.ModuleMailCrypto import ModuleMailCrypto
from app.module.mail.crypto.ModuleMailKeys import PROTOCOL_PGP, PROTOCOL_SMIME
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.ProcessSetting import ProcessSetting


def email_visibility_check(user: User, user_domain: dict) -> Callable[[str], bool]:
    """
    Tell if an address is the one of a user *user* can see (address book user sources, hidden users,
    unit and domain partition rules), as SOGO_D_FORWARD_SCOPE = "domain". The user sources are only
    loaded on the first call.

    :param user: the user asking
    :param user_domain: domain settings of the user
    :return: check(address) -> bool
    """
    user_sources: list[ModuleUserSource] = []

    def check(address: str) -> bool:
        if not user_sources:
            user_sources.append(ModuleUserSource.init_from_domain_settings(user_domain))
        return user_sources[0].is_email_known(user, address, visible_only=True)
    return check


class InterfaceApiMailKeys:
    """
    Interface for the S/MIME certificates and OpenPGP keys of a user: its own keys (per mail account)
    and the public keys of its correspondents.

    Importing keys and the recipient lookup need the protocol to be enabled for the
    domain (403 otherwise). Listing, downloading and deleting stay possible to clean up.
    """

    def __init__(self, process_setting: ProcessSetting, user: User, user_domain: dict) -> None:
        self.user = user
        self.mail_settings = MailSettingsObj(user_domain[MailSettings.subparent])
        self.crypto = ModuleMailCrypto(user, self.mail_settings, process_setting,
                                       is_email_visible=email_visibility_check(user, user_domain))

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

    def import_pgp_key(self, account_id: str, key_data: dict) -> tuple[dict, int]:
        """Import an armored OpenPGP secret key for a mail account. Keys are made outside SOGo."""
        def run() -> Any:
            self.crypto.check_enabled(PROTOCOL_PGP)
            return self.crypto.keys.import_own_key(account_id, PROTOCOL_PGP, key_data["armored"].encode("utf-8"),
                                                   key_data.get("passphrase") or "")
        return self._call("import_pgp_key", run)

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

    def import_contact_key(self, data: bytes, email_addr: str | None, dry_run: bool = False) -> tuple[dict, int]:
        """Import the public key (.cer/.pem/.asc) of a correspondent; with *dry_run*, only read it to show it first."""
        def run() -> Any:
            protocol = PROTOCOL_PGP if b"-----BEGIN PGP" in data else PROTOCOL_SMIME
            self.crypto.check_enabled(protocol)
            if dry_run:
                return self.crypto.keys.preview_contact_key(data, email_addr)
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

from __future__ import annotations
from typing import TYPE_CHECKING, Any, Iterator, cast

from datetime import datetime, timezone
import email as email_existing
import email.mime.text
import email.policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.message import Message
from email.utils import parseaddr, getaddresses, make_msgid, formatdate, parsedate_to_datetime
from hashlib import sha256
from io import BytesIO
from re import search as reg_search
import zipfile


from app.config.settings.UserSettings import UserMailViewSettings, UserMailViewSettingsObj, UserMailGeneralSettings
from app.factory.share.RepositoryAcl import AclEntry
from app.factory.share.shareMailFolder import (
    FOLDER_RESOURCE_TYPE, imap_permissions_to_rights, rights_to_imap_permissions, right_to_camel,
)
from app.module.common_module import get_sogo6_database
from app.module.mail.crypto.ModuleMailCrypto import ModuleMailCrypto
from app.module.mail.mime_cid import find_named_part, iter_named_parts
from app.module.mail.model.TmpDraftManager import TmpDraftManager
from app.manager.mail.ClientMailServer import ClientMailServer
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.exceptions import RequestException, BugException
from app.utils.maths.crypto_utils import decrypt_password
from app.utils.module.importManager import import_and_instantiate_manager
from app.utils.logger.logger import logger_mail_server
from app.utils.strings import get_imap_config_from_url, get_domain_from_mail, get_domain_from_contact, encode_imap_tag, decode_imap_tag, get_invitation_filename
from app.utils.constants import DELETE_MAIL_BEHAVIOR_MAP

if TYPE_CHECKING:
    from app.auth.User import User
    from app.config.settings.DomainSettings import MailSettingsObj
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.manager.db.ClientSQL import ClientSQL
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs


REGISTRY_MANAGER : dict[str, str] = {
    "imap": "ClientImap",
    "jmap": "ClientJmap"
}

class ModuleMail:
    """
    Module to handle mail operations using different mail client implementations.
    """

    def __init__(self, user: User, mail_settings: MailSettingsObj, process_setting: ProcessSetting):
        self.user = user
        self.mail_settings = mail_settings
        self.domain_mail_folder_name: dict = {}
        self._process_setting: ProcessSetting = process_setting
        self._db: ClientSQL | None = None
        self.crypto = ModuleMailCrypto(user, mail_settings, process_setting)

    def _get_db(self) -> ClientSQL:
        """Return the DB client, lazily initialising it on first call.

        :raises RequestException: If the DB connection fails.
        """
        if self._db is None:
            self._db = get_sogo6_database(self._process_setting)
            self._db.connect()
        return self._db

    @staticmethod
    def _folder_acl_key(account_id: str, folder_path: str) -> str:
        """Build a stable sogo6_acl key for a folder from (account_id, folder_path).

        Mail folders have no opaque key like calendars/addressbooks - they are addressed by
        their literal IMAP path, which can exceed sogo6_acl.key's 64-char cap for deep folder
        hierarchies. Hashed so the key stays deterministic and within bounds regardless of
        path length.
        """
        return sha256(f"{account_id}\x00{folder_path}".encode("utf-8")).hexdigest()

    def _get_user_conf(self, account_id: str) -> dict:
        user_mail_conf: dict = {}
        if account_id == cs.DEFAULT_IDENTITY_KEY_VALUE:
            #Get info of the main account
            user_mail_conf["username"] = self.user.login_mail_server
            user_mail_conf["password"] = self.user.password
            user_mail_conf["type"] = self.mail_settings.SOGO_D_MAIL_SERVER_TYPE
            user_mail_conf["args"] = self.mail_settings.get_mail_server_settings_for_type(self.mail_settings.SOGO_D_MAIL_SERVER_TYPE)
            #Update folder name defined by user
            user_mail_view_settings = UserMailViewSettingsObj(self.user.profile.preferences.get(UserMailViewSettings.subparent, {}))
            user_mail_folder_name = user_mail_view_settings.get_user_mail_folder_map()
            domain_mail_folder_name: dict = user_mail_conf["args"]["folders_map"]
            domain_mail_folder_name.update(user_mail_folder_name)

            self.domain_mail_folder_name = domain_mail_folder_name

            #DEPRECATED but legacy
            if self.mail_settings.SOGO_D_MAIL_SERVER_TYPE == "imap" and self.user.imap_host:
                #extract host from user source
                new_config = get_imap_config_from_url(self.user.imap_host)
                user_mail_conf["args"].update(new_config)
        else:
            if not self.user.profile.external_accounts or account_id not in self.user.profile.external_accounts:
                raise RequestException(err.ERROR_EXTERNAL_ACCOUNT_NOT_FOUND.m, error=err.ERROR_EXTERNAL_ACCOUNT_NOT_FOUND)
            ext_account_config: dict = self.user.profile.external_accounts[account_id]["mail_server"]
            user_mail_conf["username"] = ext_account_config["username"]
            user_mail_conf["password"] = decrypt_password(ext_account_config["password"], self._process_setting.SOGO_AES_ENC_KEY, account_id=account_id)
            user_mail_conf["type"] = ext_account_config["type"]
            user_mail_conf["args"] = {
                "server": ext_account_config["server"],
                "port": ext_account_config["port"],
                "encryption": ext_account_config["encryption"],
                "auth_mech": ext_account_config["auth_mech"],
                # External server chosen by the user: always verified against the system CAs
                "check_cert": cs.CERT_TRUSTED,
                "ca_path": "",
                "timeout": self.mail_settings.SOGO_D_IMAP_TIMEOUT,
            }
            #TODO How to handle folder type for external account ?? By name?
            user_mail_conf["args"]["folders_map"] = self.mail_settings.get_mail_server_settings_for_type("imap")["folders_map"]

        return user_mail_conf

    def _open_client_for(self, account_id: str, do_login: bool = True) -> ClientMailServer:
        """
        Open a mail client based on user_conf
        Connect it, and do login except if it is not asked.
        """
        conf = self._get_user_conf(account_id)

        client: ClientMailServer = import_and_instantiate_manager(
            module_path="app.manager.mail",
            module_and_class_name=REGISTRY_MANAGER[conf["type"]],
            module_args=conf["args"])
        client.connect()
        if do_login:
            client.login(conf["username"], conf["password"])
        return client


#########
#FOLDERS#
#########

    def get_folder_list(self, account_id:str) -> list[dict[str, Any]]:
        """Retrieve a list of folders in the user's mailbox with detailed information.

        Each folder also holds the user's own rights on it (``rights``: only the granted ones,
        camelCase named, like the share endpoints), for the user's folders as well as the ones
        shared with them.

        :return: A list of folders with complete details including name, path, type, counts, rights and children.
        :rtype: list[dict[str, Any]]
        :raises RequestException: If connection or manager operations fail
        """
        client = self._open_client_for(account_id)
        folders = client.list_folders(with_rights=True)
        self._convert_folders_rights(folders)
        return folders

    @staticmethod
    def _convert_folders_rights(folders: list[dict[str, Any]]) -> None:
        """Convert in place the raw IMAP rights of a folder tree (children included) into
        the API shape: only granted rights, camelCase named, like the share endpoints."""
        for folder in folders:
            rights = imap_permissions_to_rights(folder.get(cs.FOLDER_RIGHTS, ""))
            folder[cs.FOLDER_RIGHTS] = {right_to_camel(right): 1 for right, value in rights.items() if value}
            ModuleMail._convert_folders_rights(folder.get(cs.FOLDER_CHILDREN, []))

    def get_all_mail_tags(self, account_id:str) -> list[str]:
        """Retrieve the sorted list of all distinct tags used across every mail of every folder.

        Tags encoded with :func:`encode_imap_tag` are decoded back to their original value.

        :param account_id: The account identifier ("0" for main, hash for external)
        :type account_id: str
        :return: Sorted list of tag names.
        :rtype: list[str]
        :raises RequestException: If connection or manager operations fail
        """
        client = self._open_client_for(account_id)

        return sorted({decode_imap_tag(tag) for tag in client.get_all_tags()})

    def get_one_folder(self, account_id:str, folder_path: str) -> dict[str, Any]:
        """Retrieve details of a specific mail folder.
        
        :param folder_path: The name of the folder
        :type folder_path: str
        :return: Folder details
        :rtype: dict[str, Any]
        :raises RequestException: If validation or manager operations fail
        """
        client = self._open_client_for(account_id)
        folder_details = client.get_one_folder(folder_path)
        return folder_details

    def create_folder(self, account_id:str, folder_name: str, parent_path: str) -> dict[str, Any]:
        """Create a new folder in the user's mailbox.

        :param folder_path: The name of the folder to create.
        :type folder_path: str
        :return: A dict with created folder info
        :rtype: dict[str, Any]
        :raises RequestException: If validation or manager operations fail
        """
        client = self._open_client_for(account_id)
        new_folder_path = client.create_folder(folder_name, parent_path)
        return client.get_one_folder(new_folder_path)

    def create_special_folders_if_not_exist(self, account_id: str) -> None:
        """Create special mail folders (Sent, Draft, Junk, Trash, Template) if they don't exist.

        This is typically called during user first login to ensure all special folders are available.
        INBOX and NORMAL folders are excluded from creation as they are typically handled differently.

        :param account_id: The account identifier ("0" for main, hash for external)
        :type account_id: str
        :raises RequestException: If connection or manager operations fail
        """
        client = self._open_client_for(account_id)
        
        # Special folder types to create (excluding NORMAL and INBOX)
        special_folder_types = [
            cs.MAIL_FOLDER_SENT,
            cs.MAIL_FOLDER_DRAFT,
            cs.MAIL_FOLDER_JUNK,
            cs.MAIL_FOLDER_TRASH,
            cs.MAIL_FOLDER_TEMPLATE,
        ]
        
        # Get list of existing folders
        existing_folders = client.list_folders()
        existing_types = {folder.get("type") for folder in existing_folders}
        
        # Create missing special folders
        for folder_type in special_folder_types:
            if folder_type not in existing_types:
                try:
                    client.create_folder(self.domain_mail_folder_name[folder_type], "")
                    logger_mail_server.info(
                        "Created special folder '%s' for account '%s'",
                        folder_type, account_id
                    )
                except RequestException as e:
                    logger_mail_server.warning(
                        "Failed to create special folder '%s' for account '%s': %s",
                        folder_type, account_id, str(e)
                    )

    def delete_folder(self, account_id: str, folder_path: str, do_children:bool = True) -> None:
        """Delete a mail folder.

        If the folder is NOT within Trash, it will be moved to Trash (along with subfolders).
        If the folder IS within Trash, it will be permanently deleted (along with subfolders).
        Owner-only, like renaming: a folder shared with the user is never deleted through SOGo, even
        when its IMAP ACL grants the "x" right.

        :param folder_path: The name of the folder to delete.
        :type folder_path: str
        :return: A dict with deletion status
        :rtype: dict[str, Any]
        :raises RequestException: ERROR_FOLDER_NOT_OWNER if the folder was shared with the user,
            or if validation or manager operations fail
        """
        client = self._open_client_for(account_id)
        self._get_owned_folder(client, folder_path)
        client.delete_folder(folder_path, do_children)

    def expunge_folder(self, account_id:str, folder_path: str, do_subfolders: bool = True) -> dict[str, int]:
        """Permanently remove deleted mails from the mailbox.

        :param folder_path: The name of the folder to expunge.
        :type folder_path: str
        :raises RequestException: If expunge operation fails
        :return: dictionary containing the number of mails deleted
        :rtype: dict[str, int]
        """
        client = self._open_client_for(account_id)
        mail_deleted = client.expunge_folder(folder_path, do_subfolders)
        return {"mail_deleted": mail_deleted}

    @staticmethod
    def _get_owned_folder(client: ClientMailServer, folder_path: str) -> dict[str, Any]:
        """Return the folder details, ensuring the logged user owns it (i.e. it was not shared with them).

        :raises RequestException: ERROR_FOLDER_NAME_NOT_FOUND if the folder does not exist,
            ERROR_FOLDER_NOT_OWNER if it was shared with the user
        """
        folder = client.get_one_folder(folder_path)
        if not client.is_folder_owned(folder[cs.FOLDER_PATH]):
            raise RequestException(error=err.ERROR_FOLDER_NOT_OWNER)
        return folder

    def rename_folder(self, account_id: str, folder_path: str, new_name: str) -> dict[str, Any]:
        """Rename a folder owned by the user, keeping it under the same parent.

        :param account_id: The account identifier
        :type account_id: str
        :param folder_path: The current path of the folder
        :type folder_path: str
        :param new_name: The new name of the folder (not a path)
        :type new_name: str
        :return: The renamed folder details
        :rtype: dict[str, Any]
        :raises RequestException: If the folder is not owned, is special, the new name contains
            the delimiter or the rename fails
        """
        client = self._open_client_for(account_id)
        folder = self._get_owned_folder(client, folder_path)
        if folder[cs.FOLDER_TYPE] != cs.MAIL_FOLDER_NORMAL:
            raise RequestException(error=err.ERROR_FOLDER_SPECIAL_CANNOT_RENAME)

        delimiter: str = folder[cs.FOLDER_DELIMITER]
        if delimiter and delimiter in new_name:
            raise RequestException(error=err.ERROR_FOLDER_DELIMITER)

        old_path: str = folder[cs.FOLDER_PATH]
        new_path = old_path[:len(old_path) - len(folder[cs.FOLDER_NAME])] + new_name
        client.rename_folder(old_path, new_path)
        return client.get_one_folder(new_path)

    def prepare_folder_type_change(self, account_id: str, folder_path: str, folder_type: str) -> tuple[dict[str, Any], dict[str, str]]:
        """Check a folder type change and build the user preferences patch that applies it.

        Folder types are not stored on the mail server: they come from the folder names of the
        domain settings, overridden by the user preferences (USER_MAIL_VIEW_SETTINGS). The mail
        server is only read to check the folder exists, is owned and is not already special.

        :param account_id: The account identifier, only the main account is allowed
        :type account_id: str
        :param folder_path: The path of the folder
        :type folder_path: str
        :param folder_type: The new type of the folder (see MAIL_SERVER_FOLDER_TYPE)
        :type folder_type: str
        :return: The folder details with its new type, and the patch for USER_MAIL_VIEW_SETTINGS
        :rtype: tuple[dict[str, Any], dict[str, str]]
        :raises RequestException: If the account is external, the type cannot be set by the user,
            the folder is not owned or is already special
        """
        if account_id != cs.DEFAULT_IDENTITY_KEY_VALUE:
            raise RequestException(error=err.ERROR_FOLDER_TYPE_EXT_ACCOUNT)

        pref_name = UserMailViewSettingsObj.FOLDER_TYPE_TO_PREF.get(folder_type)
        if pref_name is None:
            raise RequestException(error=err.ERROR_FOLDER_TYPE_NOT_ASSIGNABLE)

        client = self._open_client_for(account_id)
        folder = self._get_owned_folder(client, folder_path)
        if folder[cs.FOLDER_TYPE] != cs.MAIL_FOLDER_NORMAL:
            raise RequestException(error=err.ERROR_FOLDER_SPECIAL_CANNOT_CHANGE_TYPE)

        folder[cs.FOLDER_TYPE] = folder_type
        return folder, {pref_name: folder[cs.FOLDER_PATH]}


    def purge_folder_mails(self, account_id:str, folder_path: str, purge_data: dict[str, Any]) -> dict[str, int]:
        """Purge all mails in the specified folder.

        Mark mails as deleted (optionally before a specific date).
        If permanently_delete is True, also expunge the folder to permanently remove deleted mails.
        If do_subfolders is True, apply the purge recursively to all subfolders.

        Returns a dict with the number of mails that were marked as deleted:
            { "mails_deleted": int }

        :param folder_path: The name of the folder
        :type folder_path: str
        :param purge_data: dictionary containing purge options:
            - do_subfolders (bool): Apply to subfolders recursively
            - permanently_delete (bool): Expunge after marking as deleted
            - date (str): Delete mails before this date (YYYY-MM-DD format)
        :type purge_data: dict[str, Any]
        :return: dict with count of mails marked as deleted
        :rtype: dict[str, int]
        :raises RequestException: If validation or manager operations fail
        """
        client = self._open_client_for(account_id)

        apply_to_subfolders = purge_data["do_subfolders"]
        permanently_delete = purge_data["permanently_delete"]
        before_date = purge_data["date"]

        res = client.purge_folder(folder_path, before_date, apply_to_subfolders, permanently_delete)

        logger_mail_server.info("Successfully purged %d folder(s), mails marked as deleted: %d", folder_path, res)
        return {"mails_deleted": res}

    def purge_all_folders(self, account_id: str, purge_data: dict[str, Any]) -> dict[str, int]:
        """Purge all mails in all folders of the specified account.

        Opens a single client connection, lists all top-level folders,
        and purges each one (with its subfolders).

        :param account_id: The account identifier ("0" for main, hash for external)
        :type account_id: str
        :param purge_data: dictionary containing purge options:
            - permanently_delete (bool): Expunge after marking as deleted
            - date (str): Delete mails before this date (YYYY-MM-DD format)
        :type purge_data: dict[str, Any]
        :return: dict with total count of mails marked as deleted
        :rtype: dict[str, int]
        :raises RequestException: If connection or manager operations fail
        """
        client = self._open_client_for(account_id)

        permanently_delete = purge_data["permanently_delete"]
        before_date = purge_data["date"]

        folders = client.list_folders()
        total_deleted = 0

        for folder in folders:
            folder_path = folder["path"]
            total_deleted += client.purge_folder(folder_path, before_date, do_children=True, permanently=permanently_delete)

        logger_mail_server.info(
            "Successfully purged all folders for account '%s', total mails marked as deleted: %d",
            account_id, total_deleted
        )
        return {"mails_deleted": total_deleted}

    @staticmethod
    def _imap_identifier(to_user: str) -> str:
        """Map a share to_user to the IMAP ACL identifier.

        The "<default>" pseudo to_user (cs.ANYONE_TO_USER, the SOGo convention used by the API
        layer) maps to the real IMAP special identifier "anyone" (RFC 4314); any other to_user
        is used as-is: the caller gives the IMAP login of the target (its login_mail_server), not its SOGo uid.
        """
        return cs.USER_CLASS_ANY if to_user == cs.ANYONE_TO_USER else to_user

    def is_folder_owned(self, account_id: str, folder_path: str) -> bool:
        """Tell if a folder belongs to the account itself, i.e. it was not shared by another user.

        :param account_id: The account identifier
        :type account_id: str
        :param folder_path: The name of the folder
        :type folder_path: str
        :return: False if the folder was shared with the logged user
        :rtype: bool
        """
        return self._open_client_for(account_id).is_folder_owned(folder_path)

    def _get_protected_identifiers(self, account_id: str, client: ClientMailServer, folder_path: str) -> set[str]:
        """Return the IMAP ACL identifiers (lowercase) that sharing a folder must never change.

        - the logged user: on the main account their IMAP login (login_mail_server) or SOGo uid, on an
          external account its own login;
        - the folder owner, when the folder was shared with the logged user with the right to
          administer it: changing the owner's entry would lock them out of their own folder.
        """
        identifiers: list[str | None] = [client.get_folder_owner(folder_path)]
        if account_id == cs.DEFAULT_IDENTITY_KEY_VALUE:
            identifiers += [self.user.login_mail_server, self.user.uid]
        else:
            identifiers.append((self.user.profile.external_accounts or {})[account_id]["mail_server"]["username"])
        return {identifier.lower() for identifier in identifiers if identifier}

    @staticmethod
    def _check_not_self_share(users: list[dict], protected: set[str]) -> None:
        """Reject any share entry targeting the folder owner or the logged user (see _get_protected_identifiers).

        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target is one of them
        """
        if any(entry["uid"].lower() in protected for entry in users):
            raise RequestException(error=err.ERROR_SHARE_CANNOT_SHARE_WITH_SELF)

    def get_folder_share(self, account_id: str, folder_path: str) -> list[AclEntry]:
        """Return all ACL entries (one per user) currently granted on a folder, read live from IMAP.

        IMAP is the only storage for mail folder shares. The entries of the folder owner and of the
        logged user are skipped.

        :param account_id: The account identifier
        :type account_id: str
        :param folder_path: The name of the folder
        :type folder_path: str
        :return: List of ACL entries for the folder
        :rtype: list[AclEntry]
        """
        client = self._open_client_for(account_id)
        return self._read_folder_share(client, folder_path, self._get_protected_identifiers(account_id, client, folder_path))

    def _read_folder_share(self, client: ClientMailServer, folder_path: str, protected: set[str]) -> list[AclEntry]:
        """Read a folder's IMAP ACL through an already opened client, skipping the protected identifiers."""
        entries: list[AclEntry] = []
        for identifier, imap_rights in client.get_acl_raw(folder_path):
            to_user = cs.ANYONE_TO_USER if identifier == cs.USER_CLASS_ANY else identifier
            if identifier.lower() in protected:
                continue
            entries.append(AclEntry(
                resource_type=FOLDER_RESOURCE_TYPE, key=folder_path, owner=self.user.uid, to_user=to_user,
                rights=imap_permissions_to_rights(imap_rights),
            ))
        return entries

    def patch_folder_share(self, account_id: str, folder_path: str, users: list[dict]) -> list[AclEntry]:
        """Grant or update rights for one or several users on a folder, leaving other shares untouched.

        Writes the IMAP ACL only (no DB storage), then returns the folder's ACL read back from IMAP.

        :param account_id: The account identifier
        :type account_id: str
        :param folder_path: The name of the folder
        :type folder_path: str
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries to upsert
        :type users: list[dict]
        :return: List of ACL entries for the folder after the update
        :rtype: list[AclEntry]
        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself
        """
        client = self._open_client_for(account_id)
        protected = self._get_protected_identifiers(account_id, client, folder_path)
        self._check_not_self_share(users, protected)
        for entry in users:
            client.set_acl_raw(folder_path, self._imap_identifier(entry["uid"]), rights_to_imap_permissions(entry["rights"]))
        return self._read_folder_share(client, folder_path, protected)

    def put_folder_share(self, account_id: str, folder_path: str, users: list[dict]) -> list[AclEntry]:
        """Replace all existing shares on a folder with exactly the given users' rights.

        Any user currently present in the folder's IMAP ACL but absent from ``users`` is revoked
        (the owner's own entry is never touched). Writes the IMAP ACL only (no DB storage).

        :param account_id: The account identifier
        :type account_id: str
        :param folder_path: The name of the folder
        :type folder_path: str
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries; becomes the full set of shares
        :type users: list[dict]
        :return: List of ACL entries for the folder after the replacement
        :rtype: list[AclEntry]
        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself
        """
        client = self._open_client_for(account_id)
        protected = self._get_protected_identifiers(account_id, client, folder_path)
        self._check_not_self_share(users, protected)
        new_uids = {entry["uid"].lower() for entry in users}
        for existing in self._read_folder_share(client, folder_path, protected):
            if existing.to_user.lower() not in new_uids:
                client.delete_acl(folder_path, self._imap_identifier(existing.to_user))
        for entry in users:
            client.set_acl_raw(folder_path, self._imap_identifier(entry["uid"]), rights_to_imap_permissions(entry["rights"]))
        return self._read_folder_share(client, folder_path, protected)

    def post_folder_share(self, account_id: str, folder_path: str, users: list[dict]) -> list[AclEntry]:
        """Grant sharing rights on a folder to one or several users, in addition to any existing share.

        Structurally identical to patch_folder_share (upsert the given users, leave others
        untouched); kept as its own method so the API's PATCH/POST endpoints map 1:1 to ModuleMail.

        :param account_id: The account identifier
        :type account_id: str
        :param folder_path: The name of the folder
        :type folder_path: str
        :param users: list of ``{"uid": ..., "rights": {...}}`` entries to upsert
        :type users: list[dict]
        :return: List of ACL entries for the folder after the update
        :rtype: list[AclEntry]
        :raises RequestException: ERROR_SHARE_CANNOT_SHARE_WITH_SELF if a target uid is the owner itself
        """
        return self.patch_folder_share(account_id, folder_path, users)

##############
#MAILS SERVER#
##############

    def _parse_mail(self, mail_dict:dict) -> dict:
        """
        Parse a mail and return a dict with all the infos

        {
            "uid": str, uid of the mail
            "size": int, sizeof the mail in bytes
            "seen": bool, is the mail already seen
            "flagged": bool, is the mail flagged as important
            "answered": bool, has the mail been answered
            "forwarded": bool, has the mail been forwarded
            "deleted": bool, the mail is flagged as deleted (will be gone after expunge)
            "flags": list[str], all the flags of the mail
            "to": list[dict], [{
                "mail": str, email of the recipient
                "name": str, name of the recipient
                }, ...]
            "from_": dict, {
                "mail": str, email of the sender
                "name": str, name of the sender
                },
            "cc": list[dict],  [{
                "mail": str, email of the copy recipient
                "name": str, name of the rcopy ecipient
                }, ...],
            "reply_to": dict, {
                "mail": str, email of the reply-to
                "name": str, name of the reply-to
                },
            "return_path": str, return_path,
            "subject": str, subject,
            "date": str, date,
            "contents": list[dict], [{
                "content": str, actual content,
                "contentType": str, type of content,
                "shouldDisplayAttachment": bool, False if we can't display the attachment
                },....]
            "has_attachment": boool, True  if has attachment
            "attachments": list(dict], [{
                            "filename": str, name of the file,
                            "contentType": str, content type,
                            "size": int,  attachment_size,
                            "extension": str, extension of the file,
                            "contentId": str, Content-ID when the part is referenced as cid:
                        },..]
            "is_signed": bool, true if signed,
            "is_encrypted": bool, true if encrypted,
            "certificates": certificates,
            "valid": valid,
            "priority": int, priority of the mail
            "should_ask_receipt": bool, should_ask_receipt,
            "mail_type": str, mailtype,
            "mail_type_data": dict, data related to the type
        }

        :param mail_dict: _description_
        :type mail_dict: dict
        :raises ValueError: _description_
        :return: _description_
        :rtype: dict
        """
        uid = mail_dict["uid"]
        email_msg: Message = mail_dict["mail"]
        flags_dict: dict = mail_dict["flags"]
        size = mail_dict["size"]

        # Parse subject
        try:
            subject = str(make_header(decode_header(email_msg.get("Subject", ""))))
        except (UnicodeDecodeError, AttributeError) as e:
            logger_mail_server.warning("Error decoding subject for UID %s: %s", uid, e)
            subject = ""

        # Parse addresses
        try:
            from_addr = parseaddr(email_msg.get("From", ""))
            from_ = {"name": from_addr[0], "email": from_addr[1]}
            to = [{"name": addr[0], "email": addr[1]} for addr in getaddresses([email_msg.get("To", "")]) if addr[1]]
            cc = [{"name": addr[0], "email": addr[1]} for addr in getaddresses([email_msg.get("Cc", "")]) if addr[1]]
            reply_to = [{"name": addr[0], "email": addr[1]} for addr in getaddresses([email_msg.get("In-Reply-To", "")]) if addr[1]]
            return_path = email_msg.get("Return-Path", "")
        except (AttributeError, TypeError) as e:
            logger_mail_server.warning("Error parsing addresses for UID %s: %s", uid, e)
            from_, to, cc, reply_to = {"name": "", "email": ""}, [], [], []

        # Parse date
        date = email_msg.get("Date", "")

        # Parse priority
        priority_header = email_msg.get("X-Priority", None)
        priority = 3  # default value

        if priority_header:
            # Extract the first integer from header
            m = reg_search(r'(\d+)', str(priority_header))
            if m:
                try:
                    p = int(m.group(1))
                    priority = p if 1 <= p <= 5 else 3
                except ValueError:
                    priority = 3

        # Check for read receipt
        should_ask_receipt = bool(email_msg.get("Disposition-Notification-To") or email_msg.get("Return-Receipt-To"))

        # Parse content, attachments, and encryption info
        contents = []
        attachments: list[dict[str, Any]] = []
        named_parts = {
            id(part): (filename, content_id)
            for part, filename, content_id in iter_named_parts(email_msg)
        }
        is_signed = False
        is_encrypted = email_msg.get_content_type() in ("application/pkcs7-mime", "application/x-pkcs7-mime", "multipart/encrypted")
        certificates: list[dict[str, Any]] = []
        mail_type = []
        mail_type_data: list[dict[str, Any]] = []
        has_walked = False
        calendar_part: Message | None = None

        for part in email_msg.walk():
            #The first part will be the full email, skip it
            if part.get_content_maintype() == "multipart":
                continue
            has_walked = True

            content_disposition = str(part.get("Content-Disposition", ""))
            content_type = part.get_content_type()

            # Check for S/MIME or PGP signatures
            if content_type in ("application/pkcs7-signature", "application/x-pkcs7-signature", "application/pgp-signature"):
                is_signed = True
                continue

            # Check for encrypted content (decrypted beforehand by ModuleMailCrypto.open_message if possible)
            # (smime.p7m is not a file of the user: never listed as an attachment)
            if content_type in ("application/pkcs7-mime", "application/x-pkcs7-mime"):
                if str(part.get_param("smime-type", "") or "").lower() == "signed-data":
                    is_signed = True
                else:
                    is_encrypted = True
                continue
            if content_type == "application/pgp-encrypted":
                is_encrypted = True
                continue

            # Classic attachments, plus inline images referenced by Content-ID.
            named = named_parts.get(id(part))
            is_regular_attachment = "attachment" in content_disposition.lower() or bool(part.get_filename())
            if is_regular_attachment or named is not None:
                if named is not None:
                    try:
                        filename, content_id = named
                        attachment_size = len(part.get_payload(decode=True) or b"")
                        extension = filename.rsplit('.', 1)[-1] if '.' in filename else ""
                        entry = {
                            "filename": filename,
                            "contentType": content_type,
                            "size": attachment_size,
                            "extension": extension,
                        }
                        if content_id:
                            entry["contentId"] = content_id
                        attachments.append(entry)
                    except (AttributeError, TypeError) as e:
                        logger_mail_server.warning("Error parsing attachment for UID %s: %s", uid, e)
                continue

            # Parse text content
            if content_type == "text/plain" or content_type == "text/html":
                try:
                    payload = part.get_payload(decode=True)
                    if payload and isinstance(payload, bytes):
                        charset = part.get_content_charset() or 'utf-8'
                        try:
                            content_text = payload.decode(charset, errors='replace')
                        except (UnicodeDecodeError, LookupError):
                            content_text = payload.decode('utf-8', errors='replace')

                        contents.append({
                            "content": content_text,
                            "contentType": content_type,
                            "shouldDisplayAttachment": False
                        })
                except (AttributeError, TypeError) as e:
                    logger_mail_server.warning("Error parsing text content for UID %s: %s", uid, e)
                continue

            # Check for calendar events (ICS)
            if content_type in cs.MAIL_ICS_CONTENT_TYPES:
                mail_type.append("event")
                calendar_part = calendar_part or part
                try:
                    payload = part.get_payload(decode=True)
                    if payload and isinstance(payload, bytes):
                        charset = part.get_content_charset() or 'utf-8'
                        ics_content = payload.decode(charset, errors='replace')
                        mail_type_data.append({"ics_content": ics_content})
                except (AttributeError, TypeError, UnicodeDecodeError) as e:
                    logger_mail_server.warning("Error parsing ICS content for UID %s: %s", uid, e)
                continue

            # Check for vCard
            if content_type in ("text/vcard", "text/x-vcard"):
                mail_type.append("contact")
                try:
                    payload = part.get_payload(decode=True)
                    if payload and isinstance(payload, bytes):
                        charset = part.get_content_charset() or 'utf-8'
                        vcard_content = payload.decode(charset, errors='replace')
                        mail_type_data.append({"vcard_content": vcard_content})
                except (AttributeError, TypeError, UnicodeDecodeError) as e:
                    logger_mail_server.warning("Error parsing vCard content for UID %s: %s", uid, e)
                continue

        # An invitation's calendar part is exposed as a downloadable .ics, unless the mail already attaches one by name
        if calendar_part is not None and not any(
                att["contentType"] in cs.MAIL_ICS_CONTENT_TYPES or att["extension"].lower() == "ics" for att in attachments):
            calendar_payload: bytes = calendar_part.get_payload(decode=True) or b""  # type: ignore [assignment]
            attachments.append({
                "filename": get_invitation_filename(calendar_payload),
                "contentType": calendar_part.get_content_type(),
                "size": len(calendar_payload),
                "extension": "ics"
            })

        # Check if mail has extra info
        has_attachment = len(attachments) > 0
        if not has_walked:
            has_attachment = mail_dict["has_attachment"] if mail_dict.get("has_attachment", None) is not None else has_attachment
            is_signed = mail_dict["is_signed"] if mail_dict.get("is_signed", None) is not None else is_signed
            is_encrypted = mail_dict["is_encrypted"] if mail_dict.get("is_encrypted", None) is not None else is_encrypted
            if mail_dict.get("has_event", False):
                mail_type.append("event")
                has_attachment = True
            if mail_dict.get("has_contact", False):
                mail_type.append("contact")


        # Build mail entry with full details
        return {
            "uid": str(uid),
            "size": size,
            "seen": flags_dict.get('seen', False),
            "flagged": flags_dict.get('flagged', False),
            "answered": flags_dict.get('answered', False),
            "forwarded": flags_dict.get('forwarded', False),
            "deleted": flags_dict.get('deleted', False),
            "flags": [decode_imap_tag(flag) for flag in flags_dict.get('all', [])],
            "to": to,
            "from": from_,
            "cc": cc,
            "reply_to": reply_to,
            "return_path": return_path,
            "subject": subject,
            "date": date,
            "contents": contents,
            "has_attachment": has_attachment,
            "attachments": attachments,
            "is_signed": is_signed,
            "is_encrypted": is_encrypted,
            "certificates": certificates,
            "priority": priority,
            "should_ask_receipt": should_ask_receipt,
            "mail_type": mail_type,
            "mail_type_data": mail_type_data
        }

    def get_folder_mails(self, account_id: str, folder_name: str, collection_param: CollectionPaginateArgs, deleted: bool = False,
                         filters: list[str] | None = None) -> tuple[list[dict[str, Any]], int]:
        """Retrieve a list of mails in a specific folder with full details.

        Each mail holds ``rights``: the user's rights on the folder (only the granted ones,
        snake_case named), fetched once for the whole folder.

        :param folder_name: The name of the folder to fetch mails from.
        :type folder_name: str
        :param first: The starting index for pagination (inclusive).
        :type first: int
        :param last: The ending index for pagination (exclusive).
        :type last: int
        :param deleted: If False (default), mails flagged as deleted are excluded. If
            True, they are included alongside non-deleted mails (no filtering on the
            deleted flag). Applied as an IMAP search criterion before pagination, so
            the returned page is never short because of it.
        :type deleted: bool
        :param filters: Filters (keys of MAIL_LIST_FILTER_TO_SEARCH_PARAM, e.g. "unread", "attachments")
            every returned mail must match. Like ``deleted``, applied as a mail-server search criterion
            before pagination, so the returned page and the total count only hold matching mails.
        :type filters: list[str] | None
        :raises RequestException: If fetching mails fails
        :return: A tuple of (list of mail dicts with full details, total mail count)
        :rtype: tuple[list[dict[str, Any]], int]
        """
        client = self._open_client_for(account_id)
        offset = collection_param.first_item + 1 #First mail is index 1 not zero
        nb_mails = collection_param.last_item - collection_param.first_item + 1
        logger_mail_server.info("Try to fetch %s mails with offset %s", nb_mails, offset)

        fields_params = client.parse_fields_param(collection_param.fields, collection_param.fields_action)
        without_content = not fields_params["with_content"]

        # Same generic search_params as the advanced search, so the client turns them into server search criteria
        search_params: dict[str, Any] = dict(cs.MAIL_LIST_FILTER_TO_SEARCH_PARAM[mail_filter] for mail_filter in filters or [])

        if without_content:
            mail_iter = client.fetch_all_mails_without_content(folder_name, number_of_mails=nb_mails, offset=offset, deleted=deleted,
                                                               sort_by=collection_param.sort_by, sort_order=collection_param.sort_order,
                                                               search_params=search_params)
        else:
            mail_iter = client.fetch_all_mails_with_content(folder_name, number_of_mails=nb_mails, offset=offset, deleted=deleted,
                                                            sort_by=collection_param.sort_by, sort_order=collection_param.sort_order,
                                                            search_params=search_params)
        total_count = next(mail_iter)["nb_mails"]
        mails = []

        # The user's rights on the folder, fetched once for all its mails
        folder_rights = self._granted_rights(client.get_my_rights_raw_for_folders([folder_name])[folder_name])

        for raw_entry in mail_iter:
            parsed_mail = self._parse_mail(raw_entry)
            parsed_mail[cs.FOLDER_RIGHTS] = dict(folder_rights)
            if without_content:
                parsed_mail.pop("contents", None)
                parsed_mail.pop("attachments", None)
                parsed_mail.pop("certificates", None)
                parsed_mail.pop("mail_type_data", None)
            mails.append(parsed_mail)

        return mails, total_count

    def _get_delete_behavior(self) -> tuple[bool, bool]:
        """Resolve the (move_to_trash, permanently) tuple from the user's delete behavior preference.

        The behaviour is driven by the user preference ``SOGO_U_MAIL_DELETE_BEHAVIOR``
        stored in the user's mail general settings:

        * ``MOVE_TO_TRASH_AND_EXPUNGE`` (default): move to Trash (IMAP MOVE if supported,
          otherwise copy to Trash + flag Deleted + expunge).
        * ``FLAG_DELETED_ONLY``: flag Deleted only (mail appears struck-through/greyed in UI).
        * ``EXPUNGE_ONLY``: flag Deleted + expunge, no copy to Trash.
        * ``MOVE_TO_TRASH_ONLY``: copy to Trash + flag Deleted, no expunge.

        :return: A tuple (move_to_trash, permanently)
        :rtype: tuple[bool, bool]
        """
        # Get raw dict from user preferences (may be empty or missing keys)
        raw_mail_general_prefs: dict = self.user.profile.preferences.get(UserMailGeneralSettings.subparent, {})
        # Load through schema to apply default values for missing keys
        mail_general_prefs: dict = UserMailGeneralSettings().load(raw_mail_general_prefs)

        delete_behavior: str = mail_general_prefs["SOGO_U_MAIL_DELETE_BEHAVIOR"]
        return DELETE_MAIL_BEHAVIOR_MAP.get(delete_behavior, (True, True))

    @staticmethod
    def _granted_rights(raw_rights: str) -> dict[str, int]:
        """Convert raw IMAP rights (e.g. "lrs") into the rights added to each listed mail:
        only the granted ones, snake_case named (e.g. {"user_can_view_folder": 1, ...})."""
        return {right: 1 for right, value in imap_permissions_to_rights(raw_rights).items() if value}

    @staticmethod
    def _flatten_selectable_folder_paths(folders: list[dict[str, Any]]) -> list[str]:
        """Recursively flatten a folder tree (as returned by ClientImap.list_folders) into a flat
        list of selectable folder paths, including every nested subfolder at any depth.

        :param folders: List of folder dicts, each possibly containing nested "children" folders.
        :type folders: list[dict[str, Any]]
        :return: Flat list of selectable folder paths.
        :rtype: list[str]
        """
        paths: list[str] = []
        for folder in folders:
            if folder.get(cs.FOLDER_SELECTABLE, True):
                paths.append(folder[cs.FOLDER_PATH])
            children = folder.get(cs.FOLDER_CHILDREN) or []
            if children:
                paths.extend(ModuleMail._flatten_selectable_folder_paths(children))
        return paths

    @staticmethod
    def _parse_mail_date(date_header: Any) -> datetime | None:
        """Parse a mail ``Date`` header (RFC 2822) into an aware datetime.

        A date without timezone is considered UTC so that every parsed date can be compared.

        :param date_header: The raw ``Date`` header value (str or email Header), may be empty.
        :type date_header: Any
        :return: The aware datetime, or None if the header is missing or cannot be parsed.
        :rtype: datetime | None
        """
        if not date_header:
            return None
        try:
            parsed = parsedate_to_datetime(str(date_header))
        except (TypeError, ValueError, IndexError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    @classmethod
    def _sort_mails_by_date(cls, mails: list[dict[str, Any]], reverse: bool) -> list[dict[str, Any]]:
        """Sort parsed mails by their real ``Date`` header value.

        The raw header string cannot be sorted directly (it starts with the weekday name).
        Mails whose date is missing or invalid are always placed last, whatever the order.

        :param mails: Parsed mails (as returned by ``_parse_mail``).
        :type mails: list[dict[str, Any]]
        :param reverse: True for descending order (most recent first).
        :type reverse: bool
        :return: A new sorted list.
        :rtype: list[dict[str, Any]]
        """
        dated: list[tuple[datetime, dict[str, Any]]] = []
        undated: list[dict[str, Any]] = []
        for mail in mails:
            parsed = cls._parse_mail_date(mail.get("date"))
            if parsed is None:
                undated.append(mail)
            else:
                dated.append((parsed, mail))
        dated.sort(key=lambda item: item[0], reverse=reverse)
        return [mail for _, mail in dated] + undated

    def search_mails(self, account_id: str, search_params: dict, collection_param: CollectionPaginateArgs, deleted: bool = False) -> tuple[list[dict[str, Any]], int]:
        """Execute an advanced search across one or multiple folders.

        Delegates the building of the protocol-specific search criteria (IMAP SEARCH
        syntax, JMAP filter, ...) to the mail client, queries each requested folder
        and returns a paginated list of matching mails together with the total count.

        Each mail holds ``rights``: the user's rights on the mail's folder (only the granted
        ones, snake_case named). They are fetched once per searched folder, before the search.

        :param account_id: The account identifier.
        :type account_id: str
        :param search_params: Validated search parameters (from MailboxSearchSchema).
        :type search_params: dict
        :param collection_param: Pagination, sorting and filtering parameters.
        :type collection_param: CollectionPaginateArgs
        :param deleted: If False (default), mails flagged as deleted are excluded. If
            True, they are included alongside non-deleted mails (no filtering on the
            deleted flag). Applied as part of the IMAP search criteria, not as a
            post-fetch filter.
        :type deleted: bool
        :return: A tuple of (list of mail dicts, total count).
        :rtype: tuple[list[dict[str, Any]], int]
        :raises RequestException: If mail server operations fail or search_params are invalid.
        """
        client = self._open_client_for(account_id)

        # --- Determine content handling from generic fields param ---
        fields_params = client.parse_fields_param(collection_param.fields, collection_param.fields_action)
        without_content = not fields_params["with_content"]

        # --- Build the protocol-specific search criteria (delegated to the client) ---
        criteria = client.build_search_criteria(search_params, deleted)

        # --- Determine folders to search ---
        folder_list = search_params.get("folders") or []
        if not folder_list or folder_list == ["all"]:
            raw_folders = client.list_folders()
            folders_to_search = self._flatten_selectable_folder_paths(raw_folders)
        else:
            include_subfolders = search_params.get("include_subfolders", True)
            folders_to_search = []
            seen_folders: set[str] = set()
            for folder in folder_list:
                for folder_path in client.get_folder_with_subfolders(folder, include_subfolders):
                    if folder_path not in seen_folders:
                        seen_folders.add(folder_path)
                        folders_to_search.append(folder_path)

        # --- Fetch the user's rights once per searched folder (not once per mail) ---
        rights_by_folder = {
            folder_path: self._granted_rights(raw_rights)
            for folder_path, raw_rights in client.get_my_rights_raw_for_folders(folders_to_search).items()
        }

        # --- Determine if content should be fetched ---
        mail_iter = (
            client.search_mails_without_content(folders_to_search, criteria)
            if without_content
            else client.search_mails_with_content(folders_to_search, criteria)
        )

        # --- Collect all results ---
        all_mails: list[dict] = []
        for _folder_path, mail_dict in mail_iter:
            parsed = self._parse_mail(mail_dict)
            parsed["folder"] = mail_dict.get("folder", _folder_path)
            parsed[cs.FOLDER_RIGHTS] = dict(rights_by_folder.get(parsed["folder"], {}))
            if without_content:
                parsed.pop("contents", None)
                parsed.pop("attachments", None)
                parsed.pop("certificates", None)
                parsed.pop("mail_type_data", None)
            all_mails.append(parsed)

        # --- Post-filter by attachment_type (IMAP has no direct extension filter) ---
        # Applied as an additional AND filter regardless of search_params["operator"],
        # since it runs after the mail-server search rather than as part of the IMAP criteria.
        if search_params.get("attachment_type"):
            ext_filter = {e.lower() for e in search_params["attachment_type"]}
            all_mails = [
                m for m in all_mails
                if any(
                    att.get("extension", "").lower() in ext_filter
                    for att in m.get("attachments", [])
                )
            ]

        # --- Sort ---
        sort_by: str = collection_param.sort_by or "date"
        sort_order: str = collection_param.sort_order or "desc"
        reverse = sort_order == "desc"

        sort_key_map: dict[str, Any] = {
            "sender":    lambda m: m.get("from", {}).get("email", ""),
            "subject":   lambda m: m.get("subject", ""),
            "size":      lambda m: m.get("size", 0),
        }
        if sort_by in sort_key_map:
            all_mails.sort(key=sort_key_map[sort_by], reverse=reverse)
        else:
            # "date", "relevance" (no relevance score yet: falls back to date) and unknown values
            all_mails = self._sort_mails_by_date(all_mails, reverse)

        # --- Paginate ---
        total = len(all_mails)
        offset = collection_param.first_item
        nb_mails = collection_param.page_size
        page = all_mails[offset: offset + nb_mails]

        return page, total

    def delete_mails(self, account_id:str, folder_path: str, mail_uids: str|list[str]) -> None:
        """Delete multiple mails by UIDs in a single client session.

        The deletion behaviour is driven by the user preference
        ``SOGO_U_MAIL_DELETE_BEHAVIOR`` stored in the user's mail general settings:

        * ``MOVE_TO_TRASH_AND_EXPUNGE`` (default): move to Trash (IMAP MOVE if supported,
          otherwise copy to Trash + flag Deleted + expunge).
        * ``FLAG_DELETED_ONLY``: flag Deleted only (mail appears struck-through/greyed in UI).
        * ``EXPUNGE_ONLY``: flag Deleted + expunge, no copy to Trash.
        * ``MOVE_TO_TRASH_ONLY``: copy to Trash + flag Deleted, no expunge.

        :param account_id: The account identifier.
        :type account_id: str
        :param folder_path: The name of the folder containing the mails.
        :type folder_path: str
        :param mail_uids: A mail UID or a list of mail UIDs to delete.
        :type mail_uids: str or list[str]
        :raises RequestException: If deletion fails for any mail
        """
        move_to_trash, permanently = self._get_delete_behavior()

        client = self._open_client_for(account_id)
        client.delete_mails_by_uid(folder_path, mail_uids, move_to_trash=move_to_trash, permanently=permanently)

    def delete_draft_mail(self, account_id: str, draft_uid: str) -> None:
        """Permanently delete a draft mail without moving it to Trash.

        :param account_id: The account identifier.
        :type account_id: str
        :param draft_uid: The UID of the draft mail to delete.
        :type draft_uid: str
        :raises RequestException: If deletion fails
        """
        client = self._open_client_for(account_id)
        client.delete_mail_permanently_from_folder_type(cs.MAIL_FOLDER_DRAFT, draft_uid)

    def _open_crypto(self, mail_data: dict[str, Any], collect: bool = False) -> dict[str, Any] | None:
        """Decrypt / verify a fetched mail in place (``mail_data["mail"]`` becomes the message to display).

        :param mail_data: dict returned by the client fetch, with the raw bytes in ``raw``
        :type mail_data: dict[str, Any]
        :param collect: save the certificate of a valid S/MIME signature (see ModuleMailCrypto.open_message)
        :type collect: bool
        :return: the ``crypto`` block, None if the mail is neither signed nor encrypted
        :rtype: dict[str, Any] | None
        """
        raw = mail_data.get("raw")
        if not isinstance(raw, bytes):
            return None
        parsed = mail_data.get("mail")
        if isinstance(parsed, Message) and not ModuleMailCrypto.has_crypto(parsed):
            return None
        message, crypto_info = self.crypto.open_message(raw, mail_data.get("internal_date"), collect=collect)
        mail_data["mail"] = message
        return crypto_info

    @staticmethod
    def _apply_crypto_info(mail_detail: dict[str, Any], crypto_info: dict[str, Any] | None) -> None:
        """Add the ``crypto`` block to a parsed mail, and set ``is_signed`` / ``is_encrypted`` / ``certificates`` from it.

        :param mail_detail: parsed mail (from _parse_mail)
        :type mail_detail: dict[str, Any]
        :param crypto_info: result of ModuleMailCrypto.open_message
        :type crypto_info: dict[str, Any] | None
        """
        mail_detail["crypto"] = crypto_info
        if crypto_info is None:
            return
        mail_detail["is_signed"] = bool(crypto_info.get("signed"))
        mail_detail["is_encrypted"] = bool(crypto_info.get("encrypted"))
        signature = crypto_info.get("signature") or {}
        if signature.get("signer"):
            mail_detail["certificates"] = [signature["signer"]]

    def get_mail_detail(self, account_id: str, folder_name: str, mail_uid: str, with_rights: bool = False) -> dict[str, Any]:
        """Fetch the details of a specific mail.

        :param folder_name: The name of the folder containing the mail.
        :type folder_name: str
        :param mail_uid: The UID of the mail to fetch (int).total_count
        :type mail_uid: str
        :param with_rights: Also add ``rights``: the user's rights on the mail's folder (only the
            granted ones, snake_case named).
        :type with_rights: bool
        :raises RequestException: If fetching mail detail fails
        :return: A dictionary containing the mail details (following MailDetailSchema)
        :rtype: dict[str, Any]
        """
        client = self._open_client_for(account_id)

        # Fetch mail data using IMAP
        mail_data = client.fetch_mail(folder_name, mail_uid)

        crypto_info = self._open_crypto(mail_data, collect=True)
        mail_detail = self._parse_mail(mail_data)
        self._apply_crypto_info(mail_detail, crypto_info)
        if with_rights:
            raw_rights = client.get_my_rights_raw_for_folders([folder_name])[folder_name]
            mail_detail[cs.FOLDER_RIGHTS] = self._granted_rights(raw_rights)
        return mail_detail

    def get_mail_signer(self, account_id: str, folder_name: str, mail_uid: str) -> dict[str, Any]:
        """Describe the signer of a signed mail, from its certificate (S/MIME) or known key (PGP).

        :param account_id: The account identifier.
        :type account_id: str
        :param folder_name: The name of the folder containing the mail.
        :type folder_name: str
        :param mail_uid: The UID of the mail.
        :type mail_uid: str
        :raises RequestException: mail not found, or no signer certificate (ERROR_CRYPTO_NO_SIGNER)
        :return: protocol, signature status and certificate details (following MailSignerSchema)
        :rtype: dict[str, Any]
        """
        client = self._open_client_for(account_id)
        mail_data = client.fetch_mail(folder_name, mail_uid)
        raw = mail_data.get("raw")
        signer = self.crypto.describe_signer(raw, mail_data.get("internal_date")) if isinstance(raw, bytes) else None
        if signer is None:
            raise RequestException(err.ERROR_CRYPTO_NO_SIGNER.m, error=err.ERROR_CRYPTO_NO_SIGNER)
        return signer

    def get_mail_signer_certificate(self, account_id: str, folder_name: str, mail_uid: str) -> tuple[bytes, str, str]:
        """Certificate of the signer of a S/MIME signed mail, to download it.

        :param account_id: The account identifier.
        :type account_id: str
        :param folder_name: The name of the folder containing the mail.
        :type folder_name: str
        :param mail_uid: The UID of the mail.
        :type mail_uid: str
        :raises RequestException: mail not found, or no S/MIME signer certificate (ERROR_CRYPTO_NO_SIGNER)
        :return: (certificate as PEM, file name, mimetype)
        :rtype: tuple[bytes, str, str]
        """
        client = self._open_client_for(account_id)
        mail_data = client.fetch_mail(folder_name, mail_uid)
        raw = mail_data.get("raw")
        found = self.crypto.signer_certificate(raw, mail_data.get("internal_date")) if isinstance(raw, bytes) else None
        if found is None:
            raise RequestException(err.ERROR_CRYPTO_NO_SIGNER.m, error=err.ERROR_CRYPTO_NO_SIGNER)
        pem, email_addr = found
        return pem, f"{email_addr or 'certificate'}.pem", "application/x-pem-file"

    def open_mail_for_edit(self, account_id: str, folder_name: str, mail_uid: str) -> dict[str, Any]:
        """Open an existing mail for editing by copying it into a new tmp_draft entry.

        Fetches the raw EML of the mail identified by *mail_uid* in *folder_name*,
        appends it to the Drafts folder as a new IMAP draft, then creates a new
        tmp_draft row (respecting the per-user limit).

        :param account_id: The account identifier.
        :type account_id: str
        :param folder_name: The name of the source folder containing the mail.
        :type folder_name: str
        :param mail_uid: The UID of the mail to open for editing.
        :type mail_uid: str
        :return: Parsed mail dict augmented with a ``key`` field (the new tmp_draft key).
        :rtype: dict[str, Any]
        :raises RequestException: If fetching the mail, creating the draft, or the DB
            operation fails.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)

        client = self._open_client_for(account_id)

        try:
            raw_eml = client.fetch_mail_raw(folder_name, mail_uid)
            message = cast(EmailMessage, email_existing.message_from_string(raw_eml, policy=email.policy.default)) # type: ignore [arg-type]
            raw_draft = client.save_draft(message, uid=None)
        except RequestException:
            raise
        except Exception as ex:
            raise RequestException(err.ERROR_MAIL_EDIT_FAILED.m, error=err.ERROR_MAIL_EDIT_FAILED) from ex

        new_mail_server_uid: str = raw_draft.get("uid", "")
        new_key = tmp_draft_mngr.generate_key()
        tmp_draft_mngr.insert_locked(new_key)
        tmp_draft_mngr.release(new_key, new_mail_server_uid)

        # delete the original mail from its source folder
        try:
            client.delete_mails_by_uid(folder_name, mail_uid, move_to_trash=False, permanently=True)
        except RequestException:
            # Log the error but do not fail the whole operation, since the draft has been created successfully
            logger_mail_server.warning(
                "open_mail_for_edit: could not delete original mail uid=%s from folder '%s' after draft creation",
                mail_uid, folder_name,
            )

        # The draft stays as is on the server (encrypted if the mail was), only the answer is decrypted
        raw_draft = {**raw_draft, "raw": raw_eml.encode("utf-8", errors="surrogateescape")}
        crypto_info = self._open_crypto(raw_draft)
        parsed = self._parse_mail(raw_draft)
        self._apply_crypto_info(parsed, crypto_info)
        parsed["key"] = new_key
        return parsed

    def get_mailbox_quota(self, account_id: str) -> dict[str, Any] | None:
        """Get the quota information for a mailbox.

        Opens a mail client for the given account, retrieves the quota using
        GETQUOTAROOT on INBOX, and returns the quota data.
        Returns None if the server does not support quota for this configuration.

        :param account_id: The account identifier (cs.DEFAULT_IDENTITY_KEY_VALUE for main account)
        :type account_id: str
        :return: Dictionary containing quota info, or None if unavailable:
            {
                "storage_used": int,        # storage used in KB
                "storage_limit": int,       # storage limit in KB (0 if unlimited)
                "soft_quota_value": int,    # soft quota value from domain settings (SOGO_D_SOFT_EMAIL_QUOTA)
            }
        :rtype: dict[str, Any] | None
        """
        client = self._open_client_for(account_id)
        quota = client.get_quota()
        if quota is not None:
            quota["soft_quota_value"] = self.mail_settings.SOGO_D_SOFT_EMAIL_QUOTA
        return quota


    def export_folder_mails(self, folder_name: str) -> dict[str, Any]:
        """Export all mails in the specified folder.
        
        :param folder_name: The name of the folder
        :type folder_name: str
        :return: Export data
        :rtype: dict[str, Any]
        """
        raise NotImplementedError("Message from ModuleMail.py: export_folder_mails is not implemented yet")


    def reply_mail(self, account_id: str, folder_name: str, mail_uid: str) -> dict[str, Any]:
        """Prepare a reply draft for a specific mail.

        Steps:
        1. Fetch the original mail from IMAP and extract its ``Message-ID``,
           ``References``, ``From`` and (optionally) ``Cc`` RFC 5322 headers.
        2. Create a new empty draft in the Drafts folder.
        3. Insert a new ``tmp_draft`` row (after checking the per-user limit) with
           ``mail_server_uid`` pointing to the new draft and ``headers`` set to::

               {
                   "In-Reply-To": "<original-message-id>",
                   "References": "<previous-refs> <original-message-id>"
               }

        :param account_id: The account identifier.
        :type account_id: str
        :param folder_name: The name of the folder containing the original mail.
        :type folder_name: str
        :param mail_uid: The UID of the mail to reply to.
        :type mail_uid: str
        :param reply_all: If True, also return the Cc recipients of the original mail.
        :type reply_all: bool
        :return: Dict with ``key``, ``to`` (original sender), and optionally ``cc``.
        :rtype: dict[str, Any]
        :raises RequestException: If fetching the mail, creating the draft, or the DB
            operation fails.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)

        client = self._open_client_for(account_id)

        try:
            # --- Step 1: fetch the original mail and extract threading headers ---
            raw_eml = client.fetch_mail_raw(folder_name, mail_uid)
            original = email_existing.message_from_string(raw_eml, policy=email.policy.default) # type: ignore [arg-type]

            original_message_id: str = original.get("Message-ID", "").strip()
            original_references: str = original.get("References", "").strip()

            # RFC 5322 - headers for the new reply draft
            in_reply_to: str = original_message_id  # empty string if header absent

            if original_references and original_message_id:
                references: str = f"{original_references} {original_message_id}"
            elif original_message_id:
                # No prior References chain: this is the start of the thread.
                # Per RFC 5322, References = just the parent's Message-ID.
                # (Equals In-Reply-To — that is correct and expected for a first-level reply.)
                references = original_message_id
            else:
                # Edge case: the parent has no Message-ID.
                # Keep whatever References existed (may be empty).
                references = original_references

            threading_headers: dict = {}
            if in_reply_to:
                threading_headers["In-Reply-To"] = in_reply_to
            if references:
                threading_headers["References"] = references

            # --- Step 2: create an empty draft in the Drafts folder ---
            empty_draft_message = EmailMessage()
            raw_draft = client.save_draft(empty_draft_message, uid=None)

        except RequestException:
            raise
        except Exception as ex:
            raise RequestException(err.ERROR_MAIL_EDIT_FAILED.m, error=err.ERROR_MAIL_EDIT_FAILED) from ex

        new_mail_server_uid: str = raw_draft.get("uid", "")

        # --- Step 3: insert tmp_draft row with threading headers ---
        new_key = tmp_draft_mngr.generate_key()
        tmp_draft_mngr.insert_with_headers(new_key, new_mail_server_uid, threading_headers)

        mail_detail = self.get_mail_detail(account_id, folder_name, mail_uid)

        result: dict[str, Any] = {
            **mail_detail,
            "key": new_key,
        }
        return result


    def get_mail_raw(self, account_id: str, folder_name: str, mail_uid: str) -> dict[str, Any]:
        """Retrieve the raw content of a specific mail.
        
        :param folder_name: The name of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :return: Raw mail content as a dict with 'raw' key containing the string
        :rtype: dict[str, Any]
        :raises RequestException: If validation or manager operations fail
        """
        client = self._open_client_for(account_id)

        raw_content = client.fetch_mail_raw(folder_name, mail_uid)
        return {"raw": raw_content}


    def save_draft(self, account_id: str, mail_data: dict, key: str | None = None, close: bool = False) -> dict[str, Any]:
        """Save a mail as a draft in the account's Drafts folder, managing the tmp_draft table.

        If *key* is provided, the corresponding tmp_draft row is looked up, the owner is verified,
        the lock state is checked (409 if locked), and the existing IMAP draft is replaced.
        If *key* is absent, a new tmp_draft entry is created (after checking the per-user limit).

        The tmp_draft row is locked around the IMAP operation and unlocked afterwards.
        If *close* is True, the tmp_draft row is deleted after saving (the IMAP draft is kept).

        :param account_id: The account identifier
        :type account_id: str
        :param mail_data: Dict with draft fields (from_addr, to, subject, body, cc, bcc, return_receipt)
        :type mail_data: dict
        :param key: Optional tmp_draft key; if None a new tmp_draft is created
        :type key: str | None
        :param close: If True, delete the tmp_draft row after saving (keep the IMAP draft)
        :type close: bool
        :return: Dict with the tmp_draft key and the saved draft data
        :rtype: dict[str, Any]
        :raises RequestException: If any validation or operation fails
        """

        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)

        with tmp_draft_mngr.locked(key, wait_if_locked=False) as (resolved_key, mail_server_uid):
            client = self._open_client_for(account_id)

            # --- Fetch existing draft to preserve attachments, or start fresh ---
            message: EmailMessage
            if mail_server_uid is not None:
                folder_path = self.domain_mail_folder_name[cs.MAIL_FOLDER_DRAFT]
                raw_eml = client.fetch_mail_raw(folder_path, mail_server_uid)
                message = cast(EmailMessage, email_existing.message_from_string(raw_eml, _class=EmailMessage, policy=email.policy.default)) # type: ignore [arg-type]
            else:
                message = EmailMessage()

            # --- Update headers (replace existing ones) ---
            for header in ("From", "To", "Subject", "Cc", "Bcc", "Disposition-Notification-To", "Return-Receipt-To"):
                if header in message:
                    del message[header]

            from_addr = mail_data.get("from_addr")
            if from_addr:
                message["From"] = from_addr
            if to_list := mail_data.get("to"):
                message["To"] = ", ".join(to_list)
            if subject := mail_data.get("subject"):
                message["Subject"] = subject
            if cc := mail_data.get("cc"):
                message["Cc"] = ", ".join(cc)
            if bcc := mail_data.get("bcc"):
                message["Bcc"] = ", ".join(bcc)

            if mail_data.get("return_receipt", False) and from_addr:
                message["Disposition-Notification-To"] = from_addr  # RFC 3798
                message["Return-Receipt-To"] = from_addr             # RFC 3885

            # --- Message-ID: generate once, never overwrite ---
            if "Message-ID" not in message:
                from_addr = mail_data.get("from_addr", "")
                domain = get_domain_from_contact(from_addr)
                message["Message-ID"] = make_msgid(domain=domain)

            # --- Date: always reflect the current save time ---
            if "Date" in message:
                del message["Date"]
            message["Date"] = formatdate(localtime=True)

            # --- Update the text body while keeping attachments intact ---
            body_text = mail_data.get("body") or ""
            if message.is_multipart():
                # Replace only the text/plain body part, leave attachments untouched
                for part in message.walk():
                    if part.get_content_type() == "text/plain" and part.get_content_disposition() != "attachment":
                        part.set_content(body_text)
                        break
                else:
                    # No text/plain part found; attach one
                    message.attach(email.mime.text.MIMEText(body_text, "plain")) # type: ignore [arg-type]
            else:
                message.set_content(body_text)

            raw_draft = client.save_draft(message, mail_server_uid)
            new_mail_server_uid: str = raw_draft.get("uid", "")

            tmp_draft_mngr.release(resolved_key, new_mail_server_uid)

        if close:
            tmp_draft_mngr.delete(resolved_key)

        parsed = self._parse_mail(raw_draft)
        parsed["key"] = resolved_key
        return parsed

    @staticmethod
    def _resolve_attachment_filename(filename: str, existing_filenames: list[str]) -> str:
        """Return a unique filename by appending ``(n)`` before the extension if needed.

        If *filename* already exists in *existing_filenames*, tries ``name(1).ext``,
        ``name(2).ext``, etc. until a free name is found.

        :param filename: The desired filename.
        :type filename: str
        :param existing_filenames: List of filenames already present in the draft.
        :type existing_filenames: list[str]
        :return: A filename that does not collide with any entry in *existing_filenames*.
        :rtype: str
        """
        if filename not in existing_filenames:
            return filename

        # Split stem and extension (e.g. "pj.pdf" -> "pj", ".pdf")
        if "." in filename:
            dot_idx = filename.rfind(".")
            stem = filename[:dot_idx]
            ext = filename[dot_idx:]
        else:
            stem = filename
            ext = ""

        counter = 1
        while True:
            candidate = f"{stem}({counter}){ext}"
            if candidate not in existing_filenames:
                return candidate
            counter += 1

    def upload_attachment(self, account_id: str, filename: str, content_type: str, file_data: bytes, key: str | None = None) -> dict[str, Any]:
        """Add an attachment to the "mail in progress" draft, managing the tmp_draft table.

        If *key* is provided, the corresponding tmp_draft row is looked up, the owner is verified,
        the lock state is checked with a short polling wait (up to 2s every 100ms) before giving up (409).
        If *key* is absent, a new tmp_draft entry is created (after checking the per-user limit).

        The existing IMAP draft is fetched, the attachment is added to it, and the draft is replaced.

        :param account_id: The account identifier
        :type account_id: str
        :param filename: The attachment filename
        :type filename: str
        :param content_type: The MIME content type of the attachment (e.g. "application/pdf")
        :type content_type: str
        :param file_data: Raw bytes of the attachment
        :type file_data: bytes
        :param key: Optional tmp_draft key; if None a new tmp_draft is created
        :type key: str | None
        :return: Dict with the tmp_draft key
        :rtype: dict[str, Any]
        :raises RequestException: If any validation or operation fails
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)

        with tmp_draft_mngr.locked(key, wait_if_locked=True) as (resolved_key, mail_server_uid):
            attachments: list[str] = []
            try:
                client = self._open_client_for(account_id)

                # --- Fetch existing draft or start with an empty message ---
                message: EmailMessage
                if mail_server_uid is not None:
                    folder_path = self.domain_mail_folder_name[cs.MAIL_FOLDER_DRAFT]
                    raw_eml = client.fetch_mail_raw(folder_path, mail_server_uid)
                    # Parse directly as EmailMessage (policy=default) so we can call add_attachment() on it
                    message = cast(EmailMessage, email_existing.message_from_string(raw_eml, _class=EmailMessage, policy=email.policy.default)) # type: ignore [arg-type]
                    # Collect already-present attachment filenames for the response
                    for part in message.walk():
                        if part.get_content_disposition() == "attachment":
                            part_filename = part.get_filename()
                            if part_filename:
                                attachments.append(part_filename)
                else:
                    message = EmailMessage()

                # --- Resolve filename conflicts ---
                filename = self._resolve_attachment_filename(filename, attachments)

                # --- Message-ID: generate once, never overwrite ---
                if "Message-ID" not in message:
                    domain = get_domain_from_mail(self.user.mail)
                    message["Message-ID"] = make_msgid(domain=domain)

                # --- Date: always reflect the current upload time ---
                if "Date" in message:
                    del message["Date"]
                message["Date"] = formatdate(localtime=True)

                # --- Add the new attachment directly to the existing message ---
                maintype, subtype = content_type.split("/", 1) if "/" in content_type else ("application", "octet-stream")
                message.add_attachment(file_data, maintype=maintype, subtype=subtype, filename=filename)
                #attachments.append(filename)

                raw_draft = client.save_draft(message, mail_server_uid)
                new_mail_server_uid: str = raw_draft.get("uid", "")
            except Exception as ex:
                if not isinstance(ex, RequestException):
                    raise RequestException(err.ERROR_TMP_DRAFT_ATTACHMENT_FAILED.m, error=err.ERROR_TMP_DRAFT_ATTACHMENT_FAILED) from ex
                raise

            tmp_draft_mngr.release(resolved_key, new_mail_server_uid)

        return {
            "key": resolved_key,
            "filename": filename
        }

    def delete_attachment(self, account_id: str, key: str, filename: str) -> None:
        """Remove an attachment from the IMAP draft linked to *key*.

        The existing draft is fetched, the attachment matching *filename* is removed
        from the MIME tree in-place (preserving multipart/alternative, inline parts, CIDs…),
        and the draft is replaced. The tmp_draft row is updated with the new mail_server_uid.

        :param account_id: The account identifier.
        :type account_id: str
        :param key: The tmp_draft key.
        :type key: str
        :param filename: The filename of the attachment to remove.
        :type filename: str
        :raises RequestException: If the key is invalid, attachment not found, or IMAP operation fails.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)

        with tmp_draft_mngr.locked(key, wait_if_locked=False) as (resolved_key, mail_server_uid):
            try:
                if mail_server_uid is None:
                    raise RequestException(err.ERROR_TMP_DRAFT_ATTACHMENT_NOT_FOUND.m, error=err.ERROR_TMP_DRAFT_ATTACHMENT_NOT_FOUND)

                client = self._open_client_for(account_id)
                folder_path = self.domain_mail_folder_name[cs.MAIL_FOLDER_DRAFT]
                raw_eml = client.fetch_mail_raw(folder_path, mail_server_uid)
                message = cast(EmailMessage, email_existing.message_from_string(raw_eml, policy=email.policy.default)) # type: ignore [arg-type]

                if not self._remove_attachment_from_message(message, filename):
                    raise RequestException(err.ERROR_TMP_DRAFT_ATTACHMENT_NOT_FOUND.m, error=err.ERROR_TMP_DRAFT_ATTACHMENT_NOT_FOUND)

                raw_draft = client.save_draft(message, mail_server_uid)
                new_mail_server_uid: str = raw_draft.get("uid", "")
            except Exception as ex:
                if not isinstance(ex, RequestException):
                    raise RequestException(err.ERROR_TMP_DRAFT_DELETE_ATTACHMENT_FAILED.m, error=err.ERROR_TMP_DRAFT_DELETE_ATTACHMENT_FAILED) from ex
                raise

            tmp_draft_mngr.release(resolved_key, new_mail_server_uid)

    @staticmethod
    def _remove_attachment_from_message(message: Message, filename: str) -> bool:
        """Recursively remove the first attachment part matching *filename* from the MIME tree.

        Operates in-place on *message*, preserving the entire original MIME structure
        (multipart/alternative, inline parts, CIDs, nested multipart containers, etc.).
        Only the target attachment leaf is removed from its parent's payload list.

        :param message: The parsed email message to modify.
        :type message: email.message.Message
        :param filename: The attachment filename to remove.
        :type filename: str
        :return: True if the attachment was found and removed, False otherwise.
        :rtype: bool
        """
        if not message.is_multipart():
            return False

        payload = message.get_payload()
        if isinstance(payload, list):
            for i, part in enumerate(payload):
                if part.get_content_disposition() == "attachment" and part.get_filename() == filename:
                    del payload[i]
                    message.set_payload(payload)
                    return True
                if part.is_multipart() and ModuleMail._remove_attachment_from_message(part, filename):
                    return True
        else:
            raise BugException(f"Unexpected result of message.get_payload(), expected list and get: '{type(payload)}'")

        return False

    def get_attachments_from_tmp_draft(self, account_id: str, key: str) -> list[dict]:
        """Retrieve attachments stored in the IMAP draft linked to *key*.

        Fetches the raw EML from the Drafts folder for the given tmp_draft key and
        extracts all attachment parts (content-disposition: attachment).

        :param account_id: The account identifier used to open the IMAP client.
        :type account_id: str
        :param key: The tmp_draft key to look up.
        :type key: str
        :return: List of attachment dicts with keys ``filename``, ``data``
            (raw bytes) and ``content_type``.
        :rtype: list[dict]
        :raises RequestException: If the tmp_draft row is not found, the owner
            doesn't match, or the IMAP fetch fails.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)
        _key, row_owner, mail_server_uid, _locked = tmp_draft_mngr.fetch_row(key)
        tmp_draft_mngr.check_owner(row_owner)

        if not mail_server_uid:
            return []

        client = self._open_client_for(account_id)
        folder_path = self.domain_mail_folder_name[cs.MAIL_FOLDER_DRAFT]
        raw_eml = client.fetch_mail_raw(folder_path, mail_server_uid)
        message = email_existing.message_from_string(raw_eml, policy=email.policy.default) # type: ignore [arg-type]

        attachments: list[dict] = []
        for part in message.walk():
            if part.get_content_disposition() == "attachment":
                filename = part.get_filename() or "attachment"
                data = part.get_payload(decode=True)
                content_type = part.get_content_type() or "application/octet-stream"
                attachments.append({
                    "filename": filename,
                    "data": data,
                    "content_type": content_type,
                })
        return attachments

    def download_draft_attachment(self, account_id: str, key: str, filename: str) -> tuple[Any, str]:
        """Download a single attachment from the IMAP draft linked to *key*.

        Fetches the raw EML from the Drafts folder for the given tmp_draft key,
        walks the MIME tree and returns the raw bytes and content-type of the
        first part whose filename matches *filename*.

        :param account_id: The account identifier used to open the IMAP client.
        :type account_id: str
        :param key: The tmp_draft key to look up.
        :type key: str
        :param filename: The attachment filename to retrieve.
        :type filename: str
        :return: Tuple of (raw bytes, content_type string).
        :rtype: tuple[bytes, str]
        :raises RequestException: If the tmp_draft row is not found, the owner
            doesn't match, the attachment is not found, or the IMAP fetch fails.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)
        _key, row_owner, mail_server_uid, _locked = tmp_draft_mngr.fetch_row(key)
        tmp_draft_mngr.check_owner(row_owner)

        if not mail_server_uid:
            raise RequestException(err.ERROR_TMP_DRAFT_ATTACHMENT_NOT_FOUND.m, error=err.ERROR_TMP_DRAFT_ATTACHMENT_NOT_FOUND)

        client = self._open_client_for(account_id)
        folder_path = self.domain_mail_folder_name[cs.MAIL_FOLDER_DRAFT]
        raw_eml = client.fetch_mail_raw(folder_path, mail_server_uid)
        message = email_existing.message_from_string(raw_eml, policy=email.policy.default) # type: ignore [arg-type]

        for part in message.walk():
            if part.get_content_disposition() == "attachment" and part.get_filename() == filename:
                data = part.get_payload(decode=True)
                content_type = part.get_content_type() or "application/octet-stream"
                return data, content_type

        raise RequestException(err.ERROR_TMP_DRAFT_ATTACHMENT_NOT_FOUND.m, error=err.ERROR_TMP_DRAFT_ATTACHMENT_NOT_FOUND)

    def validate_tmp_draft_key(self, key: str) -> None:
        """Validate that a tmp_draft key exists and belongs to the current user, and is not locked.

        :param key: The tmp_draft key to validate.
        :type key: str
        :raises RequestException: 404 if key not found, 401 if owner mismatch, 409 if locked.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)
        _key, row_owner, _uid, row_locked = tmp_draft_mngr.fetch_row(key)
        tmp_draft_mngr.check_owner(row_owner)
        if row_locked:
            raise RequestException(err.ERROR_TMP_DRAFT_LOCKED.m, error=err.ERROR_TMP_DRAFT_LOCKED)

    def get_headers_from_tmp_draft(self, key: str) -> dict:
        """Return the RFC 5322 headers stored in the tmp_draft row identified by *key*.

        :param key: The tmp_draft key.
        :type key: str
        :return: Dict of headers to inject (e.g. ``{"In-Reply-To": "...", "References": "..."}``)
            or an empty dict when no headers are stored.
        :rtype: dict
        :raises RequestException: 404 if key not found, 401 if owner mismatch.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)
        _key, row_owner, _uid, _locked = tmp_draft_mngr.fetch_row(key)
        tmp_draft_mngr.check_owner(row_owner)
        return tmp_draft_mngr.fetch_headers(key)

    def delete_tmp_draft(self, key: str, account_id: str | None = None) -> None:
        """Delete a tmp_draft row by key, and remove the associated IMAP draft if present.

        If *account_id* is provided and the tmp_draft row contains a mail_server_uid,
        the corresponding draft is deleted from the IMAP Drafts folder before the DB row
        is removed.

        :param key: The tmp_draft key to delete.
        :type key: str
        :param account_id: Optional account identifier used to open the IMAP client and
            delete the draft from the Drafts folder.
        :type account_id: str | None
        :raises RequestException: If deletion fails.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)

        if account_id is not None:
            try:
                _key, _owner, mail_server_uid, _locked = tmp_draft_mngr.fetch_row(key)
                if mail_server_uid:
                    client = self._open_client_for(account_id)
                    client.delete_mail_permanently_from_folder_type(cs.MAIL_FOLDER_DRAFT, mail_server_uid)
            except RequestException:
                logger_mail_server.warning("Failed to delete IMAP draft for uid %s", mail_server_uid)

        tmp_draft_mngr.delete(key)

    def delete_draft_and_tmp(self, account_id: str, key: str) -> None:
        """Delete the IMAP draft and its tmp_draft row.

        If the tmp_draft is locked, raises 409 immediately.

        :param account_id: The account identifier.
        :type account_id: str
        :param key: The tmp_draft key.
        :type key: str
        :raises RequestException: 404 if not found, 401 if wrong owner, 409 if locked.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)
        _key, row_owner, mail_server_uid, row_locked = tmp_draft_mngr.fetch_row(key)
        tmp_draft_mngr.check_owner(row_owner)
        if row_locked:
            raise RequestException(err.ERROR_TMP_DRAFT_LOCKED.m, error=err.ERROR_TMP_DRAFT_LOCKED)

        if mail_server_uid:
            try:
                client = self._open_client_for(account_id)
                client.delete_mail_permanently_from_folder_type(cs.MAIL_FOLDER_DRAFT, mail_server_uid)
            except RequestException:
                logger_mail_server.warning("Failed to delete IMAP draft for uid %s on delete endpoint", mail_server_uid)

        tmp_draft_mngr.delete(key)

    def close_draft(self, key: str) -> None:
        """Remove the tmp_draft row without deleting the IMAP draft.

        The mail will remain in the Draft folder and the user can resume editing from there.

        :param key: The tmp_draft key.
        :type key: str
        :raises RequestException: 404 if not found, 401 if wrong owner, 409 if locked.
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)
        _key, row_owner, _uid, row_locked = tmp_draft_mngr.fetch_row(key)
        tmp_draft_mngr.check_owner(row_owner)
        if row_locked:
            raise RequestException(err.ERROR_TMP_DRAFT_LOCKED.m, error=err.ERROR_TMP_DRAFT_LOCKED)
        tmp_draft_mngr.delete(key)

    def list_current_drafts(self) -> list[dict]:
        """Return all tmp_draft entries owned by the current user.

        :return: List of dicts with ``key``, ``mail_server_uid``, ``locked``.
        :rtype: list[dict]
        """
        tmp_draft_mngr = TmpDraftManager(self._get_db(), self.user.uid)
        return tmp_draft_mngr.list_all()

    def save_mail_to_folder(self, account_id: str, message: EmailMessage, folder_type: str) -> None:
        """Append an already-built email message to a folder identified by its type.

        :param account_id: The account identifier
        :type account_id: str
        :param message: The email message to save.
        :type message: EmailMessage
        :param folder_type: The folder type constant to save into (e.g. cs.MAIL_FOLDER_SENT).
        :type folder_type: str
        :raises RequestException: If the operation fails.
        """
        client = self._open_client_for(account_id)
        client.save_mail_to_folder(message, folder_type)

    def perform_mail_action(self, account_id:str, folder_name: str, mail_uid: str, action_data: dict) -> dict[str, Any]:
        """Perform an action on a specific mail.
        
        :param folder_name: The name of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :param action_data: dictionary containing 'action' and optional 'data' fields
        :type action_data: dict[str, Any]
        :return: Result of the action
        :rtype: dict[str, Any]
        :raises RequestException: If validation or manager operations fail
        """
        action: str = action_data["action"]
        # null if not provided
        data = action_data.get("data")

        client = self._open_client_for(account_id)

        if action == "tag":
            return self._action_tag(client, folder_name, mail_uid, data)
        elif action == "untag":
            return self._action_untag(client, folder_name, mail_uid, data)
        elif action == "move":
            return self._action_move(client, folder_name, mail_uid, data)
        elif action == "spam":
            return self._action_spam(client, folder_name, mail_uid)
        elif action == "ham":
            return self._action_ham(client, folder_name, mail_uid)
        elif action == "copy":
            return self._action_copy(client, folder_name, mail_uid, data)
        elif action == "delete":
            return self._action_delete(client, folder_name, mail_uid, account_id=account_id)
        elif action == "illegal":
            return self._action_illegal(client, folder_name, mail_uid)
        elif action == "phishing":
            return self._action_phishing(client, folder_name, mail_uid)
        else:
            raise RequestException(f"Invalid action: {action}", err.ERROR_INVALID_ACTION)

    def perform_mail_batch_action(self, account_id: str, folder_name: str, batch_action_data: dict) -> dict[str, Any]:
        """Perform an action on multiple mails at once, in a single IMAP round-trip when possible.

        :param account_id: The account identifier
        :type account_id: str
        :param folder_name: The name of the folder containing the mails
        :type folder_name: str
        :param batch_action_data: dictionary containing 'uids', 'action' and optional 'data' fields
        :type batch_action_data: dict[str, Any]
        :return: Result of the action
        :rtype: dict[str, Any]
        :raises RequestException: If validation or manager operations fail
        """
        action: str = batch_action_data["action"]
        mail_uids: list = [str(uid) for uid in batch_action_data["uids"]]
        # null if not provided
        data = batch_action_data.get("data")

        client = self._open_client_for(account_id)
        return self._dispatch_batch_action(client, account_id, folder_name, mail_uids, action, data)

    def perform_folder_batch_action(self, account_id: str, folder_name: str, batch_action_data: dict) -> dict[str, Any]:
        """Perform an action on every mail of a folder at once, without listing their UIDs.

        The whole folder is targeted with a single UID range (see ``get_folder_uid_range``),
        then the action is applied exactly as ``perform_mail_batch_action`` does.
        Mails arriving in the folder while the action runs are not affected.

        :param account_id: The account identifier
        :type account_id: str
        :param folder_name: The name of the folder containing the mails
        :type folder_name: str
        :param batch_action_data: dictionary containing 'action' and optional 'data' fields
        :type batch_action_data: dict[str, Any]
        :return: Result of the action, ``mail_uid`` being the UID range processed (None if the folder is empty)
        :rtype: dict[str, Any]
        :raises RequestException: If validation or manager operations fail
        """
        action: str = batch_action_data["action"]
        # null if not provided
        data = batch_action_data.get("data")

        client = self._open_client_for(account_id)
        uid_range = client.get_folder_uid_range(folder_name)
        if uid_range is None:
            logger_mail_server.debug("perform_folder_batch_action: folder '%s' is empty, nothing to do for action '%s'", folder_name, action)
            return {"action": action, "mail_uid": None}

        return self._dispatch_batch_action(client, account_id, folder_name, uid_range, action, data)

    def _dispatch_batch_action(
        self, client: ClientMailServer, account_id: str, folder_name: str, mail_uids: str|list[str], action: str, data: Any
    ) -> dict[str, Any]:
        """Apply a batch action on mails of a folder with an already opened client.

        :param mail_uids: A list of UIDs, or a UID set string (e.g. ``"1:4391"``)
        :type mail_uids: str|list[str]
        :raises RequestException: If the action is invalid, or validation or manager operations fail
        """
        if action == "tag":
            return self._action_tag(client, folder_name, mail_uids, data)
        elif action == "untag":
            return self._action_untag(client, folder_name, mail_uids, data)
        elif action == "move":
            return self._action_move(client, folder_name, mail_uids, data)
        elif action == "spam":
            return self._action_spam(client, folder_name, mail_uids)
        elif action == "ham":
            return self._action_ham(client, folder_name, mail_uids)
        elif action == "copy":
            return self._action_copy(client, folder_name, mail_uids, data)
        elif action == "delete":
            return self._action_delete(client, folder_name, mail_uids, account_id=account_id)
        elif action == "illegal":
            return self._action_illegal(client, folder_name, mail_uids)
        elif action == "phishing":
            return self._action_phishing(client, folder_name, mail_uids)
        else:
            raise RequestException(f"Invalid action: {action}", err.ERROR_INVALID_ACTION)

    def perform_mailbox_batch_action(self, account_id: str, batch_action_data: dict) -> dict[str, Any]:
        """Perform an action on multiple mails spanning multiple folders of the same account.

        Loops over ``perform_mail_batch_action`` for each folder listed in ``uids``. A failure on
        one folder is recorded in ``errors`` but does not prevent the remaining folders from being
        processed.

        :param account_id: The account identifier
        :type account_id: str
        :param batch_action_data: dictionary containing 'uids' (folder name -> list of uids),
            'action' and optional 'data' fields
        :type batch_action_data: dict[str, Any]
        :return: Dict with the action, the per-folder results, and the per-folder errors
        :rtype: dict[str, Any]
        """
        action: str = batch_action_data["action"]
        data = batch_action_data.get("data")
        uids_by_folder: dict = batch_action_data["uids"]

        results: dict[str, Any] = {}
        errors: dict[str, str] = {}

        for folder_name, uids in uids_by_folder.items():
            try:
                results[folder_name] = self.perform_mail_batch_action(account_id, folder_name, {"uids": uids, "action": action, "data": data})
            except RequestException as ex:
                logger_mail_server.warning("perform_mailbox_batch_action: action '%s' failed for folder '%s': %s", action, folder_name, str(ex))
                errors[folder_name] = ex.error.c

        return {"action": action, "results": results, "errors": errors}

    def download_attachment(self, account_id: str, folder_name: str, mail_uid: str, filename: str) -> tuple[bytes, str]:
        """Download a specific attachment from a mail.

        :param account_id: The account identifier.
        :type account_id: str
        :param folder_name: The name of the folder containing the mail.
        :type folder_name: str
        :param mail_uid: The UID of the mail.
        :type mail_uid: str
        :param filename: The filename of the attachment to retrieve.
        :type filename: str
        :return: A tuple of (attachment bytes, content_type).
        :rtype: tuple[bytes, str]
        :raises RequestException: If the mail or attachment is not found, or the operation fails.
        """
        client = self._open_client_for(account_id)
        try:
            return client.fetch_attachment(folder_name, mail_uid, filename)
        except RequestException as ex:
            if ex.error is not err.ERROR_MAIL_ATTACHMENT_NOT_FOUND:
                raise
            # Maybe inside an encrypted mail: decrypt it (in memory only) and look again
            mail_data = client.fetch_mail(folder_name, mail_uid)
            crypto_info = self._open_crypto(mail_data)
            if not crypto_info or not crypto_info.get("decrypted"):
                raise
            attachment = self._find_attachment(mail_data["mail"], filename)
            if attachment is None:
                raise
            return attachment

    @staticmethod
    def _find_attachment(message: Message, filename: str) -> tuple[bytes, str] | None:
        """Find an attachment by the name it is listed under (see iter_named_parts and _parse_mail):
        filename, Content-ID of an inline image, or name built for the calendar part of an invitation.

        :return: (data, content type) or None
        :rtype: tuple[bytes, str] | None
        """
        part = find_named_part(message, filename)
        if part is None:
            invitation_part = next((
                candidate for candidate in message.walk()
                if candidate.get_content_type() in cs.MAIL_ICS_CONTENT_TYPES
                and not candidate.get_filename()
                and "attachment" not in str(candidate.get("Content-Disposition", "")).lower()
            ), None)
            if invitation_part is not None \
                    and filename == get_invitation_filename(invitation_part.get_payload(decode=True) or b""):  # type: ignore [arg-type]
                part = invitation_part
        payload = part.get_payload(decode=True) if part is not None else None
        if part is None or not isinstance(payload, bytes):
            return None
        return payload, part.get_content_type()

    def download_mail(self, account_id: str, folder_name: str, mail_uid: str, download_format: str) -> BytesIO:
        """Download a specific mail as .eml or .zip.

        :param account_id: The account identifier
        :type account_id: str
        :param folder_name: The name of the folder containing the mail
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail
        :type mail_uid: str
        :param download_format: The download format ('eml' or 'zip')
        :type download_format: str
        :return: A BytesIO buffer containing the mail file
        :rtype: BytesIO
        :raises RequestException: If fetching the mail fails
        """
        client = self._open_client_for(account_id)

        if download_format == "zip":
            return self._action_zip(client, folder_name, mail_uid)
        else:
            return self._action_download(client, folder_name, mail_uid)

    def download_mails(self, account_id: str, uids_by_folder: dict[str, list], folder_subdirs: bool = True) -> BytesIO:
        """Download several mails, possibly spanning several folders, as a single .zip of .eml files.

        Unlike the other batch actions, a failure on any mail (e.g. unknown UID) fails the whole
        download: a partial archive would silently miss mails.

        :param account_id: The account identifier
        :type account_id: str
        :param uids_by_folder: Mapping of folder name -> list of mail UIDs to download
        :type uids_by_folder: dict[str, list]
        :param folder_subdirs: Whether to group the .eml files by folder inside the archive
        :type folder_subdirs: bool
        :return: A BytesIO buffer containing the zip archive
        :rtype: BytesIO
        :raises RequestException: If fetching a mail or creating the archive fails
        """
        client = self._open_client_for(account_id)
        uids = {folder_name: [str(uid) for uid in mail_uids] for folder_name, mail_uids in uids_by_folder.items()}
        return self._build_eml_zip(client, uids, folder_subdirs=folder_subdirs)

    def _action_tag(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str], tags: Any) -> dict[str, Any]:
        """Add custom flags/tags to a mail or a list of mails.

        :param folder_name: The name of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them
        :type mail_uid: str|list[str]
        :param tags: List of tags to add or a single tag string
        :type tags: Any
        :return: Result with added tags
        :rtype: dict[str, Any]
        :raises RequestException: If tags data is missing or invalid
        """
        if not tags:
            raise RequestException("Missing tags data for tag action", err.ERROR_MISSING_ACTION_DATA)

        # Normalize tags to list
        if isinstance(tags, str):
            tag_list = [tags]
        elif isinstance(tags, list):
            tag_list = tags
        else:
            raise RequestException("Tags must be a string or list of strings", err.ERROR_MISSING_ACTION_DATA)

        # IMAP flags are atoms and cannot contain spaces/special chars; encode (reversibly) before sending
        encoded_tags = [encode_imap_tag(tag) for tag in tag_list]

        client.add_flags_to_mail(folder_name, mail_uid, encoded_tags)

        return {"action": "tag", "mail_uid": mail_uid, "tags_added": tag_list}

    def _action_untag(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str], tags: Any) -> dict[str, Any]:
        """Remove custom flags/tags from a mail or a list of mails.

        :param folder_name: The name of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them
        :type mail_uid: str|list[str]
        :param tags: List of tags to remove or a single tag string
        :type tags: Any
        :return: Result with removed tags
        :rtype: dict[str, Any]
        :raises RequestException: If tags data is missing or invalid
        """
        if not tags:
            raise RequestException("Missing tags data for untag action", err.ERROR_MISSING_ACTION_DATA)

        # Normalize tags to list
        if isinstance(tags, str):
            tag_list = [tags]
        elif isinstance(tags, list):
            tag_list = tags
        else:
            raise RequestException("Tags must be a string or list of strings", err.ERROR_MISSING_ACTION_DATA)

        # IMAP flags are atoms and cannot contain spaces/special chars; encode (reversibly) before sending
        encoded_tags = [encode_imap_tag(tag) for tag in tag_list]

        client.remove_flags_to_mail(folder_name, mail_uid, encoded_tags)

        return {"action": "untag", "mail_uid": mail_uid, "tags_removed": tag_list}

    def _action_move(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str], destination: Any) -> dict[str, Any]:
        """Move a mail or a list of mails to another folder.

        :param folder_name: The name of the source folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them
        :type mail_uid: str|list[str]
        :param destination: The destination folder name
        :type destination: Any
        :return: Result with moved mail info
        :rtype: dict[str, Any]
        :raises RequestException: If destination is missing or invalid
        """
        if not destination or not isinstance(destination, str):
            raise RequestException("Missing or invalid destination folder for move action", err.ERROR_MISSING_ACTION_DATA)

        client.move_mail_to_mailbox(folder_name, mail_uid, destination)

        return {"action": "move", "mail_uid": mail_uid, "from_folder": folder_name, "to_folder": destination}

    def _action_spam(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str]) -> dict[str, Any]:
        """Mark a mail or a list of mails as spam and move them to the Junk folder.

        :param folder_name: The name of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them
        :type mail_uid: str|list[str]
        :return: Result with spam action info
        :rtype: dict[str, Any]
        :raises RequestException: If operation fails
        """
        junk_folder = self.domain_mail_folder_name.get(cs.MAIL_FOLDER_JUNK, "Junk")
        client.move_mail_to_mailbox(folder_name, mail_uid, junk_folder, create_dest=True)
        return {"action": "spam", "mail_uid": mail_uid, "moved_to": junk_folder}

    def _action_ham(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str]) -> dict[str, Any]:
        """Mark a mail or a list of mails of the Junk folder as ham (not spam), move them to INBOX
        and permanently remove them from the Junk folder.

        :param folder_name: The name of the folder, must be of type MAIL_FOLDER_JUNK
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them
        :type mail_uid: str|list[str]
        :return: Result with ham action info
        :rtype: dict[str, Any]
        :raises RequestException: If folder_name is not of type MAIL_FOLDER_JUNK, or if operation fails
        """
        junk_folder = self.domain_mail_folder_name.get(cs.MAIL_FOLDER_JUNK, "Junk")
        if folder_name != junk_folder:
            raise RequestException(f"Action 'ham' is only allowed on the Junk folder ('{junk_folder}'), not on '{folder_name}'", err.ERROR_INVALID_ACTION)

        inbox_folder = self.domain_mail_folder_name.get(cs.MAIL_FOLDER_INBOX, "INBOX")
        client.move_mail_to_mailbox(folder_name, mail_uid, inbox_folder)

        return {"action": "ham", "mail_uid": mail_uid, "moved_to": inbox_folder}

    def _action_illegal(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str]) -> dict[str, Any]:
        """Report a mail or a list of mails as illegal content and move them to the Junk folder
        (no Trash copy).

        :param folder_name: The name of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them
        :type mail_uid: str|list[str]
        :return: Result with illegal action info
        :rtype: dict[str, Any]
        :raises RequestException: If operation fails
        """
        junk_folder = self.domain_mail_folder_name.get(cs.MAIL_FOLDER_JUNK, "Junk")
        client.move_mail_to_mailbox(folder_name, mail_uid, junk_folder, create_dest=True)
        return {"action": "illegal", "mail_uid": mail_uid, "moved_to": junk_folder}

    def _action_phishing(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str]) -> dict[str, Any]:
        """Report a mail or a list of mails as phishing and move them to the Junk folder
        (no Trash copy).

        :param folder_name: The name of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them
        :type mail_uid: str|list[str]
        :return: Result with phishing action info
        :rtype: dict[str, Any]
        :raises RequestException: If operation fails
        """
        junk_folder = self.domain_mail_folder_name.get(cs.MAIL_FOLDER_JUNK, "Junk")
        client.move_mail_to_mailbox(folder_name, mail_uid, junk_folder, create_dest=True)
        return {"action": "phishing", "mail_uid": mail_uid, "moved_to": junk_folder}

    def _action_copy(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str], destination: Any) -> dict[str, Any]:
        """Copy a mail or a list of mails to another folder.

        :param folder_name: The name of the source folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them
        :type mail_uid: str|list[str]
        :param destination: The destination folder name
        :type destination: Any
        :return: Result with copied mail info
        :rtype: dict[str, Any]
        :raises RequestException: If destination is missing or invalid
        """
        if not destination or not isinstance(destination, str):
            raise RequestException("Missing or invalid destination folder for copy action", err.ERROR_MISSING_ACTION_DATA)

        client.copy_mail_to_mailbox(folder_name, mail_uid, destination)

        return {"action": "copy", "mail_uid": mail_uid, "from_folder": folder_name, "to_folder": destination}

    def _action_delete(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str], account_id: str) -> dict[str, Any]:
        """Delete a mail or a list of mails, honoring the user's ``SOGO_U_MAIL_DELETE_BEHAVIOR`` preference.

        Reuses the same behaviour as :meth:`delete_mails` (move to Trash / flag deleted / expunge,
        depending on the user preference), on an already opened client.

        :param folder_name: The name of the folder
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them
        :type mail_uid: str|list[str]
        :param account_id: The account identifier
        :type account_id: str
        :return: Result with deleted mail info
        :rtype: dict[str, Any]
        :raises RequestException: If deletion fails
        """
        move_to_trash, permanently = self._get_delete_behavior()

        client.delete_mails_by_uid(folder_name, mail_uid, move_to_trash=move_to_trash, permanently=permanently)

        return {"action": "delete", "mail_uid": mail_uid, "from_folder": folder_name}

    def _action_download(self, client: ClientMailServer, folder_name: str, mail_uid: str) -> BytesIO:
        """Download a mail as raw .eml bytes.

        :param folder_name: The name of the folder containing the mail.
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail.
        :type mail_uid: str
        :return: A tuple of (raw .eml bytes, suggested filename).
        :rtype: Tuple[bytes, str]
        :raises RequestException: If fetching the mail fails.
        """
        mail_str = client.fetch_mail_raw(folder_name, mail_uid)
        return BytesIO(mail_str.encode())

    def _action_zip(self, client: ClientMailServer, folder_name: str, mail_uid: str|list[str]) -> BytesIO:
        """Download a mail or a list of mails as a .zip archive containing one .eml file per mail.

        :param folder_name: The name of the folder containing the mail(s).
        :type folder_name: str
        :param mail_uid: The unique identifier of the mail, or a list of them.
        :type mail_uid: str|list[str]
        :return: A BytesIO buffer containing the zip archive.
        :rtype: BytesIO
        :raises RequestException: If fetching or zipping the mail(s) fails.
        """
        mail_uids = [mail_uid] if isinstance(mail_uid, str) else mail_uid
        return self._build_eml_zip(client, {folder_name: mail_uids}, folder_subdirs=False)

    def _build_eml_zip(self, client: ClientMailServer, uids_by_folder: dict[str, list[str]], folder_subdirs: bool) -> BytesIO:
        """Build a .zip archive containing one .eml file per mail.

        Each mail is stored as ``mail_<uid>.eml``. When ``folder_subdirs`` is True, the file is placed
        under a directory named after its folder (``<folder>/mail_<uid>.eml``) so that mails sharing
        the same UID in different folders do not collide.

        :param uids_by_folder: Mapping of folder name -> list of mail UIDs to put in the archive.
        :type uids_by_folder: dict[str, list[str]]
        :param folder_subdirs: Whether to group the .eml files by folder inside the archive.
        :type folder_subdirs: bool
        :return: A BytesIO buffer containing the zip archive.
        :rtype: BytesIO
        :raises RequestException: If fetching a mail or creating the archive fails.
        """
        zip_buffer = BytesIO()
        try:
            with zipfile.ZipFile(zip_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                for folder_name, mail_uids in uids_by_folder.items():
                    # dict.fromkeys: drop duplicated uids while keeping order (avoids duplicate zip entries)
                    unique_uids = list(dict.fromkeys(mail_uids))
                    # single FETCH per folder for all its mails
                    raw_mails = client.fetch_mails_raw(folder_name, unique_uids)
                    for mail_uid in unique_uids:
                        eml_filename = f"mail_{mail_uid}.eml"
                        if folder_subdirs:
                            eml_filename = f"{folder_name}/{eml_filename}"
                        zf.writestr(eml_filename, raw_mails[mail_uid])
            zip_buffer.seek(0)
        except (OSError, zipfile.BadZipFile) as e:
            raise RequestException(f"Failed to create zip archive for mails {uids_by_folder}: {e}", err.ERROR_MAIL_ZIP_FAILED) from e

        return zip_buffer


    def empty_folder(self, account_id: str, folder_path: str) -> dict[str, int]:
        """Completely empty a folder by permanently deleting all mails.

        Only allowed for TRASH and JUNK folders. This operation is irreversible.

        :param account_id: The account identifier ("0" for main, hash for external)
        :type account_id: str
        :param folder_path: The path of the folder to empty
        :type folder_path: str
        :return: dict with count of mails permanently deleted
        :rtype: dict[str, int]
        :raises RequestException: If folder type is not TRASH or JUNK
        :raises RequestException: If connection or manager operations fail
        """
        client = self._open_client_for(account_id)
        
        # Get folder details to check type
        folder_details = client.get_one_folder(folder_path)
        folder_type = folder_details.get("type", "").upper()
        
        # Only allow emptying TRASH and JUNK folders
        if folder_type not in (cs.MAIL_FOLDER_TRASH, cs.MAIL_FOLDER_JUNK):
            raise RequestException(
                f"Folder type '{folder_type}' cannot be emptied. Only TRASH and JUNK folders can be emptied.",
                error=err.ERROR_FOLDER_CANNOT_EMPTY
            )
        
        mails_deleted = client.empty_folder(folder_path)
        logger_mail_server.info("Successfully emptied folder '%s', permanently deleted %d message(s)", folder_path, mails_deleted)
        return {"mails_deleted": mails_deleted}

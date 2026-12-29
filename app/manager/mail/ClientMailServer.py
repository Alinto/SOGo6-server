from abc import ABCMeta, abstractmethod
from typing import Any, Iterator
from email.message import EmailMessage

from app.utils import constants as cs

class ClientMailServer(metaclass=ABCMeta):
    """
    Abstract class for mail clients.
    All mail clients should inherit from this class and implement its methods.
    """
    def __init__(self) -> None:
        """
        Just set a param to tell if the client needs to authenticate or not
        """
        self.connected = False
        self.authenticated = False

    @staticmethod
    def parse_fields_param(fields: str | None, fields_action: str | None) -> dict[str, bool]:
        """Parse the generic "fields"/"fields_action" query params (see CollectionPaginateArgs)
        into flags telling the caller how mails should be fetched.

        This centralizes the handling of every field name that impacts *how* mails are
        fetched from the mail server (as opposed to fields that are simply stripped from
        the already-built response). For now one field name is recognized:

        * ``"contents"``: whether the mail content (body, attachments, ...) should be fetched.
          Fetching content is a heavy operation, both for the mail server and for this API.

        ``"contents"`` is present by default (opt-out): with ``fields_action == "include"`` it
        must be explicitly listed to stay on; with ``fields_action == "exclude"`` it is turned
        off only if listed.

        When ``fields`` is empty/None, the default value is used: fetch content.

        :param fields: Comma separated list of field names, or None.
        :type fields: str | None
        :param fields_action: "include" or "exclude".
        :type fields_action: str | None
        :return: dict with key "with_content"
        :rtype: dict[str, bool]
        """
        requested: set[str] = set(fields.split(",")) if fields else set()

        if not requested:
            return {"with_content": True}

        if fields_action == "include":
            with_content = cs.MAIL_FIELD_CONTENTS in requested
        else:
            with_content = cs.MAIL_FIELD_CONTENTS not in requested

        return {"with_content": with_content}

    @abstractmethod
    def build_search_criteria(self, search_params: dict, deleted: bool) -> Any:
        """Build a protocol-specific search criteria object/string from the generic,
        protocol-agnostic ``search_params`` dict (as validated by MailboxSearchSchema).

        This keeps every bit of protocol-specific search syntax (IMAP SEARCH syntax,
        JMAP filter objects, ...) confined to the concrete client implementation, so
        that callers (e.g. ModuleMail) stay protocol agnostic.

        :param search_params: Validated search parameters (from MailboxSearchSchema),
            with keys like "text", "from_", "to" (matches To or Cc), "bcc", "subject",
            "is_read", "is_flagged", "has_attachment", "labels", "date_range", "size"
            (dict with "value", "operator" ">"/"<" and "unit" kb/mb/gb),
            "labels_operator" ("AND"/"OR", how the labels combine with each other;
            absent: like "operator"), and "operator" ("AND"/"OR", controlling how the
            other criteria are combined).
        :type search_params: dict
        :param deleted: If False, mails flagged as deleted are excluded from the
            results. If True, they are included alongside non-deleted mails (no
            filtering on the deleted flag).
        :type deleted: bool
        :raises RequestException: If a value in search_params cannot be translated
            (e.g. an invalid date).
        :return: A protocol-specific criteria value to pass to search_mails_with_content
            / search_mails_without_content.
        :rtype: Any
        """

    @abstractmethod
    def connect(self) -> None:
        """Connect to the mail server."""

    @abstractmethod
    def login(self, username: str, password: str) -> None:
        """Login to the mail server."""

    @abstractmethod
    def list_folders(self, with_rights: bool = False) -> list[dict[str, Any]]:
        """List all folders for the user, each item is:

        {
            "name": str, name of the folder,
            "path": str, path of the folder (meaning parent1/parent2/name),
            "filter_path": str, same as path but fot the filerting server,
            "type": str, type of the folder, see MAIL_SERVER_FOLDER_TYPE in utils.contants
            "flags": set, flag of this folder
            "children": list, this same dict for children folders
            "subscribed": int 1/0, subscribed means the user want to see this folder and its mails
            "unseen_count": int, number of mails not already seen
            "message_count": int, total number of mails in this folders
            "rights": str, only if with_rights, raw rights of the logged user on this folder
                      (e.g. "lrswipkxtea"), empty string if the folder can't be selected
        }

        :param with_rights: Also fetch the logged user's own rights on each folder (one more
            request per folder).
        :type with_rights: bool
        """

    @abstractmethod
    def get_my_rights_raw(self, folder_path: str) -> str:
        """Get the raw rights the logged user has on a folder (IMAP MYRIGHTS, RFC 4314).

        :param folder_path: The name of the folder.
        :type folder_path: str
        :return: raw IMAP ACL rights characters (e.g. "lrswipkxtea").
        :rtype: str
        :raises RequestException: If getting the rights fails.
        """

    @abstractmethod
    def get_my_rights_raw_for_folders(self, folder_paths: list[str]) -> dict[str, str]:
        """Get the raw rights the logged user has on several folders, fetched once per folder.

        :param folder_paths: Real folder paths (as returned by list_folders or
            get_folder_with_subfolders).
        :type folder_paths: list[str]
        :return: folder path -> raw IMAP ACL rights characters (empty string if they can't be read).
        :rtype: dict[str, str]
        """

    @abstractmethod
    def get_one_folder(self, folder_path: str) -> dict[str, Any]:
        """Get one folder, dict is:

        {
            "name": str, name of the folder,
            "path": str, path of the folder (meaning parent1/parent2/name),
            "filter_path": str, same as path but fot the filerting server,
            "type": str, type of the folder, see MAIL_SERVER_FOLDER_TYPE in utils.contants
            "flags": set, flag of this folder
            "children": list, this same dict for children folders
            "subscribed": int 1/0, subscribed means the user want to see this folder and its mails
            "unseen_count": int, number of mails not already seen
            "message_count": int, total number of mails in this folders
        }
        """

    @abstractmethod
    def get_all_tags(self) -> set[str]:
        """List all distinct tags (flags/keywords) used across every mail of every folder.

        Implementations should avoid iterating over every mail; the cost should be
        proportional to the number of folders, not to the number of messages.

        :return: Set of tag names.
        :rtype: set[str]
        :raises RequestException: If the operation fails.
        """

    @abstractmethod
    def create_folder(self, folder_name: str, parent_path: str = "", auto_sub:bool = True) -> str:
        """
        Create the specified mail folder, automatically sub by default.
        Return the path of the folder
        """

    @abstractmethod
    def rename_folder(self, old_name: str, new_name: str) -> None:
        """
        Rename the specified mail folder. old_name and new_name are full folder paths.
        """

    @abstractmethod
    def is_folder_owned(self, folder_path: str) -> bool:
        """
        Return True if the logged user owns this folder, False if it was shared with them.
        """

    @abstractmethod
    def get_folder_owner(self, folder_path: str) -> str | None:
        """
        Return the mail server login of the user who shared this folder with the logged user,
        None if the logged user owns it.
        """

    @abstractmethod
    def delete_folder(self, folder_path: str, do_children:bool = True) -> None:
        """
        Delete the specified mail folder. Meaning:
        - permanently remove it if already in trash folder
        - move it to trash folder if not

        do_children = True means all the children/subfolders will be affected too.
        """

    @abstractmethod
    def purge_folder(self, folder_path: str, before_date: str = "", do_children: bool = True, permanently: bool = False) -> int:
        """
        Delete all mails inside the folder older than before_date
        If permanently is True, to not place them in Trash folder

        :param folder_path: _description_
        :type folder_path: str
        :param before_date: _description_, defaults to None
        :type before_date: str | None, optional
        :return: _description_
        :rtype: int
        """

    @abstractmethod
    def expunge_folder(self, folder_path: str, do_children: bool = True) -> int:
        """
        Expunge, meaning removing all mails tags "\\Deleted", in the specified folder.

        :param folder_path: path of the folder
        :type folder_path: str
        :return: Nymber of messages expunged
        :rtype: int
        """

    @abstractmethod
    def get_acl(self, folder_path: str) -> Iterator[tuple[str, dict[str, int]]]:
        """Get the Access Control list (ACL) for a specific folder.

        Uses the IMAP GETACL command to retrieve folder permissions and converts
        them to SOGo rights format.

        :param folder_path: The name of the folder to get ACL for.
        :type folder_path: str
        :return: list of tuples (identifier, rights_dict) where identifier is a username 
                 and rights_dict is a dictionary of SOGo rights
        :rtype: list[tuple[str, dict[str, int]]]
        :raises RequestException: If not connected to the server or if getting ACL fails.
        """

    @abstractmethod
    def get_acl_raw(self, folder_path: str) -> Iterator[tuple[str, str]]:
        """Get the raw Access Control List (ACL) for a folder, with no SOGo rights conversion.

        Uses the IMAP GETACL command and yields the IMAP rights characters exactly as returned
        by the server (e.g. "lrswipkxtea"), for callers that already work with their own
        rights-code correspondence table instead of the legacy SOGo rights dictionary.

        :param folder_path: The name of the folder to get ACL for.
        :type folder_path: str
        :yield: tuples of (identifier, imap_rights) where imap_rights is the raw ACL string.
        :rtype: Iterator[tuple[str, str]]
        :raises RequestException: If not connected to the server or if getting ACL fails.
        """

    @abstractmethod
    def set_acl(self, folder_path: str, identifier: str, rights: dict[str, Any]) -> None:
        """Set ACL rights for a specific user/identifier on a folder.

        Uses the IMAP SETACL command to grant permissions. Converts SOGo rights
        dictionary to IMAP ACL string format.

        :param folder_path: The name of the folder.
        :type folder_path: str
        :param identifier: The user identifier (email, username, or special like 'anyone').
        :type identifier: str
        :param rights: dictionary of SOGo rights (e.g., {"userCanViewFolder": 1, "userCanReadMails": 1})
        :type rights: dict[str, Any]
        :raises RequestException: If not connected to the server or if setting ACL fails.
        """

    @abstractmethod
    def set_acl_raw(self, folder_path: str, identifier: str, imap_rights: str) -> None:
        """Set ACL rights for a specific user/identifier on a folder, with no SOGo rights conversion.

        :param folder_path: The name of the folder.
        :type folder_path: str
        :param identifier: The user identifier (email, username, or special like 'anyone').
        :type identifier: str
        :param imap_rights: Raw IMAP ACL rights characters to grant (empty string revokes all).
        :type imap_rights: str
        :raises RequestException: If not connected to the server or if setting ACL fails.
        """

    @abstractmethod
    def delete_acl(self, folder_path: str, identifier: str) -> None:
        """Delete ACL rights for a specific user/identifier on a folder.

        Uses the IMAP DELETEACL command to remove all permissions for an identifier.

        :param folder_path: The name of the folder.
        :type folder_path: str
        :param identifier: The user identifier to remove ACL for.
        :type identifier: str
        :raises RequestException: If not connected to the server or if deleting ACL fails.
        """

    @abstractmethod
    def fetch_all_mails_with_content(self, folder_path: str, number_of_mails: int, offset: int, deleted: bool = False,
                                     sort_by: str | None = None, sort_order: str | None = None,
                                     search_params: dict | None = None) -> Iterator[dict]:
        """
        https://datatracker.ietf.org/doc/html/rfc9051#name-fetch-response
        Fetch a specific number of mails from a mailbox with full details.

        First yield the total number of mails matching the ``deleted`` and ``search_params`` filters:
        {"nb_mails": 500}
        If not 0, yield a dict for each mail, in the requested sort order (default: from most recent to oldest)
        {
            "uid": uid, str
            "mail": mail object, Message
            "flags": flags_dict, dict
            "size": size, int
        }

        :param mailbox: The mailbox to fetch mails from.
        :type mailbox: str
        :param number_of_mails: The number of mails to fetch.
        :type number_of_mails: int
        :param offset: The offset of the mail to fetch.
        :type number_of_mails: int
        :param deleted: If False (default), mails flagged \\Deleted are excluded. If
            True, they are included alongside non-deleted mails (no filtering on the
            deleted flag). This is applied as a search criterion before pagination,
            so the page always contains up to ``number_of_mails`` matching mails.
        :type deleted: bool
        :param sort_by: Field to sort on (date, size, subject, to, from, cc). None means by UID, most recent first.
        :type sort_by: str | None
        :param sort_order: "asc" or "desc" (default "desc"), only used with ``sort_by``.
        :type sort_order: str | None
        :param search_params: Generic search parameters (see ``build_search_criteria``, e.g. {"is_read": False}),
            applied as a search criterion before pagination like ``deleted``. None means no extra criterion.
        :type search_params: dict | None
        :raises RequestException: If fetching mails fails
        :return: A tuple of (list of mail dicts with full details, total count)
        :rtype: tuple[list[dict[str, Any]], int]
        """

    @abstractmethod
    def fetch_all_mails_without_content(self, folder_path: str, number_of_mails: int, offset: int, deleted: bool = False,
                                        sort_by: str | None = None, sort_order: str | None = None,
                                        search_params: dict | None = None) -> Iterator[dict]:
        """
        https://datatracker.ietf.org/doc/html/rfc9051#name-fetch-response
        Fetch a specific number of mails from a mailbox with full details.

        {
            "uid": uid, str
            "mail": mail object, Message
            "flags": flags_dict, dict
            "size": size, int
            "has_attachment": bool
        }

        Always yield the total number of mails matching the ``deleted`` and ``search_params`` filters
        Then yield mail by mail, in the requested sort order (default: from the most recent to the oldest)

        :param mailbox: The mailbox to fetch mails from.
        :type mailbox: str
        :param number_of_mails: The number of mails to fetch.
        :type number_of_mails: int
        :param offset: The offset of the mail to fetch.
        :type number_of_mails: int
        :param deleted: If False (default), mails flagged \\Deleted are excluded. If
            True, they are included alongside non-deleted mails (no filtering on the
            deleted flag). This is applied as a search criterion before pagination,
            so the page always contains up to ``number_of_mails`` matching mails.
        :type deleted: bool
        :param sort_by: Field to sort on (date, size, subject, to, from, cc). None means by UID, most recent first.
        :type sort_by: str | None
        :param sort_order: "asc" or "desc" (default "desc"), only used with ``sort_by``.
        :type sort_order: str | None
        :param search_params: Generic search parameters (see ``build_search_criteria``, e.g. {"is_read": False}),
            applied as a search criterion before pagination like ``deleted``. None means no extra criterion.
        :type search_params: dict | None
        :raises RequestException: If fetching mails fails
        :return: A tuple of (list of mail dicts with full details, total count)
        :rtype: tuple[list[dict[str, Any]], int]
        """

    @abstractmethod
    def fetch_mail(self, folder_path: str, mail_uid: str) -> dict[str, Any]:
        """Fetch a mail by UID from a mailbox.
         ```    
        {
            "uid": uid, str
            "mail_bytes": mail object, Message
            "flags": flags_dict, dict
            "size": size, int
        }
        ```
        """

    @abstractmethod
    def fetch_mail_raw(self, folder_path: str, mail_uid: str) -> str:
        """Fetch a the raw mail (eml) by UID from a mailbox."""

    @abstractmethod
    def fetch_mails_raw(self, folder_path: str, mail_uids: list[str]) -> dict[str, bytes]:
        """Fetch several raw mails (eml) by UID from a mailbox in a single round-trip.

        :param folder_path: The folder containing the mails.
        :type folder_path: str
        :param mail_uids: The UIDs of the mails to fetch.
        :type mail_uids: list[str]
        :return: Mapping of mail UID -> raw bytes of the mail.
        :rtype: dict[str, bytes]
        :raises RequestException: If the operation fails or one of the mails is not found.
        """

    @abstractmethod
    def fetch_attachment(self, folder_path: str, mail_uid: str, filename: str) -> tuple[bytes, str]:
        """Fetch a specific attachment from a mail by filename.

        :param folder_path: The folder containing the mail.
        :type folder_path: str
        :param mail_uid: The UID of the mail.
        :type mail_uid: str
        :param filename: The filename of the attachment to retrieve.
        :type filename: str
        :return: A tuple of (attachment bytes, content_type).
        :rtype: tuple[bytes, str]
        :raises RequestException: If the mail or attachment is not found, or the operation fails.
        """

    @abstractmethod
    def delete_mails_by_uid(self, folder_path: str, mail_uid: str|list[str], move_to_trash: bool = True, permanently: bool = True) -> None:
        """Delete a specific mail by UID according to the requested behaviour.

        :param folder_path: The folder containing the mail.
        :type folder_path: str
        :param mail_uid: The UID or a list of uids of the mail to delete.
        :type mail_uid: str or list[str]
        :param move_to_trash: Copy the mail to the Trash folder before deletion.
        :type move_to_trash: bool
        :param permanently: Expunge the mail after flagging it as deleted.
        :type permanently: bool
        :raises RequestException: If the operation fails.
        """

    @abstractmethod
    def add_flags_to_mail(self, folder_path: str, mail_uid: str|list[str], flags: list[str]) -> None:
        """Add flags to a mail (or list of mails) using UID.
        Wrapper selecting folder then using uid_store_flags primitive.

        :param folder_path: The folder containing the mail.
        :type folder_path: str
        :param mail_uid: The UID or list of UIDs of the mail(s) to modify.
        :type mail_uid: str|list[str]
        :param flags: list of flags to add (e.g., ['\\Seen', '\\Flagged']).
        :type flags: list[str]
        :raises RequestException: If the operation fails.
        """

    @abstractmethod
    def remove_flags_to_mail(self, folder_path: str, mail_uid: str|list[str], flags: list[str]) -> None:
        """remove flags to a mail (or list of mails) using UID.
        Wrapper selecting folder then using uid_store_flags primitive.

        :param folder_path: The folder containing the mail.
        :type folder_path: str
        :param mail_uid: The UID or list of UIDs of the mail(s) to modify.
        :type mail_uid: str|list[str]
        :param flags: list of flags to add (e.g., ['\\Seen', '\\Flagged']).
        :type flags: list[str]
        :raises RequestException: If the operation fails.
        """

    @abstractmethod
    def copy_mail_to_mailbox(self, folder_path: str, mail_uid: str|list[str], dest_folder_path: str, create_dest: bool = False) -> None:
        """Copy a mail (or list of mails) from one mailbox to another using UID.
        Wrapper selecting folder_path then using uid_copy primitive.

        :param folder_path: The source folder_path.
        :type folder_path: str
        :param mail_uid: The UID or list of UIDs of the mail(s) to copy.
        :type mail_uid: str|list[str]
        :param dest_folder_path: The destination folder_path.
        :type dest_folder_path: str
        :param create_dest: True if the folder needs to be created (or ensure that it's already exist)
        :param type: bool, default to False
        :raises RequestException: If the operation fails.
        """

    @abstractmethod
    def move_mail_to_mailbox(self, folder_path: str, mail_uid: str|list[str], dest_folder_path: str, create_dest: bool = False) -> None:
        """Move a mail (or list of mails) from one mailbox to another using UID.

        Implementations must use an atomic move when the server supports it, rather than
        copy + delete (see ClientImap.move_mail_to_mailbox).

        :param folder_path: The source folder_path.
        :type folder_path: str
        :param mail_uid: The UID or list of UIDs of the mail(s) to move.
        :type mail_uid: str|list[str]
        :param dest_folder_path: The destination folder_path.
        :type dest_folder_path: str
        :param create_dest: True if the folder needs to be created (or ensure that it's already exist)
        :type create_dest: bool
        :raises RequestException: If the operation fails.
        """

    @abstractmethod
    def get_folder_uid_range(self, folder_path: str) -> str | None:
        """Return a UID set covering every mail currently in a folder, without listing the UIDs.

        The returned set can be passed as ``mail_uid`` to the UID based methods
        (add_flags_to_mail, copy_mail_to_mailbox, delete_mails_by_uid...).

        :param folder_path: The folder path.
        :type folder_path: str
        :return: The UID set (e.g. ``"1:4391"``), or None if the folder is empty.
        :rtype: str | None
        :raises RequestException: If the folder does not exist or the operation fails.
        """



    @abstractmethod
    def logout(self) -> None:
        """Logout from the mail server."""


    @abstractmethod
    def save_mail_to_folder(self, message: EmailMessage, folder_type: str, flags: str = r'(\Seen)') -> None:
        """Append an email message to a folder identified by its type.

        :param message: The email message to append.
        :type message: EmailMessage
        :param folder_type: The folder type constant (e.g. cs.MAIL_FOLDER_SENT).
        :type folder_type: str
        :param flags: IMAP flags to set on the appended message.
        :type flags: str
        :raises RequestException: If the operation fails.
        """

    @abstractmethod
    def delete_mail_permanently_from_folder_type(self, folder_type: str, mail_uid: str) -> None:
        """Permanently delete a mail (without moving to Trash) from a folder identified by its type.

        :param folder_type: The folder type constant (e.g. cs.MAIL_FOLDER_DRAFT).
        :type folder_type: str
        :param mail_uid: The UID of the mail to delete.
        :type mail_uid: str
        :raises RequestException: If the operation fails.
        """

    @abstractmethod
    def save_draft(self, message: EmailMessage, uid: str | None = None) -> dict[str, Any]:
        """Append a raw RFC-2822 message as a draft in the account's Drafts folder.

        The Drafts folder is resolved from the server's folder map.
        If uid is provided and the mail exists, the existing draft is deleted first.
        If uid is not provided, a new draft is created.

        :param raw_bytes: Raw RFC-2822 message bytes to store.
        :type raw_bytes: bytes
        :param uid: Optional UID of an existing draft to replace.
        :type uid: str | None
        :return: Dict representing the saved draft (same structure as fetch_mail).
        :rtype: dict[str, Any]
        :raises RequestException: If the operation fails.
        """

    @abstractmethod
    def get_quota(self) -> dict[str, Any] | None:
        """Get quota information for the mailbox.

        Uses the IMAP GETQUOTAROOT command on the inbox folder.
        Returns None if the server does not support QUOTA or the command is unavailable.

        :return: Dictionary containing quota info, or None if unavailable:
            {
                "storage_used": int,   # storage used in KB
                "storage_limit": int,  # storage limit in KB (0 if unlimited)
            }
        :rtype: dict[str, Any] | None
        """

    @abstractmethod
    def search_mails_without_content(self, folders: list[str], criteria: str) -> Iterator[tuple[str, dict]]:
        """Search mails (headers only, no body) across the given folders.

        Yields tuples of (folder_path, mail_dict) for every matching mail.

        :param folders: List of folder paths to search in.
        :type folders: list[str]
        :param criteria: IMAP SEARCH criteria string.
        :type criteria: str
        :return: Yields (folder_path, mail_dict) tuples.
        :rtype: Iterator[tuple[str, dict]]
        """

    @abstractmethod
    def search_mails_with_content(self, folders: list[str], criteria: str) -> Iterator[tuple[str, dict]]:
        """Search mails with full body content across the given folders.

        Yields tuples of (folder_path, mail_dict) for every matching mail.

        :param folders: List of folder paths to search in.
        :type folders: list[str]
        :param criteria: IMAP SEARCH criteria string.
        :type criteria: str
        :return: Yields (folder_path, mail_dict) tuples.
        :rtype: Iterator[tuple[str, dict]]
        """

    @abstractmethod
    def get_folder_with_subfolders(self, folder_path: str, include_subfolders: bool = True) -> list[str]:
        """Return the given folder path, optionally followed by the paths of all its subfolders.

        :param folder_path: The folder to start from.
        :type folder_path: str
        :param include_subfolders: If True, also list every subfolder (at any depth) below folder_path.
        :type include_subfolders: bool
        :return: List of folder paths, folder_path first.
        :rtype: list[str]
        :raises RequestException: If not connected to the server.
        """

    @abstractmethod
    def empty_folder(self, folder_path: str) -> int:
        """Completely empty a folder by permanently deleting all mails.

        Performs the sequence: UID SEARCH ALL, UID STORE +FLAGS (\\Deleted), EXPUNGE.
        Only implemented for TRASH and JUNK folders at the module level.

        :param folder_path: path of the folder to empty
        :type folder_path: str
        :return: Number of messages permanently deleted
        :rtype: int
        """

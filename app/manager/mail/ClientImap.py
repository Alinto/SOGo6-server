from __future__ import annotations
from typing import Any, Callable, TypeVar, ParamSpec, Iterator, cast

import base64
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.message import EmailMessage
from email import policy
import imaplib
from logging import DEBUG
import re
import time
from socket import timeout as sock_timeout, gaierror
from ssl import SSLError

from app.utils.exceptions import RequestException, BugException
from app.utils.logger.logger import log_protocol, logger_imap
from app.manager.mail.ClientMailServer import ClientMailServer
from app.module.mail.mime_cid import find_named_part
from app.utils import errors as err
from app.utils import constants as cs
from app.utils.strings import quote, unquote, imap_join_folders, escape_imap_string, encode_imap_tag, get_invitation_filename
from app.utils.tls import create_ssl_context

# System flags never returned by get_all_tags (lowercase: IMAP flags are case-insensitive)
_EXCLUDED_SYSTEM_TAGS: frozenset[str] = frozenset(
    flag.lower() for flag in ('\\Deleted', '\\Draft', '\\Flagged', '\\Seen', '\\Answered')
)

# imaplib protocol dump: off by default (it writes to stderr, outside logging). A connection turns it on only when
# logger_imap is at DEBUG, and sends it to logger_imap (see _enable_protocol_log). Off during LOGIN/AUTHENTICATE.
imaplib.Debug = 0  # type: ignore[attr-defined]

P = ParamSpec("P")
R = TypeVar("R")


def imap_utf7_encode(s: str) -> str:
    """
    Imap can only use ascii for mail folder's name and search string
    Encode a string to utf-7
    https://www.rfc-editor.org/info/rfc3501/#section-5.1
    """
    out: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        """
        Add all non-ascii chars in buf to out buffer
        """
        if buf:
            raw = "".join(buf).encode("utf-16-be")
            b64 = base64.b64encode(raw).decode().rstrip("=").replace("/", ",")
            out.append(f"&{b64}-")
            buf.clear()

    for ch in s:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch) # char '&' must be written '&-'
        else:
            buf.append(ch)
    flush()
    return "".join(out)

def imap_utf7_decode(s: str) -> str:
    """
    Imap can only use ascii for mail folder's name and search string
    Decode utf-7 to string
    https://www.rfc-editor.org/info/rfc3501/#section-5.1
    """
    out, i = [], 0
    while i < len(s):
        if s[i] == "&":
            # '&' means the start of a non-ascii block (except if there is a '-' just after, it means '&')
            j = s.index("-", i)
            if j == i + 1:
                out.append("&")
            else:
                b64 = s[i + 1:j].replace(",", "/")
                b64 += "=" * (-len(b64) % 4)
                out.append(base64.b64decode(b64).decode("utf-16-be"))
            i = j + 1
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


# API sort_by values -> IMAP SORT keys (RFC 5256)
IMAP_SORT_KEYS = {
    "date": "DATE",
    "size": "SIZE",
    "subject": "SUBJECT",
    "to": "TO",
    "from": "FROM",
    "cc": "CC",
}

# IMAP ACL rights conversion utilities
# Mapping constants to centralize conversions between SOGo rights and IMAP ACL chars.
# https://www.rfc-editor.org/info/rfc4314/#section-2.1
RIGHTS_MAP: dict[str, str] = {
    cs.USER_CAN_VIEW_FOLDER:       "lr", # lookup + read
    cs.USER_CAN_READ_MAILS:        "s",  # keep seen/unseen information (s)
    cs.USER_CAN_MARK_MAILS_READ:   "w",  # write (w)
    cs.USER_CAN_INSERT_MAILS:      "i",  # insert (i)
    cs.USER_CAN_POST_MAILS:        "p",  # post (p)
    cs.USER_CAN_CREATE_SUBFOLDERS: "k",  # create subfolders (k) (c is obsolete/alias)
    cs.USER_CAN_REMOVE_FOLDER:     "x",  # delete mailbox (x)
    cs.USER_CAN_ERASE_MAILS:       "t",  # delete messages (t)
    cs.USER_CAN_EXPUNGE_FOLDER:    "e",  # expunge (e)
    cs.USER_CAN_WRITE_EMAILS:      "w",  # same as mark mails read/write flags
    cs.USER_CAN_ADMINISTRATOR:     "a",  # administer (a)
}

# IMAP char -> list of SOGo keys to set when char present.
IMAP_TO_SOGO: dict[str, list[str]] = {
    "s": [cs.USER_CAN_READ_MAILS],
    "w": [cs.USER_CAN_MARK_MAILS_READ, cs.USER_CAN_WRITE_EMAILS],
    "i": [cs.USER_CAN_INSERT_MAILS],
    "p": [cs.USER_CAN_POST_MAILS],
    "k": [cs.USER_CAN_CREATE_SUBFOLDERS],
    "c": [cs.USER_CAN_CREATE_SUBFOLDERS],  # obsolete alias for create
    "x": [cs.USER_CAN_REMOVE_FOLDER],
    "t": [cs.USER_CAN_ERASE_MAILS],
    "e": [cs.USER_CAN_EXPUNGE_FOLDER],
    "d": [cs.USER_CAN_REMOVE_FOLDER, cs.USER_CAN_ERASE_MAILS, cs.USER_CAN_EXPUNGE_FOLDER],  # obsolete -> x+t+e
    "a": [cs.USER_CAN_ADMINISTRATOR],
    "l": [cs.USER_CAN_VIEW_FOLDER],
    "r": [cs.USER_CAN_VIEW_FOLDER],
}

# Every standard IMAP ACL right (RFC 4314), used when the server doesn't handle ACL at all
ALL_IMAP_RIGHTS: str = "lrswipkxtea"

def _convert_rights_to_imap(rights_dict: dict[str, Any]) -> str:
    """Convert SOGo rights dictionary to IMAP ACL rights string using RIGHTS_MAP.

    Preserves order defined in RIGHTS_MAP and removes duplicates.
    
    :param rights_dict: dictionary of SOGo rights (keys like "userCanViewFolder", values are truthy/falsy)
    :type rights_dict: dict[str, Any]
    :return: IMAP ACL rights string (e.g., "lrswipkxtea")
    :rtype: str
    """

    imap_chars: list[str] = []
    seen = set()

    for sogo_key, imap_seq in RIGHTS_MAP.items():
        if rights_dict.get(sogo_key):
            for ch in imap_seq:
                if ch not in seen:
                    seen.add(ch)
                    imap_chars.append(ch)

    return "".join(imap_chars)


def _convert_imap_to_rights(imap_rights: str) -> dict[str, int]:
    """Convert IMAP ACL rights string to SOGo rights dictionary using IMAP_TO_SOGO.

    Behaviours preserved:
    - userCanViewFolder is set only when both 'l' and 'r' present.
    - 'd' expands to x,t,e as before.
    
    :param imap_rights: IMAP ACL rights string (e.g., "lrswipkxtea")
    :type imap_rights: str
    :return: dictionary of SOGo rights with integer values (0 or 1)
    :rtype: dict[str, int]
    """
    # Initialize all rights to 0
    #TODO refactor folder acl, too much details for commoner.
    sogo_rights: dict[str, int] = {
        cs.USER_CAN_VIEW_FOLDER: 0,
        cs.USER_CAN_READ_MAILS: 0,
        cs.USER_CAN_MARK_MAILS_READ: 0,
        cs.USER_CAN_INSERT_MAILS: 0,
        cs.USER_CAN_POST_MAILS: 0,
        cs.USER_CAN_CREATE_SUBFOLDERS: 0,
        cs.USER_CAN_REMOVE_FOLDER: 0,
        cs.USER_CAN_ERASE_MAILS: 0,
        cs.USER_CAN_EXPUNGE_FOLDER: 0,
        cs.USER_CAN_WRITE_EMAILS: 0,
        cs.USER_CAN_ADMINISTRATOR: 0
    }

    rights_lower = imap_rights.lower()

    # Track presence of 'l' and 'r' for userCanViewFolder
    has_l = 'l' in rights_lower
    has_r = 'r' in rights_lower

    # Set flags based on IMAP_TO_SOGO mapping
    for ch in rights_lower:
        if sogo_keys := IMAP_TO_SOGO.get(ch, None):
            for key in sogo_keys:
                sogo_rights[key] = 1
        else:
            logger_imap.error("Unexpected acl letter: %s", ch)
            raise BugException(f"Unexpected acl letter: {ch}")

    # Now handle l+r -> userCanViewFolder (must have both)
    if has_l and has_r:
        sogo_rights[cs.USER_CAN_VIEW_FOLDER] = 1

    return sogo_rights


def _group_imap_search_parts(parts: list[str]) -> str:
    """Group several IMAP search-key strings belonging to the same search field into one search-key.

    A parenthesized list of search-keys is itself a single search-key that matches
    when all the keys it contains match (RFC 3501), so this lets a multi-valued field
    (e.g. several ``to`` addresses or ``labels``) keep its own AND semantics while being
    usable as one atomic group when combined with sibling fields, whatever the top-level
    operator (AND/OR) is.

    :param parts: IMAP search-key strings for a single field (e.g. one per address).
    :type parts: list[str]
    :return: A single search-key string.
    :rtype: str
    """
    if len(parts) == 1:
        return parts[0]
    return "(" + " ".join(parts) + ")"


def _combine_imap_search_or(criteria: list[str]) -> str:
    """Combine independent IMAP search-key strings with OR.

    RFC 3501's ``OR`` search-key takes exactly two search-keys, so combining more than
    two terms requires right-nesting: ``OR a (OR b c)``. Parentheses are only added
    around a nested ``OR`` (never around a single trailing search-key), keeping the
    output minimal while staying unambiguous. This also works transparently for 0 or 1
    criteria.

    :param criteria: Independent IMAP search-key strings to OR together.
    :type criteria: list[str]
    :return: A single combined search-key string ("" if criteria is empty).
    :rtype: str
    """
    if not criteria:
        return ""
    if len(criteria) == 1:
        return criteria[0]
    rest = _combine_imap_search_or(criteria[1:])
    if len(criteria) > 2:
        rest = f"({rest})"
    return f"OR {criteria[0]} {rest}"


def _group_imap_search_parts_or(parts: list[str]) -> str:
    """Group several IMAP search-key strings for the same multi-valued field with OR.

    Used for fields accepting a list of values (e.g. several ``from`` addresses),
    where a mail should match if it satisfies *any* of the values. The combined
    OR-key is parenthesized when it has more than one part so it stays atomic once
    embedded among sibling field groups, whatever the top-level operator (AND/OR) is.

    :param parts: IMAP search-key strings for a single field (e.g. one per address).
    :type parts: list[str]
    :return: A single search-key string.
    :rtype: str
    """
    if len(parts) == 1:
        return parts[0]
    return "(" + _combine_imap_search_or(parts) + ")"

# Prefixes of the IMAP error messages meaning that the mailbox does not exist
_IMAP_NONEXISTENT_ERRORS = ("[TRYCREATE]", "[NONEXISTENT]", "Mailbox doesn't exist", "Mailbox does not exist")


def _is_mailbox_nonexistent_error(datas: list) -> bool:
    """Tell if the error data returned by an IMAP command means that the mailbox does not exist.

    :param datas: The data returned with a NO/BAD response.
    :type datas: list
    :return: True if the mailbox does not exist.
    :rtype: bool
    """
    if not datas:
        return False
    first_error = datas[0].decode() if isinstance(datas[0], bytes) else str(datas[0])
    return first_error.startswith(_IMAP_NONEXISTENT_ERRORS)


# Tokens of a NAMESPACE response: parenthesis, quoted string (with escapes) or atom (NIL, ...)
_IMAP_ACL_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|\S+')
_IMAP_NAMESPACE_TOKEN = re.compile(r'\(|\)|"((?:[^"\\]|\\.)*)"|([^\s()"]+)')

# BODYSTRUCTURE of a signature (smime.p7s, signature.asc) or S/MIME encrypted part (smime.p7m) sent with an
# "attachment" disposition: ("application" "pkcs7-signature" (params) id desc encoding size md5 ("attachment" ...
# Not a file of the user: such parts are not counted as attachments.
_IMAP_STRING_OR_NIL = rb'(?:NIL|"(?:[^"\\]|\\.)*")'
_CRYPTO_ATTACHMENT_PART = re.compile(
    rb'\("application"\s+"(?:x-)?(?:pkcs7-signature|pkcs7-mime|pgp-signature)"\s+'
    rb'(?:NIL|\([^()]*\))\s+' + _IMAP_STRING_OR_NIL + rb'\s+' + _IMAP_STRING_OR_NIL + rb'\s+'
    + _IMAP_STRING_OR_NIL + rb'\s+\d+\s+' + _IMAP_STRING_OR_NIL + rb'\s+\("attachment"',
    re.IGNORECASE)


def _parse_namespace_response(raw: str) -> tuple[list[tuple[str, str|None]],
                                                 list[tuple[str, str|None]],
                                                 list[tuple[str, str|None]]]:
    """Parse an IMAP NAMESPACE response.

    The response always holds 3 groups in a fixed order: personal, other users and shared.
    Each group is either NIL or a list of ("prefix" "delimiter" *extensions), the delimiter 
    can be NIL (flat namespace).

    :param raw: The untagged NAMESPACE response, without the '* NAMESPACE ' part.
    :type raw: str
    :raises ValueError: If the response does not hold exactly 3 groups.
    :return: (personal, other_users, shared), each a list of (prefix, delimiter or None).
    :rtype: tuple[list[tuple[str, str | None]], ...]
    """
    stack: list[list] = [[]]
    for match in _IMAP_NAMESPACE_TOKEN.finditer(raw):
        token = match.group(0)
        if token == "(":
            stack.append([])
        elif token == ")":
            if len(stack) == 1:
                raise ValueError(f"Malformed NAMESPACE response: {raw!r}")
            done = stack.pop()
            stack[-1].append(done)
        elif match.group(1) is not None:
            stack[-1].append(re.sub(r"\\(.)", r"\1", match.group(1)))
        elif token.upper() == "NIL":
            stack[-1].append(None)
        else:
            stack[-1].append(token)

    if len(stack) != 1 or len(stack[0]) != 3:
        raise ValueError(f"Malformed NAMESPACE response: {raw!r}")

    groups = []
    for group in stack[0]:
        if group is not None and not all(isinstance(entry, list) and len(entry) >= 2 for entry in group):
            raise ValueError(f"Malformed NAMESPACE response: {raw!r}")
        # Extensions (entry[2:]) are ignored as allowed by the RFC
        groups.append([(entry[0], entry[1]) for entry in group] if group else [])
    return (groups[0], groups[1], groups[2])

def _parse_getacl_response(raw: str) -> list[tuple[str, str]]:
    """Parse an IMAP GETACL response into its (identifier, rights) pairs.

    The folder name comes first and is skipped. It is quoted when it holds a space, and so may be an
    identifier or its rights (empty rights are sent as "").

    :param raw: The untagged ACL response, without the '* ACL ' part.
    :type raw: str
    :return: The (identifier, rights) pairs, in the server's order.
    :rtype: list[tuple[str, str]]
    """
    tokens: list[str] = [
        re.sub(r"\\(.)", r"\1", match.group(1)) if match.group(1) is not None else match.group(0)
        for match in _IMAP_ACL_TOKEN.finditer(raw)
    ]
    return list(zip(tokens[1::2], tokens[2::2]))

class ImapNamespace:
    """
    Simple class to store Namespaces
    """
    def __init__(self, prefix:str, ):
        pass

class ImapFolder:
    """
    Simple class to parse folder response and store useful values
    """
    def __init__(self) -> None:
        self.name = ""
        self.path = ""
        self.parent = ""
        self.can_be_select = True
        self.has_subfolder = False
        self.can_set_subfolder = True
        self.flags: list[str] = []
        self.delimiter = ""
        self.type: str = cs.MAIL_FOLDER_NORMAL

        #May not be set
        self.is_subscribed: bool|None = None
        self.nb_mails: int|None = None
        self.nb_unseen: int|None = None


    def init_from_list_response(self, response:str, folder_name_to_type: dict) -> None:
        """
        https://datatracker.ietf.org/doc/html/rfc9051#name-list-command-examples
        '(\\flag1 \\flag2) "." name (optional options)'
        or
        '() "." "name with space" (optional options)'

        flags detailed here: https://datatracker.ietf.org/doc/html/rfc9051#name-list-response

        :param response: raw response of the command list
        :type response: str
        """
        # Extract flags
        flags_match = re.search(r'\((.*?)\)', response)
        if flags_match:
            self.flags = flags_match.group(1).split()
        if self.flags:
            self.has_subfolder = "\\HasChildren" in self.flags
            self.can_be_select = not ("\\NonExistent" in self.flags or "\\Noselect" in self.flags)
            self.can_set_subfolder = "\\Noinferiors" not in self.flags
            self.is_subscribed = "\\Subscribed" in self.flags

        #Extract delimiter and path
        delimiter_name_match = re.search(r'"(.*?)"\s+(?:"(.*?)"|(\S+))', response)
        if delimiter_name_match:
            self.delimiter = delimiter_name_match.group(1)
            self.path = delimiter_name_match.group(2) or delimiter_name_match.group(3)

        #Check parent
        if self.delimiter and self.delimiter in self.path:
            self.parent, self.name = self.path.rsplit(self.delimiter, 1)
        else:
            self.name = self.path

        #Keep the path intact but decode from utf7 th name
        self.name = imap_utf7_decode(self.name)

        #Check type
        self.type =  folder_name_to_type.get(self.path, cs.MAIL_FOLDER_NORMAL)

    def init_from_list_extended_response(self, response_list:str, response_status:str, folder_name_to_type: dict) -> bool:
        """
        Same as init_from_list_response but with status too
        'xyz (MESSAGES 25 UNSEEN 12)'
        '"Junk Email" (MESSAGES 0 UNSEEN 0)'

        If the response_staus given doesn't match the response_list, return False
        """
        self.init_from_list_response(response_list, folder_name_to_type)

        if not self.can_be_select:
            self.nb_mails = 0
            self.nb_unseen = 0
            return False
        #Check status
        pattern = re.compile(r'^(?P<name>.+?) \(MESSAGES (?P<messages>\d+) UNSEEN (?P<unseen>\d+)\)$')
        match = pattern.match(response_status)
        if match:
            name_from_status = match["name"]
            if unquote(name_from_status) != self.path:
                #Happen for sharing folder. The folder appears as selectable but cannot
                self.can_be_select = False
                self.nb_mails = 0
                self.nb_unseen = 0
                return False
            self.nb_mails = int(match["messages"])
            self.nb_unseen = int(match["unseen"])
            return True
        return False

    def __repr__(self) -> str:
        return str({
            "name": self.name,
            "path": self.path,
            "parent": self.parent,
            "can_be_select": self.can_be_select,
            "has_subfolder": self.has_subfolder,
            "can_set_subfolder": self.can_set_subfolder,
            "flags": self.flags,
            "delimiter": self.delimiter,
            "type": self.type,
            "is_subscribed": self.is_subscribed,
            "nb_mails": self.nb_mails,
            "nb_unseen": self.nb_unseen
        })


def parse_uids_from_bytes(byte_data: bytes) -> Iterator[str]:
    """
    IMAP can answer long list of bytes in this format
    b'1 2 3 4 5 6 7 8 9 10'
    This bytes can be very long (like 10k mail's uid).

    To avoid loading all this in memory by using split,
    this method parse them, decode them and yield them one by one

    :param byte_data: byte array of uids
    :type byte_data: bytes
    :yield: uid sting one by one
    :rtype: Iterator[str]
    """
    current_uid: list[bytes] = []
    for byte in byte_data:
        if byte == ord(' '):
            if current_uid:  # Avoid yielding empty strings
                yield b''.join(current_uid).decode('utf-8')
                current_uid = []
        else:
            current_uid.append(bytes([byte]))
    if current_uid:  # Yield the last UID if there's no trailing space
        yield b''.join(current_uid).decode('utf-8')


class ClientImap(ClientMailServer):
    """
    IMAP client implementation for Dovecot using imaplib.
    """

    def __init__(self, server: str, port: int, encryption: str, auth_mech: str, folders_map: dict,
                 check_cert: str = cs.CERT_TRUSTED, ca_path: str = "", timeout: int = 10) -> None:
        """
        Initialize the IMAP client.

        folders_map is a dict that map folder type (inbox, sent, ...) to the folder name
        check_cert and ca_path set how the server certificate is checked with TLS (see app.utils.tls)
        timeout is the number of seconds to wait for the server, when connecting and for each answer (SOGO_D_IMAP_TIMEOUT)
        """
        super().__init__()
        self.server = server
        self.port   = port
        self.encryption = encryption
        self.auth_mech  = auth_mech.lower() # case-insensitive setting (SOGO_D_IMAP_AUTH_MECH)
        self.check_cert = check_cert
        self.ca_path = ca_path
        self.timeout = timeout
        self.broken = False  # set when the socket was closed after a network error
        self.folders_map_type_to_name = folders_map
        self.folders_map_name_to_type = {v: k for k, v in folders_map.items()}
        if len(self.folders_map_type_to_name) != len(self.folders_map_name_to_type):
            raise BugException("Two or more folders types have the same name", err.ERROR_CONFIG_ERROR)

        self.connection: imaplib.IMAP4 | None = None

        #Set after connection
        self.capabilities: set[str] = set()

        #Set after authentication
        self.default_delimiter: str = ""
        self.default_prefix: str = ""
        self.others_prefixes: dict = {} # dict of {"prefix": "delimiter"}d)
        
        # Namespaces as returned by the server, list of (prefix, delimiter or None)
        self.personal: list[tuple[str, str | None]] = []
        self.other_users: list[tuple[str, str | None]] = []
        self.shared: list[tuple[str, str | None]] = [] #Careful this is the "public namespace" not the shared between user one

    @staticmethod
    def _enable_protocol_log(connection: imaplib.IMAP4) -> None:
        """
        If logger_imap is at DEBUG for this request (level or user trace), write every command and answer
        of this connection to it. The greeting, read when the connection is created, is not written
        """
        if not logger_imap.isEnabledFor(DEBUG):
            return
        setattr(connection, "_mesg", lambda s, secs=None: log_protocol(logger_imap, s))
        connection.debug = 4

    def connect(self) -> None:
        """
        Connect to the IMAP sImapFoldererver according to the encryption.
        Also get the capabilities of the server
        """
        try:
            if self.encryption == cs.SOCKET_ENC_PLAIN:
                self.connection = imaplib.IMAP4(self.server, self.port, timeout=self.timeout)
                self._enable_protocol_log(self.connection)

            elif self.encryption == cs.SOCKET_ENC_EXPLICIT_TLS:
                self.connection = imaplib.IMAP4(self.server, self.port, timeout=self.timeout)
                self._enable_protocol_log(self.connection)
                self.connection.starttls(ssl_context=create_ssl_context(self.check_cert, self.ca_path))

            elif self.encryption == cs.SOCKET_ENC_IMPLICIT_TLS:
                self.connection = imaplib.IMAP4_SSL(self.server, self.port, timeout=self.timeout,
                                                    ssl_context=create_ssl_context(self.check_cert, self.ca_path))
                self._enable_protocol_log(self.connection)
            else:
                raise BugException(f"Unknown encryption given {self.encryption}")
            self.connected = True

            logger_imap.info("Successfully connected to IMAP server %s:%d", self.server, self.port)
        except (gaierror, sock_timeout, TimeoutError, ConnectionRefusedError, imaplib.IMAP4.error, SSLError) as e:
            logger_imap.error("IMAP connection error to %s:%d - %s", self.server, self.port, e)
            raise RequestException(f"IMAP connection error: {e}", err.ERROR_IMAP_CONNECTION_FAILED) from e

    def _exec_imap4_method(self, imap4_method: Callable[P, tuple[str, list]], *args: P.args, **kwargs: P.kwargs) -> tuple[bool, list[bytes]]:
        """
        IMAP4 (and IMAP4_SSL) raise a lot of exception:
        class error(Exception): pass    # Logical errors - debug required
        class abort(error): pass        # Service errors - close and retry
        class readonly(abort): pass     # Mailbox status changed to READ-ONLY

        To avoid writting try/except block each time a IMAP4 method is called,
        we call them with this function that will return a proper, consitant
        tuple

        :param imap4_method: IMAP4 method to call
        :type imap4_method: Callable[P, R]
        :raises RequestException: If the service is unavailable
        :return: True if command succedeed with associate data, False with list of errors
        :rtype: tuple[bool, list[bytes]]
        """
        try:
            typ, data = imap4_method(*args, **kwargs)
            if typ not in {'NO', 'BAD'}:
                if len(data) == 1 and not data[0]:
                    # return an empty list instead
                    data = []
                return True, data
            return False, data
        except imaplib.IMAP4.readonly as e:
            raise BugException(err.ERROR_IMAP_READONLY.m, err.ERROR_IMAP_READONLY) from e
        except imaplib.IMAP4.abort as e:
            raise RequestException(err.ERROR_IMAP_UNAIVALABLE.m, err.ERROR_IMAP_UNAIVALABLE) from e
        except imaplib.IMAP4.error as e:
            # e.args is a tuple of bytes
            logger_imap.warning("IMAP command returns this error %s", e)
            return False, list(e.args)
        except OSError as e:
            # imaplib turns send errors into abort, but lets read errors through, among them
            # the read timeout (TimeoutError). The answer is now out of step with the commands:
            # close the socket so that the next commands fail at once instead of waiting again.
            logger_imap.error("IMAP server %s:%d not answering: %s", self.server, self.port, e)
            self._close_broken_connection()
            raise RequestException(err.ERROR_IMAP_UNAIVALABLE.m, err.ERROR_IMAP_UNAIVALABLE) from e

    def _close_broken_connection(self) -> None:
        """Close the socket after a network error, keeping the imaplib object (its next commands raise abort)."""
        self.broken = True
        self.connected = False
        self.authenticated = False
        if self.connection is not None:
            try:
                self.connection.shutdown()
            except OSError:
                pass

    def login(self, username: str, password: str, authname: str = "") -> None:
        """Login to the IMAP server according to SOGO_D_IMAP_AUTH_MECH

        :param username: The username for authentication.
        :type username: str
        :param password: The password/token/creds for authentication
        :type password: str
        :raises RequestException: If login fails.
        """
        logger_imap.info("Logging in as %s using auth_mech=%s", username, self.auth_mech)
        if self.connection is not None:
            if self.connection.state != "NONAUTH":
                if self.connection.state == "LOGOUT":
                    #Never in the code should we make a login command after a logout, a problem of logic/process here
                    raise BugException(err.ERROR_IMAP_LOGOUT.m, err.ERROR_IMAP_LOGOUT)
                logger_imap.debug("Already Authenticated")
                self.authenticated = True
                return

            #Disable imaplib logger as it prints the password
            cur_debug = self.connection.debug
            self.connection.debug = 0
            if self.auth_mech == "login":
                logger_imap.info("> b'LOGIN %s <plain_password>", username)
                success, datas = self._exec_imap4_method(self.connection.login, username, password)
            elif self.auth_mech in ("plain", "xoauth2", "oauthbearer"):
                if not authname:
                    authname = username
                conn_by_mech = {
                    "plain": lambda _: f"{authname}\0{username}\0{password}",
                    "xoauth2": lambda _: f"user={username}\x01auth=Bearer {password}\x01\x01",
                    "oauthbearer": lambda _: f"n,a={username},\x01host={self.server}\x01port={self.port}\x01auth=Bearer {password}\x01\x01"
                }
                # The ignores comments are here because mypy is drunk and don't know what IMAP4.authenticate expects or returns
                auth_mech = self.auth_mech.upper()
                logger_imap.info("> b'AUTH %s %s <plain_password>", auth_mech, username)
                success, datas = self._exec_imap4_method(self.connection.authenticate, # type: ignore [arg-type]
                                                         auth_mech,
                                                         conn_by_mech[self.auth_mech]) # type: ignore [arg-type]
            else:
                raise BugException(f"Unsupported imap authentication mechanism: {self.auth_mech}", err.ERROR_IMAP_UNKNWON_AUTH_MECH)
            if not success:
                #errors are in datas
                logger_imap.error("Cannot login to IMAP server: %s, for account %s", datas, username)
                first_error = datas[0] if isinstance(datas[0], str) else datas[0].decode()
                if first_error.startswith("[AUTHENTICATIONFAILED]"):
                    raise RequestException(f"Failed to login to IMAP server: {datas} ", err.ERROR_IMAP_UNAUTHORIZED)
                raise RequestException(f"Cannot login to IMAP server: {datas}", err.ERROR_IMAP_FAILED)
            self.authenticated = True

            #Reset the logger
            self.connection.debug = cur_debug

            #Get capabilities
            capabilities: bytes = self.connection.response('CAPABILITY')[1][0]
            if capabilities is None:
                #Issue on getting the capabilities starting at pyhton 3.14.7 -> https://github.com/python/cpython/issues/155775
                # The capabiltiies are nos in the datas [b'[CAPABILITY IMAP4rev1 XXX YYY ...] Logged in']
                raw = datas[0].decode()
                if raw.startswith("[CAPABILITY ") and raw.endswith("] Logged in"):
                    self.capabilities = set(raw[12:-11].split())
            else:
                self.capabilities = set(capabilities.decode().split())
            if not self.capabilities:
                # The server did not send its capabilities with the login response: ask for them
                # (they may differ from the pre-authentication ones, e.g. MOVE, ACL...).
                success, cap_datas = self._exec_imap4_method(self.connection.capability)
                if success and cap_datas and cap_datas[0]:
                    self.capabilities = set(cap_datas[0].decode().split())

            #Get namespace
            self.namespace()
        else:
            raise BugException("self.connection is still None, meaning self.connect() method didn't catch or raise correctly an error")

    def namespace(self) -> None:
        """
        Request the namespaces accessible for this user
        https://datatracker.ietf.org/doc/html/rfc9051#section-6.3.10

        There is a lot to say about namespace but what we want here is to
        get the delimiter for the associated prefix.
        The first personal namespace is the default one, every other namespace
        (secondary personal, other users and shared) goes to self.others_prefixes.

        :raises RequestException: If the NAMESPACE command fails or its response is malformed.
        :raises BugException: If the client is not authenticated.
        """
        if self.connection is None or not self.authenticated:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehand")

        success, datas = self._exec_imap4_method(self.connection.namespace)
        if not success:
            raise RequestException("Failed to get namespaces", err.ERROR_IMAP_FAILED)

        try:
            self.personal, self.other_users, self.shared = _parse_namespace_response(datas[0].decode())
        except ValueError as e:
            logger_imap.error("%s", e)
            raise RequestException("Failed to parse namespaces", err.ERROR_IMAP_FAILED) from e

        if self.personal:
            prefix, delimiter = self.personal[0]
            self.default_prefix = prefix
            # A NIL delimiter means a flat namespace, without hierarchy
            self.default_delimiter = delimiter or ""

        for prefix, delimiter in self.personal[1:] + self.other_users + self.shared:
            # An empty prefix would match every folder path in self._get_delimiter_for
            if prefix:
                self.others_prefixes[prefix] = delimiter or self.default_delimiter

    def _get_delimiter_for(self, folder_path:str) -> str:
        """
        Return the delimiter for this folder path
        """
        for prefix, delimiter in self.others_prefixes.items():
            if folder_path.startswith(prefix):
                return delimiter
        return self.default_delimiter

    def is_folder_owned(self, folder_path: str) -> bool:
        """
        Tell if the folder belongs to the logged user, meaning it is not in an "other users"
        or "shared" namespace (i.e. it was not shared with the user).

        :param folder_path: Real IMAP path of the folder
        :type folder_path: str
        :return: True if the logged user owns the folder
        :rtype: bool
        """
        return not any(folder_path.startswith(prefix) for prefix, _ in self.other_users)

    def get_folder_owner(self, folder_path: str) -> str | None:
        """
        Return the IMAP login of the user who shared this folder with the logged user

        :param folder_path: Path of the folder
        :type folder_path: str
        :return: The owner, i.e. the first level under the "other users" namespace
            (shared/bob@example.org/Projects), None if the logged user owns the folder
        :rtype: str | None
        """
        for prefix, delimiter in self.other_users:
            if folder_path.startswith(prefix):
                relative_path = folder_path[len(prefix):]
                return (relative_path.split(delimiter, 1)[0] if delimiter else relative_path) or None
        return None


#########
#FOLDERS#
#########

    def _imap_list_folders(self, folder_path: str = '"*"') -> Iterator[ImapFolder]:
        """
        Simply list all mailboxes (folders) and yield the decoded result
        https://datatracker.ietf.org/doc/html/rfc9051#name-list-response
        '(\\attr1 \\attr2) "." name (optional extended field)'

        We use the LIXT-EXTENDED and LIST-STATUS to only make one request
        https://www.iana.org/assignments/imap-list-extended/imap-list-extended.xhtml
        
        :param folder_path: The name of the specific folder to list. Leave empty to list all.
        :type folder_path: str, Optionnal 
        :raises RequestException: If not connected to the server.
        :raises RequestException: If listing mailboxes fails.
        :return: A list of mailbox names.
        :rtype: list[bytes]
        """
        if self.connection is not None and self.authenticated:
            datas_status: list[bytes] = []
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)
            if {"LIST-EXTENDED", "LIST-STATUS"}.issubset(self.capabilities):
                success, _ = self._exec_imap4_method(self.connection.xatom,\
                                                         "LIST", '""', folder_path, 'RETURN (STATUS (MESSAGES UNSEEN) SUBSCRIBED CHILDREN)')
                if not success:
                    raise RequestException("Failed to list mailboxes", err.ERROR_IMAP_FAILED)
                if success:
                    success_list, datas_list = self._exec_imap4_method(self.connection.response, 'LIST')
                    if not success_list:
                        raise RequestException(f"Failed to list mailboxes: {datas_list}", err.ERROR_IMAP_FAILED)
                    if not datas_list:
                        # No mailbox matched the pattern (e.g. no children, or the
                        # base folder doesn't exist): nothing to yield, not an error.
                        return
                    success_status, datas_status = self._exec_imap4_method(self.connection.response, 'STATUS')
                    if not success_status:
                        raise RequestException(f"Failed to status mailboxes: {datas_status}", err.ERROR_IMAP_FAILED)
                    idx_status = 0
                    for data in datas_list:
                        status = datas_status[idx_status]
                        folder = ImapFolder()
                        status_sync = folder.init_from_list_extended_response(data.decode(), status.decode(), self.folders_map_name_to_type)
                        if status_sync:
                            idx_status += 1
                        yield folder
            else:
                success, datas = self._exec_imap4_method(self.connection.list, '""', folder_path)
                if not success:
                    raise RequestException(f"Failed to list mailboxes: {datas}", err.ERROR_IMAP_FAILED)
                for data in datas:
                    folder = ImapFolder()
                    folder.init_from_list_response(data.decode(), self.folders_map_name_to_type)
                    yield folder
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def list_folders(self, with_rights: bool = False) -> list[dict[str, Any]]:
        """list all mailboxes with detailed information including children.

        This method retrieves all top-level folders and their complete hierarchy
        with detailed information for each folder including message counts, subscriptions, etc.

        With with_rights, the logged user's own raw rights are added to each folder (MYRIGHTS).
        If the server has no ACL capability, the user is considered owner of everything.

        :param with_rights: Also fetch the logged user's rights on each folder.
        :type with_rights: bool

        :raises RequestException: If not connected to the server.
        :raises RequestException: If listing mailboxes fails.
        :return: A list of folder dictionaries with full details and nested children.
        :rtype: list[dict[str, Any]]
        """
        if self.connection is not None and self.authenticated:
            # list all folders at once
            children_to_adopt: dict[str, list[dict]] = {}
            # Every folder already processed, whatever its depth, to find the parent of the next ones
            folders_by_path: dict[str, dict] = {}
            root_folders: list[dict] = []
            for folder in self._imap_list_folders():
                # Check subscription status
                if folder.is_subscribed is None:
                    folder.is_subscribed = self._is_folder_subscribed(folder.path)

                # Get message counts (unseen and total)
                if folder.nb_mails is None or folder.nb_unseen is None:
                    folder.nb_mails, folder.nb_unseen = self._get_folder_message_counts(folder.path)

                url_path = folder.path
                if folder.delimiter != ".":
                    url_path = folder.path.replace(folder.delimiter, ".")

                folder_details: dict[str, Any] = {
                    cs.FOLDER_NAME: folder.name,
                    cs.FOLDER_PATH: folder.path,
                    cs.FOLDER_URL_PATH: url_path,
                    cs.FOLDER_FILTER_PATH: folder.path,
                    cs.FOLDER_DELIMITER: folder.delimiter,
                    cs.FOLDER_TYPE: folder.type,
                    cs.FOLDER_FLAGS: folder.flags,
                    cs.FOLDER_CHILDREN: [],
                    cs.FOLDER_SELECTABLE: folder.can_be_select,
                    cs.FOLDER_SUSBCRIBED: int(folder.is_subscribed),
                    cs.FOLDER_UNSEEN: folder.nb_unseen,
                    cs.FOLDER_COUNT: folder.nb_mails
                }
                if with_rights:
                    folder_details[cs.FOLDER_RIGHTS] = self._get_folder_rights_for_list(folder)

                folders_by_path[folder.path] = folder_details

                #Check if children were already proccessed and are waiting
                children = children_to_adopt.pop(folder.path, [])
                if children:
                    folder_details["children"] = children

                #If has a parent, check if it was already proccesssed
                if folder.parent:
                    #Check if parent has already been processed
                    if folder.parent in folders_by_path:
                        #If yes, simply add it to the list
                        parent_folder_children:list = folders_by_path[folder.parent]["children"]
                        parent_folder_children.append(folder_details)
                    else:
                        #If not, update the children to adopt dict that will be used when it the folder parent turn
                        if folder.parent in children_to_adopt:
                            children_to_adopt[folder.parent] += [folder_details]
                        else:
                            children_to_adopt[folder.parent] = [folder_details]
                else:
                    root_folders.append(folder_details)

            return root_folders
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def _get_folder_rights_for_list(self, folder: ImapFolder) -> str:
        """Return the logged user's raw rights on a listed folder, never failing the whole list.

        A non selectable folder (e.g. a shared namespace root) has no rights.
        """
        if not folder.can_be_select:
            return ""
        return self._get_my_rights_raw_or_empty(folder.path)

    def _get_my_rights_raw_or_empty(self, folder_path: str) -> str:
        """Return the logged user's raw rights on a real IMAP folder path, never failing.

        If the server has no ACL capability, the user is considered owner of everything.
        If MYRIGHTS fails, the user has no rights on the folder.
        """
        if "ACL" not in self.capabilities:
            return ALL_IMAP_RIGHTS
        try:
            # folder_path is the real IMAP path: it must not go through _fix_folder_path, which
            # would turn the '.' of a shared folder's owner email (shared/user@example.org) into
            # the delimiter
            return self._imap_my_rights_raw(folder_path)
        except RequestException as ex:
            logger_imap.warning("Failed to get own rights for folder '%s': %s", folder_path, str(ex))
            return ""

    def get_my_rights_raw_for_folders(self, folder_paths: list[str]) -> dict[str, str]:
        """Get the logged user's raw rights on several folders, one MYRIGHTS per distinct folder.

        :param folder_paths: Real IMAP folder paths (as returned by list_folders or
            get_folder_with_subfolders), used as is.
        :type folder_paths: list[str]
        :return: folder path -> raw IMAP ACL rights characters (empty string if they can't be read).
        :rtype: dict[str, str]
        """
        if self.connection is not None and self.authenticated:
            rights_by_folder: dict[str, str] = {}
            for folder_path in folder_paths:
                if folder_path not in rights_by_folder:
                    rights_by_folder[folder_path] = self._get_my_rights_raw_or_empty(folder_path)
            return rights_by_folder
        raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")
    def get_all_tags(self) -> set[str]:
        """List all distinct tags (IMAP flags/keywords) used across every mail of every folder.

        For each selectable folder, EXAMINE (read-only SELECT) is used to retrieve the
        untagged FLAGS response, without fetching any message. The cost is therefore
        proportional to the number of folders, not to the number of messages.

        The system flags \\Deleted, \\Draft, \\Flagged, \\Seen and \\Answered are excluded
        (case-insensitive, as IMAP flags are). Returned tags are raw IMAP values (not decoded).

        :return: Set of tag names.
        :rtype: set[str]
        :raises RequestException: If not connected to the server.
        """
        if self.connection is not None and self.authenticated:
            tags: set[str] = set()
            for folder in self._imap_list_folders():
                if not folder.can_be_select:
                    continue
                try:
                    self.select_mailbox(folder.path, readonly=True)
                except RequestException as e:
                    logger_imap.warning("get_all_tags: could not examine folder '%s': %s", folder.path, e)
                    continue
                _, flags_data = self.connection.response('FLAGS')
                for raw_flags in flags_data:
                    if not raw_flags:
                        continue
                    tags.update(
                        flag for flag in raw_flags.decode().strip('()').split()
                        if flag.lower() not in _EXCLUDED_SYSTEM_TAGS
                    )
            return tags
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def _imap_create_folder(self, folder_path: str, auto_sub:bool = True, no_error_if_exist:bool = False) -> None:
        """
        Create a new folder (mailbox) on the IMAP server.

        :param folder_path: The name of the folder to create.
        :type folder_path: str
        :raises RequestException: If folder creation fails.
        """
        logger_imap.debug("Creating folder '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            folder_path = quote(self._fix_folder_path(folder_path))

            success, datas = self._exec_imap4_method(self.connection.create, folder_path)
            if not success:
                if datas[0].decode().startswith("[ALREADYEXISTS]"):
                    if no_error_if_exist:
                        return None
                    raise RequestException(f"Folder '{folder_path}' already exist", err.ERROR_FOLDER_ALREADY_EXIST)
                raise RequestException(f"Failed to create folder '{folder_path}': {datas}.", err.ERROR_IMAP_FAILED)
            if auto_sub:
                self.subscribe_folder(folder_path)
            return None
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def _get_special_folder_type(self, folder_path: str) -> str | None:
        """
        Get the special type (sent, junk, trash...) of a folder.

        :param folder_path: The folder path, quoted or not.
        :type folder_path: str
        :return: The folder type, or None if it is a NORMAL folder.
        :rtype: str | None
        """
        folder_type = self.folders_map_name_to_type.get(unquote(folder_path), cs.MAIL_FOLDER_NORMAL)
        if folder_type == cs.MAIL_FOLDER_NORMAL:
            return None
        return folder_type

    def _create_special_folder_if_missing(self, folder_path: str) -> bool:
        """
        Create the folder if it is a special one (any type but MAIL_FOLDER_NORMAL).
        Meant to be called when writing mails into a folder fails because it does not exist:
        special folders are created on demand by write actions only (never by read actions).

        :param folder_path: The folder path, quoted or not.
        :type folder_path: str
        :return: True if the folder is special (and does exist now), False if it is a NORMAL folder.
        :rtype: bool
        :raises RequestException: If folder creation fails.
        """
        folder_type = self._get_special_folder_type(folder_path)
        if folder_type is None:
            return False
        logger_imap.info("Folder '%s' does not exist but is of special type '%s', creating it", folder_path, folder_type)
        self._imap_create_folder(folder_path, auto_sub=True, no_error_if_exist=True)
        return True

    def create_folder(self, folder_name: str, parent_path:str = "", auto_sub:bool = True) -> str:
        """
        Create a new folder (mailbox) on the IMAP server.

        :param folder_name: The name of the folder to create.
        :type folder_name: str
        :raises RequestException: If folder creation fails.
        """
        logger_imap.debug("Creating folder '%s'", folder_name)
        if parent_path:
            delimiter = self._get_delimiter_for(parent_path)
            new_folder_path = f"{parent_path}{delimiter}{folder_name}"
        else:
            delimiter = self._get_delimiter_for(folder_name)
            new_folder_path = folder_name
        new_folder_path = quote(new_folder_path)
        if delimiter in folder_name:
            raise RequestException("Cannot create a folder whose name contains the delimiter", err.ERROR_FOLDER_DELIMITER)
        self._imap_create_folder(new_folder_path, auto_sub)
        return new_folder_path

    def _fix_folder_path(self, folder_path: str) -> str:
        """
        Ensure the folder path is ASCII or utf7 encode and return it unchanged.

        :param folder_path: The folder path as received from the API.
        :type folder_path: str
        :return: The folder path, unchanged.
        :rtype: str
        """
        if not folder_path.isascii() or "&" in folder_path:
            folder_path = imap_utf7_encode(folder_path)

        return folder_path

    def get_one_folder(self, folder_path: str) -> dict[str, Any]:
        """
        Get info on one folder
        """
        if self.connection is not None and self.authenticated:
            folder_path = quote(self._fix_folder_path(folder_path))

            folders = list(self._imap_list_folders(folder_path))
            if len(folders) > 1:
                raise RequestException(f"List of {folder_path} returns more than on result", err.ERROR_FOLDER_NOT_UNIQUE)
            if len(folders) == 0:
                raise RequestException(f"List of {folder_path} returns no result", err.ERROR_FOLDER_NAME_NOT_FOUND)

            folder = folders[0]
            if folder.is_subscribed is None:
                folder.is_subscribed = self._is_folder_subscribed(folder.path)

            # Get message counts (unseen and total)
            if folder.nb_mails is None or folder.nb_unseen is None:
                folder.nb_mails, folder.nb_unseen = self._get_folder_message_counts(folder.path)

            url_path = folder.path
            if folder.delimiter != ".":
                url_path = folder.path.replace(folder.delimiter, ".")

            return {
                    cs.FOLDER_NAME: folder.name,
                    cs.FOLDER_PATH: folder.path,
                    cs.FOLDER_URL_PATH: url_path,
                    cs.FOLDER_FILTER_PATH: folder.path,
                    cs.FOLDER_DELIMITER: folder.delimiter,
                    cs.FOLDER_TYPE: folder.type,
                    cs.FOLDER_FLAGS: folder.flags,
                    cs.FOLDER_CHILDREN: [],
                    cs.FOLDER_SELECTABLE: folder.can_be_select,
                    cs.FOLDER_SUSBCRIBED: int(folder.is_subscribed),
                    cs.FOLDER_UNSEEN: folder.nb_unseen,
                    cs.FOLDER_COUNT: folder.nb_mails
                }
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def _imap_delete(self, folder_path:str, delimiter:str, do_children:bool = True) -> None:
        """
        Delete imap folder

        :param folder_path: Path fo the folder to delete
        :type folder_path: str
        :param delimiter: delimiter for this folder
        :type delimiter: str
        :param do_children: Delete the children too, defaults to True
        :type do_children: bool, optional
        :raises RequestException: If any failure
        """
        if self.connection is not None and self.authenticated:
            if do_children:
                #List all subfolders within it
                pattern_folder_path = quote(f"{folder_path}{delimiter}*")
                for folder in self._imap_list_folders(pattern_folder_path):
                    self._exec_imap4_method(self.connection.delete, folder.path)
            quoted_folder_path = quote(folder_path)
            success, _ = self._exec_imap4_method(self.connection.delete, quoted_folder_path)
            if not success:
                raise RequestException(f"Failed to delete folder '{folder_path}' or one of its children", err.ERROR_IMAP_FAILED)

    def _imap_move_folder_to_trash(self, folder_path:str, delimiter:str, do_children:bool = True) -> None:
        """
        Move a folder (meaning rename in imap) to the trash folders

        :param folder_path: Path fo the folder to move
        :type folder_path: str
        :param delimiter: delimiter for this folder
        :type delimiter: str
        :param do_children: Delete the children too, defaults to True
        :type do_children: bool, optional
        :raises RequestException: If any failure
        """
        if self.connection is not None and self.authenticated:
            folder_trash_path = self.folders_map_type_to_name[cs.MAIL_FOLDER_TRASH]
            #Ensure that trash folder exist:
            self._imap_create_folder(folder_path=folder_trash_path, no_error_if_exist=True)
            if do_children:
            #List all subfolders within it
                pattern_folder_path = quote(f"{folder_path}{delimiter}*")
                for folder in self._imap_list_folders(pattern_folder_path):
                    new_folder_path = imap_join_folders(delimiter, folder_trash_path, folder.path)
                    self._exec_imap4_method(self.connection.rename, folder.path, new_folder_path)
            new_folder_path = imap_join_folders(delimiter, folder_trash_path, folder_path)
            quoted_folder_path = quote(folder_path)
            success, _ = self._exec_imap4_method(self.connection.rename, quoted_folder_path, new_folder_path)
            if not success:
                raise RequestException(f"Failed to moving folder to trash '{folder_path}' or one of its children", err.ERROR_IMAP_FAILED)

    def delete_folder(self, folder_path: str, do_children:bool = True) -> None:
        """
        Delete a folder (mailbox) from the IMAP server.

        Two possibilities:
        If the folder is already in the trash, simply delete it
        If the folder is not in the trash

        :param folder_path: The name of the folder to delete.
        :type folder_path: str
        :raises RequestException: If folder deletion fails.
        """
        logger_imap.debug("Deleting folder '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            folder_path = self._fix_folder_path(folder_path)

            delimiter = self._get_delimiter_for(folder_path)
            if folder_path.startswith(self.folders_map_type_to_name[cs.MAIL_FOLDER_TRASH]):
                self._imap_delete(folder_path, delimiter, do_children)
            else:
                #If not in trash, rename it to be trash children
                self._imap_move_folder_to_trash(folder_path, delimiter, do_children)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def rename_folder(self, old_name: str, new_name: str) -> None:
        """Rename a folder (mailbox) on the IMAP server.

        :param old_name: The current name of the folder.
        :type old_name: str
        :param new_name: The new name for the folder.
        :type new_name: str
        :raises RequestException: If not connected to the server or if renaming fails.
        """
        logger_imap.debug("Renaming folder from '%s' to '%s'", old_name, new_name)
        if self.connection is not None and self.authenticated:
            if not old_name.isascii() or not new_name.isascii():
                raise RequestException(f"Mailbox name is not ascii: {old_name} and/or {new_name}", err.ERROR_IMAP_NOT_ASCII)
            old_name = quote(old_name)
            new_name = quote(new_name)

            success, datas = self._exec_imap4_method(self.connection.rename, old_name, new_name)
            if not success:
                if datas[0].decode().startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{old_name}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                if datas[0].decode().startswith("[CANNOT] Renaming"):
                    raise RequestException(f"Folder '{old_name}' cannot be renamed", err.ERROR_FOLDER_CANNOT_RENAME)
                if datas[0].decode().startswith("[ALREADYEXISTS]"):
                    raise RequestException(f"Folder '{new_name}' already exist", err.ERROR_FOLDER_ALREADY_EXIST)
                raise RequestException(f"Failed to rename {old_name}", err.ERROR_IMAP_FAILED)
            logger_imap.info("Successfully renamed folder from '%s' to '%s'", old_name, new_name)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def expunge_folder(self, folder_path: str, do_children: bool = True) -> int:
        """Expunge all deleted messages in the specified mailbox.

        :param mailbox: The name listof the mailbox to expunge.
        :type mailbox: str
        :return: The number of messages that were expunged (permanently deleted).
        :rtype: int
        :raises RequestException: If not connected to the server.
        :raises RequestException: If expunging fails.
        """
        logger_imap.debug("Expunging mailbox '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            folder_path = self._fix_folder_path(folder_path)

            expunged_count = 0
            if do_children:
            #List all subfolders within it
                delimiter = self._get_delimiter_for(folder_path)
                pattern_folder_path = quote(f"{folder_path}{delimiter}*")
                for folder in self._imap_list_folders(pattern_folder_path):
                    expunged_count += self.expunge_folder(folder.path, do_children=False)

            folder_path = quote(folder_path)
            self.select_mailbox(folder_path)
            success, datas = self._exec_imap4_method(self.connection.expunge)
            if not success:
                raise RequestException(f"Failed to expunge mailbox {folder_path}", err.ERROR_IMAP_FAILED)
            expunged_count += len(datas)

            logger_imap.info("Expunge %d message(s) from mailbox '%s'", expunged_count, folder_path)
            return expunged_count
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")


    def purge_folder(self, folder_path: str, before_date: str = "", do_children: bool = True, permanently: bool = False) -> int:
        """Mark all mails in a folder as deleted (optionally before a specific date).

        This is an atomic operation that marks mails with the \\Deleted flag.
        To permanently remove them, call expunge_folder() afterward.

        :param folder_path: The name of the folder to purge.
        :type folder_path: str
        :param before_date: Optional date string (YYYY-MM-DD). Only mails before this date will be marked as deleted.
        :type before_date: str | None
        :return: Number of messages that were successfully marked as deleted.
        :rtype: int
        :raises RequestException: If not connected to the server or if the operation fails.
        """
        logger_imap.debug("Purging mailbox '%s' with date filter: %s", folder_path, before_date)
        if self.connection is not None and self.authenticated:
            folder_path = self._fix_folder_path(folder_path)

            nb_mails = 0
            if do_children:
            #List all subfolders within it
                delimiter = self._get_delimiter_for(folder_path)
                pattern_folder_path = quote(f"{folder_path}{delimiter}*")
                for folder in self._imap_list_folders(pattern_folder_path):
                    nb_mails += self.purge_folder(folder.path, before_date, do_children=False, permanently=permanently)

            # Mark each mail as deleted using UID STORE; count successful operations
            folder_path = quote(folder_path)
            self.select_mailbox(folder_path)
            mail_uid_iter = self.get_mail_uids_before_date(folder_path, before_date, exclude_deleted=True)
            nb_mails += self.uid_store_flags(mail_uid_iter, ['\\Deleted'], operation='+FLAGS')

            if permanently:
                #expunge the folders
                self.expunge_folder(folder_path)
            return nb_mails
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")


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
        if self.connection is not None and self.authenticated:
            folder_path = self._fix_folder_path(folder_path)
            folder_paths = [folder_path]

            if include_subfolders:
                delimiter = self._get_delimiter_for(folder_path)
                pattern_folder_path = quote(f"{folder_path}{delimiter}*")
                for folder in self._imap_list_folders(pattern_folder_path):
                    if folder.can_be_select:
                        folder_paths.append(folder.path)

            return folder_paths
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")


    def _is_folder_subscribed(self, folder_path: str) -> bool:
        """Check if a folder is subscribed.

        :param folder_path: The name of the folder.
        :type folder_path: str
        :return: True if subscribed, False otherwise.
        :rtype: bool
        """
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)

            success, datas = self._exec_imap4_method(self.connection.lsub, '""', folder_path)
            if success:
                #If datas is empty, it means the folder is not subscribed
                return bool(datas)
            # if server returned an error status, surface it
            raise RequestException(f"Failed to check subscription status for '{folder_path}' (IMAP response: {datas})")
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def subscribe_folder(self, folder_path: str) -> None:
        """Subscribe to a folder on the IMAP server.

        :param folder_path: The name of the folder to subscribe to.
        :type folder_path: str
        :raises RequestException: If not connected to the server or if subscription fails.
        """
        logger_imap.debug("Subscribing to folder '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)

            success, datas = self._exec_imap4_method(self.connection.subscribe, folder_path)
            if not success:
                if datas[0].decode().startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to subscribe to {folder_path}", err.ERROR_IMAP_FAILED)
            logger_imap.info("Successfully subscribe to folder '%s'", folder_path)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def unsubscribe_folder(self, folder_path: str) -> None:
        """Unsubscribe from a folder on the IMAP server.

        :param folder_path: The name of the folder to unsubscribe from.
        :type folder_path: str
        :raises RequestException: If not connected to the server or if unsubscription fails.
        """
        logger_imap.debug("Unsubscribing from folder '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)

            success, datas = self._exec_imap4_method(self.connection.unsubscribe, folder_path)
            if not success:
                if datas[0].decode().startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to unsubscribe to {folder_path}", err.ERROR_IMAP_FAILED)
            logger_imap.info("Successfully unsubscribe to folder '%s'", folder_path)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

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
        logger_imap.debug("Getting ACL for folder '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            folder_path = self._fix_folder_path(folder_path)
            folder_path = quote(folder_path)
            success, datas = self._exec_imap4_method(self.connection.getacl, folder_path)
            if not success:
                if datas[0].decode().startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to unsubscribe to {folder_path}", err.ERROR_IMAP_FAILED)

            # Parse the response: data[0] is typically bytes like b'INBOX identifier1 rights1 identifier2 rights2 ...'
            for identifier, imap_rights in _parse_getacl_response(datas[0].decode()):
                # Convert IMAP rights string to SOGo rights dictionary
                yield (identifier, _convert_imap_to_rights(imap_rights))
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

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
        # Convert SOGo rights dictionary to IMAP rights string
        imap_rights = _convert_rights_to_imap(rights)

        logger_imap.debug("Setting ACL for folder '%s', identifier '%s', SOGo rights %s -> IMAP rights '%s'", folder_path, identifier, rights, imap_rights)
        if self.connection is not None and self.authenticated:
            folder_path = self._fix_folder_path(folder_path)
            folder_path = quote(folder_path)

            success, datas = self._exec_imap4_method(self.connection.setacl, folder_path, identifier, imap_rights)
            if not success:
                if datas[0].decode().startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to unsubscribe to {folder_path}", err.ERROR_IMAP_FAILED)

            logger_imap.info("Successfully set ACL for folder '%s', identifier '%s', IMAP rights '%s'",
                           folder_path, identifier, imap_rights)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def delete_acl(self, folder_path: str, identifier: str) -> None:
        """Delete ACL rights for a specific user/identifier on a folder.

        Uses the IMAP DELETEACL command to remove all permissions for an identifier.

        :param folder_path: The name of the folder.
        :type folder_path: str
        :param identifier: The user identifier to remove ACL for.
        :type identifier: str
        :raises RequestException: If not connected to the server or if deleting ACL fails.
        """
        logger_imap.debug("Deleting ACL for folder '%s', identifier '%s'", folder_path, identifier)
        if self.connection is not None and self.authenticated:
            folder_path = self._fix_folder_path(folder_path)
            folder_path = quote(folder_path)

            success, datas = self._exec_imap4_method(self.connection.deleteacl, folder_path, identifier)
            if not success:
                if datas[0].decode().startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to unsubscribe to {folder_path}", err.ERROR_IMAP_FAILED)
            logger_imap.info("Successfully deleted ACL for folder '%s', identifier '%s'", folder_path, identifier)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def get_my_rights_raw(self, folder_path: str) -> str:
        """Get the raw rights the logged user has on a folder, with no SOGo rights conversion.

        Uses the IMAP MYRIGHTS command (RFC 4314): works on the user's own folders as well as
        on folders shared with them.

        :param folder_path: The name of the folder.
        :type folder_path: str
        :return: raw IMAP ACL rights characters (e.g. "lrswipkxtea").
        :rtype: str
        :raises RequestException: If not connected to the server or if getting rights fails.
        """
        return self._imap_my_rights_raw(self._fix_folder_path(folder_path))

    def _imap_my_rights_raw(self, folder_path: str) -> str:
        """Same as get_my_rights_raw but folder_path is used as is (real IMAP path)."""
        logger_imap.debug("Getting own rights for folder '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            folder_path = quote(folder_path)
            success, datas = self._exec_imap4_method(self.connection.myrights, folder_path)
            first = datas[0] if datas else None
            if not success or first is None:
                first_error = first if isinstance(first, str) else (first.decode() if first else "")
                if first_error.startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to get own rights for {folder_path}: {first_error}", err.ERROR_IMAP_FAILED)

            # Response is like b'INBOX lrswipkxtea' or b'"My folder" lr': rights are the last token
            parts = first.decode().split()
            return parts[-1] if len(parts) > 1 else ""
        raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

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
        logger_imap.debug("Getting raw ACL for folder '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            folder_path = self._fix_folder_path(folder_path)
            folder_path = quote(folder_path)
            success, datas = self._exec_imap4_method(self.connection.getacl, folder_path)
            if not success:
                first_error = datas[0] if isinstance(datas[0], str) else datas[0].decode()
                if first_error.startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to get ACL for {folder_path}: {first_error}", err.ERROR_IMAP_FAILED)

            # Parse the response: data[0] is typically bytes like b'INBOX identifier1 rights1 identifier2 rights2 ...'
            yield from _parse_getacl_response(datas[0].decode())
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def set_acl_raw(self, folder_path: str, identifier: str, imap_rights: str) -> None:
        """Set ACL rights for a specific user/identifier on a folder, with no SOGo rights conversion.

        Uses the IMAP SETACL command directly with the given IMAP rights characters (e.g.
        "lrswipkxtea"), for callers that already work with their own rights-code correspondence
        table instead of the legacy SOGo rights dictionary.

        :param folder_path: The name of the folder.
        :type folder_path: str
        :param identifier: The user identifier (email, username, or special like 'anyone').
        :type identifier: str
        :param imap_rights: Raw IMAP ACL rights characters to grant (empty string revokes all).
        :type imap_rights: str
        :raises RequestException: If not connected to the server or if setting ACL fails.
        """
        logger_imap.debug("Setting raw ACL for folder '%s', identifier '%s', IMAP rights '%s'", folder_path, identifier, imap_rights)
        if self.connection is not None and self.authenticated:
            folder_path = self._fix_folder_path(folder_path)
            folder_path = quote(folder_path)

            success, datas = self._exec_imap4_method(self.connection.setacl, folder_path, identifier, imap_rights)
            if not success:
                first_error = datas[0] if isinstance(datas[0], str) else datas[0].decode()
                if first_error.startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to set ACL for {folder_path}: {first_error}", err.ERROR_IMAP_FAILED)

            logger_imap.info("Successfully set raw ACL for folder '%s', identifier '%s', IMAP rights '%s'",
                           folder_path, identifier, imap_rights)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

#######
#MAILS#
#######

    def _imap_select(self, mailbox: str, readonly: bool) -> tuple[bool, list[bytes]]:
        """
        Send SELECT (or EXAMINE if readonly) for an already quoted mailbox.

        :param mailbox: The quoted mailbox to select.
        :type mailbox: str
        :param readonly: Open the mailbox with EXAMINE (read-only). If False and the server
            only grants read-only access, the mailbox is re-opened with EXAMINE.
        :type readonly: bool
        :return: The result of _exec_imap4_method
        :rtype: tuple[bool, list[bytes]]
        """
        if self.connection is None:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")
        try:
            return self._exec_imap4_method(self.connection.select, mailbox, readonly)
        except BugException as e:
            # The server answered [READ-ONLY] to SELECT (e.g. shared folder without s/w/t/e rights).
            # imaplib raises in that case and would keep raising on every following command,
            # so re-select the mailbox with EXAMINE to open it read-only.
            if readonly or e.error is not err.ERROR_IMAP_READONLY:
                raise
            logger_imap.info("Mailbox '%s' is read-only, selecting it with EXAMINE", mailbox)
            return self._exec_imap4_method(self.connection.select, mailbox, True)

    def select_mailbox(self, mailbox: str, readonly: bool = False, create_if_special: bool = False) -> int:
        """Select a mailbox

        In imap logic a mailbox must be selected before doing any action to it.

        There is a readonly mode where a mailbox cannot received modifying command.
        
        :param mailbox: The mailbox to select.
        :type mailbox: str
        :param readonly: Open the mailbox with EXAMINE (read-only). If False and the server
            only grants read-only access, the mailbox is re-opened with EXAMINE.
        :type readonly: bool
        :param create_if_special: Create the mailbox if it does not exist and is a special folder.
            Only meant for selecting a mailbox in order to write mails into it.
        :type create_if_special: bool
        :raises RequestException: If selecting the mailbox fails.
        :return: The number of messages in the selected mailbox.
        """
        logger_imap.debug("Selecting mailbox '%s'", mailbox)
        if self.connection is not None and self.authenticated:
            if not mailbox.isascii():
                raise RequestException(f"Mailbox name is not ascii: {mailbox}", err.ERROR_IMAP_NOT_ASCII)
            mailbox = quote(self._fix_folder_path(mailbox))
            success, datas = self._imap_select(mailbox, readonly)
            if (not success and create_if_special and _is_mailbox_nonexistent_error(datas)
                    and self._create_special_folder_if_missing(mailbox)):
                success, datas = self._imap_select(mailbox, readonly)
            if not success:
                if _is_mailbox_nonexistent_error(datas):
                    raise RequestException(f"Folder '{mailbox}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                logger_imap.error("Cannot select folder %s: %s", mailbox, datas)
                raise RequestException(f"Failed to select folder {mailbox}", err.ERROR_IMAP_FAILED)
            nb_mails = int(datas[0])
            return nb_mails
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def uid_copy(self, mail_uid: str|list|Iterator, dest_mailbox: str) -> None:
        """
        Copy a mail from the selected folder to another folder

        :param mail_uid: uid of the mail
        :type mail_uid: int | str
        :param dest_mailbox: folder where to copy to
        :type dest_mailbox: str
        :raises RequestException: if dest_mailbox is not ascii
        :raises RequestException: if dest_mailbox does not exist
        :raises RequestException: if the copy failed
        :raises BugException: if manager not in a correct state (connected or authenticated)
        """
        self._uid_copy_or_move('COPY', mail_uid, dest_mailbox)

    @property
    def supports_move(self) -> bool:
        """True if the server advertises the MOVE extension (RFC 6851)."""
        return "MOVE" in self.capabilities

    def uid_move(self, mail_uid: str|list|Iterator, dest_mailbox: str) -> None:
        """
        Atomically move mails from the selected folder to another folder (UID MOVE, RFC 6851).

        The caller must check :attr:`supports_move` first.

        :param mail_uid: uid (or list of uids) of the mails
        :type mail_uid: int | str | list | Iterator
        :param dest_mailbox: folder where to move to
        :type dest_mailbox: str
        :raises RequestException: if dest_mailbox is not ascii
        :raises RequestException: if dest_mailbox does not exist
        :raises RequestException: if the move failed
        :raises BugException: if manager not in a correct state (connected or authenticated)
        """
        self._uid_copy_or_move('MOVE', mail_uid, dest_mailbox)

    def _uid_copy_or_move(self, command: str, mail_uid: str|list|Iterator, dest_mailbox: str) -> None:
        """Run UID COPY or UID MOVE from the selected folder to dest_mailbox.

        A missing special destination folder (Trash, Junk...) is created then the command retried.

        :param command: 'COPY' or 'MOVE'
        :type command: str
        """
        logger_imap.debug("UID %s '%s' to '%s'", command, mail_uid, dest_mailbox)
        if self.connection is not None and self.authenticated:
            if not dest_mailbox.isascii():
                raise RequestException(f"Mailbox name is not ascii: {dest_mailbox}", err.ERROR_IMAP_NOT_ASCII)
            if isinstance(mail_uid, (Iterator, list)):
                mail_uid = ','.join(mail_uid)
            dest_mailbox_quoted = quote(dest_mailbox)
            success, datas = self._exec_imap4_method(self.connection.uid, command, mail_uid, dest_mailbox_quoted)
            # Beware, if the uid does not exist, IMAP4 still return OK with data to None. Not a big problem, though.
            if not success and _is_mailbox_nonexistent_error(datas) and self._create_special_folder_if_missing(dest_mailbox_quoted):
                # Retry after folder creation
                success, datas = self._exec_imap4_method(self.connection.uid, command, mail_uid, dest_mailbox_quoted)
            if not success:
                if _is_mailbox_nonexistent_error(datas):
                    raise RequestException(f"Folder '{dest_mailbox}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                else:
                    logger_imap.error("UID %s failed for UID %s to %s", command, mail_uid, dest_mailbox)
                    raise RequestException(f"UID {command} failed for UID {mail_uid} to {dest_mailbox}", err.ERROR_IMAP_FAILED)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")


    def uid_store_flags(self, mail_uid: str|list|Iterator, flags: list[str], operation: str = '+FLAGS') -> int:
        """
        Do UID STORE (FLAGS) without selecting the mailbox (atomic).
        
        :param mail_uid: The UID of the mail to modify
        :type mail_uid: str|list|Iterator
        :param flags: list of flags to set/unset.
        :type flags: list[str]
        :param operation: The operation to perform ('+FLAGS', '-FLAGS', or 'FLAGS')., defaults to '+FLAGS'
        :type operation: str, optional
        :raises RequestException: If anything is wrong during the command
        :raises BugException: if manager not in a correct state (connected or authenticated)
        """
        logger_imap.debug("UID STORE %s '%s' flags %s", operation, mail_uid, flags)
        if self.connection is not None and self.authenticated:
            if isinstance(mail_uid, (Iterator, list)):
                mail_uid = ','.join(mail_uid)
            if not mail_uid:
                return 0
            flags_str = '(' + ' '.join(flags) + ')'
            success, datas = self._exec_imap4_method(self.connection.uid, 'STORE', mail_uid, operation, flags_str)
            if not success:
                raise RequestException(f"UID STORE failed for UID {mail_uid} with flags {flags}: {datas}", err.ERROR_IMAP_FAILED)
            #datas is a list of bytes like this [b'1 (UID 7 FLAGS (\\Seen))', b'2 (UID 9 FLAGS (\\Seen))', ...]
            #showing all mails that has been modified, so len(datas) is the number of mail affected.
            return len(datas)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")


    def _parse_mail_with_content_fetching(self, message_parts: tuple[bytes, bytes]) -> dict:
        """
        Parse the answer of a fetch command, only works if the fetch was requesting
        (BODY.PEEK[] FLAGS UID). The dict returned has thoses info:

        ```    
        {
            "uid": uid, str
            "mail": mail object, Message
            "flags": flags_dict, dict
            "size": size, int
        }
        ```

        :param message_parts: (b'enevellope', b'data')
        :type message_parts: tuple[bytes, bytes]
        :return: _description_
        :rtype: dict
        """
        meta_bytes, mail_bytes = message_parts
        meta = meta_bytes.decode()
        try:
            # Parse UID
            uid_match = re.search(r'UID (\d+)', meta)
            uid = int(uid_match.group(1)) if uid_match else ""

            # Parse FLAGS
            flags_match = re.search(r'FLAGS \((.*?)\)', meta)
            flags_list = flags_match.group(1).split() if flags_match else []

            # Parse size from BODY[] {size} format in meta
            size_match = re.search(r'BODY\[?\]?\s*\{(\d+)\}', meta)
            size = int(size_match.group(1)) if size_match else len(mail_bytes)
        except IndexError as e:
            logger_imap.error("Can't parse the meta from mail: %s", meta)
            raise BugException(f"Can't parse the meta from mail: {meta}") from e

        # Structure flags
        flags_dict = {
            'seen': '\\Seen' in flags_list,
            'flagged': '\\Flagged' in flags_list,
            'answered': '\\Answered' in flags_list,
            'forwarded': '$Forwarded' in flags_list or '\\Forwarded' in flags_list,
            "deleted": '\\Deleted' in flags_list,
            'all': flags_list
        }

        # INTERNALDATE: reception date set by the server (only if requested in the FETCH)
        internal_date: datetime | None = None
        if "INTERNALDATE" in meta:
            date_tuple = imaplib.Internaldate2tuple(meta_bytes)
            if date_tuple is not None:
                internal_date = datetime.fromtimestamp(time.mktime(date_tuple), timezone.utc)

        return {
            "uid": uid,
            "mail": message_from_bytes(mail_bytes, policy=policy.default), # type: ignore [arg-type]
            "flags": flags_dict,
            "size": size,
            "raw": mail_bytes,
            "internal_date": internal_date,
        }

    def _search_filtered_uids(self, folder_path: str, deleted: bool, search_params: dict | None = None,
                              sort_by: str | None = None, sort_order: str | None = None) -> list[str]:
        """Select ``folder_path`` and run an IMAP UID SEARCH (or UID SORT) filtering on the deleted
        flag and on ``search_params``.

        Filtering is done as an IMAP search criterion (not a post-fetch filter) so that
        pagination on the result is always accurate: slicing a fixed-size page out of this
        list can never yield fewer than the requested number of mails just because some
        in-range mails were filtered out.

        :param folder_path: IMAP folder path (already quoted as needed by the caller).
        :type folder_path: str
        :param deleted: If False, mails flagged \\Deleted are excluded. If True, they
            are included alongside non-deleted mails (no filtering on the deleted flag).
        :type deleted: bool
        :param search_params: Generic search parameters, turned into IMAP criteria by
            ``build_search_criteria`` (e.g. {"is_read": False, "has_attachment": True}).
        :type search_params: dict | None
        :param sort_by: One of the IMAP_SORT_KEYS keys. If None, unknown, or if the server
            lacks the SORT capability, mails are ordered by UID (most recent first).
        :type sort_by: str | None
        :param sort_order: "asc" or "desc" (default "desc"), only used with ``sort_by``.
        :type sort_order: str | None
        :raises RequestException: If selecting the folder or the SEARCH/SORT command fails.
        :return: Matching UIDs, sorted as requested, else most recent (highest UID) first.
        :rtype: list[str]
        """
        if self.connection is None or not self.authenticated:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")
        self.select_mailbox(folder_path)

        criteria = self.build_search_criteria(search_params or {}, deleted)

        sort_key = IMAP_SORT_KEYS.get(sort_by) if sort_by else None
        if sort_key is not None and "SORT" not in self.capabilities:
            logger_imap.warning("IMAP server has no SORT capability, ignoring sort_by=%s", sort_by)
            sort_key = None
        if sort_key is not None:
            sort_program = f"(REVERSE {sort_key})" if sort_order == "desc" else f"({sort_key})"
            success, datas = self._exec_imap4_method(self.connection.uid, 'SORT', sort_program, 'UTF-8', criteria)
            if not success:
                raise RequestException(
                    f"IMAP SORT failed in folder '{folder_path}' with program {sort_program} and criteria: {criteria}",
                    err.ERROR_MAIL_SEARCH_FAILED
                )
            return datas[0].decode().split() if datas and datas[0] else []

        success, datas = self._exec_imap4_method(self.connection.uid, 'SEARCH', criteria)
        if not success:
            raise RequestException(
                f"IMAP SEARCH failed in folder '{folder_path}' with criteria: {criteria}",
                err.ERROR_MAIL_SEARCH_FAILED
            )

        uid_list = datas[0].decode().split() if datas and datas[0] else []
        uid_list.reverse()  # Recent mails have the highest UID, so most recent first
        return uid_list

    def fetch_all_mails_with_content(self, folder_path: str, number_of_mails: int, offset: int, deleted: bool = False,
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
            deleted flag).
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
        logger_imap.debug("Fetching %d mails from '%s'", number_of_mails, folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)
            uid_list = self._search_filtered_uids(folder_path, deleted, search_params, sort_by, sort_order)

            #yield length
            yield {"nb_mails": len(uid_list)}
            if not uid_list:
                return

            start = max(0, offset - 1)
            page_uids = uid_list[start: start + number_of_mails]
            if not page_uids:
                return

            # Fetch full message, flags, and UID (size is included in BODY.PEEK[] response)
            success, datas = self._exec_imap4_method(self.connection.uid, 'FETCH', ",".join(page_uids), '(BODY.PEEK[] FLAGS UID)')

            if not success:
                raise RequestException(f"Fail to fetch mails: {datas}", err.ERROR_IMAP_FAILED)

            mails_by_uid: dict[str, dict] = {}
            for part in datas:
                if not isinstance(part, tuple):
                    continue
                mail_dict = self._parse_mail_with_content_fetching(part)
                mails_by_uid[str(mail_dict["uid"])] = mail_dict

            for uid in page_uids:
                mail_dict = mails_by_uid.get(uid)
                if mail_dict is not None:
                    yield mail_dict
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def _parse_body_structure_for_attachment(self, bodystructure: bytes) -> dict[str, bool]:
        """
        BODSYSTRUCTURE of an mail is a complex structure https://datatracker.ietf.org/doc/html/rfc9051#section-7.5.2-4.10.1
        But will only need to know if the mail has at least one attachment, if is signed, if has at least
        one vcard (contact) or one ics (event).

        For this, we'll look the first "attachment" (double-quote included).
        Could get false positive if a file would have been named exactly attachment without extension.
        But to properly parse a bodystructure would take way much time se we let
        this flaw.

        {
            "has_attachment": has_att,
            "is_signed": is_signed,
            "is_encrypted": is_encrypted,
            "has_event": has_event,
            "has_contact": has_contact
        }

        :param bodystructure: direct bytes result of the bodystrucure command
        :type bodystructure: bytes
        :return: 
        :rtype: dict
        """


        # Signatures and S/MIME encrypted parts are sent as attachments but are not files of the user
        has_att = (len(re.findall(rb'"attachment"', bodystructure, re.IGNORECASE))
                   > len(_CRYPTO_ATTACHMENT_PART.findall(bodystructure)))
        is_signed = bool(re.search(rb'\(.*?"application".*?"(pkcs7|x-pkcs7|pgp)-signature".*?\)', bodystructure, re.IGNORECASE))
        is_encrypted = bool(re.search(rb'"application"\s+"(x-)?pkcs7-mime"|"encrypted"\s+\(\s*"protocol"', bodystructure, re.IGNORECASE))
        has_event = bool(re.search(rb'\(.*?(?:"text".*?"calendar"|"application".*?"ics").*?\)', bodystructure, re.IGNORECASE))
        has_contact = bool(re.search(rb'\(.*?"(vcard|x-vcard)".*?\)', bodystructure, re.IGNORECASE))
        return {"has_attachment": has_att,
                "is_signed": is_signed,
                "is_encrypted": is_encrypted,
                "has_event": has_event,
                "has_contact": has_contact}


    def _parse_mail_without_content_fetching(self, message_parts: tuple[bytes, bytes], extra_info: dict|None = None) -> dict:
        """
        Parse the answer of a fetch command, only works if the fetch was requesting
        (BODY.PEEK[HEADER] BODYSTRUCTURE FLAGS UID RFC822.SIZE. The dict returned has thoses info:

        ```    
        {
            "uid": uid, str
            "mail": mail object, Message (will only be the headers here)
            "flags": flags_dict, dict
            "size": size, int
            "has_attachment": True, bool
        }
        ```

        :param message_parts: (b'enevellope', b'data')
        :type message_parts: tuple[bytes, bytes]
        :return: _description_
        :rtype: dict
        """
        meta_bytes, mail_bytes = message_parts
        meta = meta_bytes.decode()
        try:
            # Envellope parsing
            #'1 (FLAGS (\\Draft) UID 47 RFC822.SIZE 74732 BODY[HEADER] {1080}
            # Parse UID
            uid_match = re.search(r'UID (\d+)', meta)
            uid = int(uid_match.group(1)) if uid_match else ""

            # Parse FLAGS
            flags_match = re.search(r'FLAGS \((.*?)\)', meta)
            flags_list = flags_match.group(1).split() if flags_match else []

            # Parse size from BODY[] {size} format in meta
            size_match = re.search(r'RFC822.SIZE (\d+)', meta)
            size = int(size_match.group(1)) if size_match else len(mail_bytes)
        except IndexError as e:
            logger_imap.error("Can't parse the meta from mail: %s", meta)
            raise BugException(f"Can't parse the meta from mail: {meta}") from e

        # Structure flags
        flags_dict = {
            'seen': '\\Seen' in flags_list,
            'flagged': '\\Flagged' in flags_list,
            'answered': '\\Answered' in flags_list,
            'forwarded': '$Forwarded' in flags_list or '\\Forwarded' in flags_list,
            "deleted": '\\Deleted' in flags_list,
            'all': flags_list
        }

        ret = {
            "uid": uid,
            "mail": message_from_bytes(mail_bytes, policy=policy.default), # type: ignore [arg-type]
            "flags": flags_dict,
            "size": size
        }

        if extra_info:
            ret.update(extra_info)

        return ret

    def _group_fetch_response(self, datas: list) -> reversed[tuple[tuple[bytes, bytes], bytes]]:
        """
        Parse the response of a fetch that uses (BODY.PEEK[HEADER] BODYSTRUCTURE FLAGS UID RFC822.SIZE)

        The return is a iterator with most recent message first

        Return [((metadata_bytes, header_bytes), bodystructure_bytes)] per message:
        * metadata_bytes: b'236 (UID 236 FLAGS (\\Seen NonJunk) RFC822.SIZE 3158 BODY[HEADER] {764}'
        * header_bytes: b'Return-Path: <>\r\nDelivered-To: jnadal@alinto.eu\r\nReceived: from smt....'
        * bodystructure_bytes: b'BODYSTRUCTURE (("text" "plain" ("charset" "us-ascii") N....'
        """
        messages = []
        header = b""
        metadata = b""
        parts: list[bytes] = []
        started = False

        #Match the start of a response
        msg_start = re.compile(rb'^\d+ \(')
        #Match the start of the header tuple
        header_literal = re.compile(rb'BODY(?:\.PEEK)?\[HEADER[^\]]*\]\s*\{\d+\}$', re.IGNORECASE)

        def flush() -> None:
            """"""
            if started:
                raw = b"".join(parts)
                idx = raw.find(b"BODYSTRUCTURE")
                messages.append(((metadata, header), raw[idx:] if idx != -1 else b""))

        for item in datas:
            first = item[0] if isinstance(item, tuple) else item
            if not isinstance(first, bytes):
                continue
            if msg_start.match(first): # new message
                flush()
                metadata, header, parts, started = b"", b"", [], True
            if not started:
                continue
            if isinstance(item, tuple):
                if header_literal.search(first):
                    metadata = item[0] # the real headers
                    header = item[1]
                    parts.append(first)
                else: # literal inside another field
                    parts.append(first)
                    parts.append(b'"' + item[1].replace(b'"', b"'") + b'"')
            else:
                parts.append(first) # plain continuation / b')'
        flush()
        return reversed(messages)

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
            deleted flag).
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
        logger_imap.debug("Fetching %d mails from '%s'", number_of_mails, folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)
            uid_list = self._search_filtered_uids(folder_path, deleted, search_params, sort_by, sort_order)

            #yield length
            yield {"nb_mails": len(uid_list)}
            if not uid_list:
                return

            start = max(0, offset - 1)
            page_uids = uid_list[start: start + number_of_mails]
            if not page_uids:
                return

            # Fetch headers, bodystructure, flags, UID and size
            # If success, datas will be of length 2*len(page_uids). Each mail is
            # a tuple (b'metadata', b'body') and  a singular b'BODYSTRUCTURE'
            success, datas = self._exec_imap4_method(self.connection.uid, 'FETCH', ",".join(page_uids), '(BODY.PEEK[HEADER] BODYSTRUCTURE FLAGS UID RFC822.SIZE)')

            if not success:
                raise RequestException(f"Fail to fetch mails: {datas}", err.ERROR_IMAP_FAILED)

            mails_by_uid: dict[str, dict] = {}
            # Iterate from the end, two items at a time
            for message_parts, bodystruct in self._group_fetch_response(datas):
                has_attachment = self._parse_body_structure_for_attachment(bodystruct)
                #b'1 (FLAGS (\\Draft) UID 47 RFC822.SIZE 74732 BODY[HEADER] {1080}
                mail_dict = self._parse_mail_without_content_fetching(message_parts, has_attachment)
                mails_by_uid[str(mail_dict["uid"])] = mail_dict

            for uid in page_uids:
                mail_dict_tmp = mails_by_uid.get(uid)
                if mail_dict_tmp is not None:
                    yield mail_dict_tmp
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def fetch_mails_by_uids(self, mailbox: str, uid_list: list[str]) -> list[dict[str, Any]]:
        """Fetch mails for a list of UIDs (atomique: select + single FETCH for list).

        :param mailbox: The mailbox to fetch mails from.
        :type mailbox: str
        :param uid_list: list of mail UIDs to fetch.
        :type uid_list: list[str]
        :raises RequestException: If fetching mails fails
        :return: A list of mail dicts
        :rtype: list[dict[str, Any]]
        """
        logger_imap.debug("Fetching mails by UIDs %s from '%s'", uid_list, mailbox)
        if self.connection is not None and self.authenticated:
            if not mailbox.isascii():
                raise RequestException(f"Mailbox name is not ascii: {mailbox}", err.ERROR_IMAP_NOT_ASCII)
            mailbox = quote(mailbox)
            mailbox_len = self.select_mailbox(mailbox)
            if mailbox_len == 0:
                return []

            uid_set = ",".join(uid_list)
            # Use BODY.PEEK[] instead of RFC822 to avoid marking as read, and ensure UID is included
            success, datas = self._exec_imap4_method(self.connection.uid, 'FETCH', uid_set, '(BODY.PEEK[] FLAGS UID)')

            if not success:
                if datas[0].decode().startswith("Error in IMAP command FETCH: Invalid messageset"):
                    #Goes here means our range args is wrong, it should'nt happen
                    raise BugException("Try to fetch mail with an unvalid messageset")
                raise RequestException(f"Fail to fetch mails: {datas}", err.ERROR_IMAP_FAILED)

            len_mail_fetch = int(len(datas)/2)
            mail_list: list = [None] * len_mail_fetch
            for part in datas:
                if not isinstance(part, tuple):
                    continue
                mail_list.append(self._parse_mail_with_content_fetching(part))
            return mail_list
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")


    def get_mail_uids_before_date(self, folder_path: str, before_date: str | None = None, exclude_deleted: bool = True) -> Iterator[str]:
        """Get all mail UIDs from a folder, optionally filtered before a date.

        :param folder_path: The name of the folder to search.
        :type folder_path: str
        :param before_date: The cutoff date (YYYY-MM-DD). Only mails before this date are returned.
        :type before_date: str | None
        :param exclude_deleted: Whether to exclude deleted emails from the search.
        :type exclude_deleted: bool
        :return: A list of mail UIDs as integers.
        :rtype: list[int]
        :raises RequestException: If the search fails.
        """
        logger_imap.debug("Fetching mail UIDs from '%s' before '%s'", folder_path, before_date)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)
            self.select_mailbox(folder_path)

            #build search criteria (date parsing isolated)
            criteria_parts: list[str] = []
            if exclude_deleted:
                criteria_parts.append("NOT DELETED")

            if before_date:
                # data in format 7-Mar-2026
                # https://datatracker.ietf.org/doc/html/rfc9051#name-formal-syntax
                try:
                    dt = datetime.strptime(before_date, "%Y-%m-%d")
                    formatted_date = dt.strftime("%d-%b-%Y")
                    criteria_parts.append(f"BEFORE {formatted_date}")
                except ValueError as exc:
                    raise RequestException(f"Invalid date format: {before_date}. Expected YYYY-MM-DD.") from exc

            criteria = "(" + " ".join(criteria_parts) + ")" if criteria_parts else "ALL"

            #perform search
            success, datas = self._exec_imap4_method(self.connection.uid, 'SEARCH', criteria)

            if not success:
                raise RequestException(f"Failed to search mails in {folder_path} with criteria {criteria}.")

            if datas:
                yield from parse_uids_from_bytes(datas[0])
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")


    def fetch_mail_raw(self, folder_path: str, mail_uid: str) -> str:
        """Fetch a mail from a specific mailbox using UID.

        :param mailbox: The mailbox containing the mail
        :type mailbox: str
        :param mail_uid: The UID of the mail to fetch (int)
        :type mail_uid: int
        :raises RequestException: If the operation fails
        :return: The raw bytes of the fetched mail
        :rtype: bytes
        """
        logger_imap.debug("Fetching mail UID '%s' from '%s'", mail_uid, folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)
            self.select_mailbox(folder_path)

            success, datas = self._exec_imap4_method(self.connection.uid, 'FETCH', mail_uid, '(RFC822)')
            if not success:
                raise RequestException(f"Failed to expunge mailbox {folder_path}", err.ERROR_IMAP_FAILED)
            if not datas or not isinstance(datas[0], tuple):
                raise RequestException(f"Mail UID {mail_uid} not found in {folder_path}.", err.ERROR_MAIL_UID_NOT_FOUND)
            #datas = [(b'UID X RFC822 {3723}', b'full_eml')]
            full_eml: bytes = datas[0][1]
            return full_eml.decode()
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def fetch_mails_raw(self, folder_path: str, mail_uids: list[str]) -> dict[str, bytes]:
        """Fetch several raw mails (eml) from a specific mailbox in a single FETCH command.

        BODY.PEEK[] is used so the mails are not marked as seen.

        :param folder_path: The mailbox containing the mails
        :type folder_path: str
        :param mail_uids: The UIDs of the mails to fetch
        :type mail_uids: list[str]
        :raises RequestException: If the operation fails or one of the mails is not found
        :return: Mapping of mail UID -> raw bytes of the mail
        :rtype: dict[str, bytes]
        """
        logger_imap.debug("Fetching raw mails UIDs %s from '%s'", mail_uids, folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)
            self.select_mailbox(folder_path)

            success, datas = self._exec_imap4_method(self.connection.uid, 'FETCH', ",".join(mail_uids), '(UID BODY.PEEK[])')
            if not success:
                raise RequestException(f"Failed to fetch mails {mail_uids} from {folder_path}: {datas}", err.ERROR_IMAP_FAILED)

            #datas = [(b'1 (UID X BODY[] {3723}', b'full_eml'), b')', ...]
            raw_mails: dict[str, bytes] = {}
            for part in datas:
                if not isinstance(part, tuple):
                    continue
                uid_match = re.search(r'UID (\d+)', part[0].decode())
                if uid_match:
                    raw_mails[uid_match.group(1)] = part[1]

            missing_uids = [uid for uid in mail_uids if uid not in raw_mails]
            if missing_uids:
                raise RequestException(f"Mail UIDs {missing_uids} not found in {folder_path}.", err.ERROR_MAIL_UID_NOT_FOUND)
            return raw_mails
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def fetch_mail(self, folder_path: str, mail_uid: str) -> dict[str, Any]:
        """Fetch a mail with additional metadata (flags, size) from a specific mailbox using UID.

        ```    
        {
            "uid": uid, str
            "mail": mail object, Message
            "flags": flags_dict, dict
            "size": size, int
        }
        ```

        :param folder_path: The folder containing the mail
        :type folder_path: str
        :param mail_uid: The UID of the mail to fetch
        :type mail_uid: str
        :raises RequestException: If the operation fails
        :return: A dict containing raw_message (bytes), flags (dict), and size (int)
        :rtype: dict[str, Any]
        """
        logger_imap.debug("Fetching mail detail for UID '%s' from '%s'", mail_uid, folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)
            self.select_mailbox(folder_path)
            # Fetch full message and FLAGS (size is included in RFC822 response)
            success, datas = self._exec_imap4_method(self.connection.uid, 'FETCH', mail_uid, '(BODY.PEEK[] FLAGS UID INTERNALDATE)')
            if not success:
                raise RequestException(f"Failed to fetch mail {mail_uid} in folder {folder_path}", err.ERROR_IMAP_FAILED)
            if not datas or not isinstance(datas[0], tuple):
                raise RequestException(f"Mail UID {mail_uid} not found in {folder_path}.", err.ERROR_MAIL_UID_NOT_FOUND)

            return self._parse_mail_with_content_fetching(datas[0])
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def fetch_attachment(self, folder_path: str, mail_uid: str, filename: str) -> tuple[bytes, str]:
        """Fetch a specific attachment from a mail by filename.

        Fetches the full RFC 822 message, walks the MIME tree and returns the first
        part whose download name matches *filename*. Inline images are found by the
        name derived from their Content-ID (``cid:logo.png`` → ``logo.png``). The mail's
        first calendar part that is not a named attachment is matched on the name built by
        ``get_invitation_filename``, which is how it is listed in the mail's attachments.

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
        logger_imap.debug("Fetching attachment '%s' from mail UID '%s' in '%s'", filename, mail_uid, folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path_quoted = quote(folder_path)
            self.select_mailbox(folder_path_quoted)

            success, datas = self._exec_imap4_method(self.connection.uid, 'FETCH', mail_uid, '(RFC822)')
            if not success:
                raise RequestException(f"Failed to fetch mail {mail_uid} in folder {folder_path}", err.ERROR_IMAP_FAILED)
            if not datas or not isinstance(datas[0], tuple):
                raise RequestException(f"Mail UID {mail_uid} not found in {folder_path}.", err.ERROR_MAIL_UID_NOT_FOUND)

            mail_bytes: bytes = datas[0][1]
            message = message_from_bytes(mail_bytes, policy=policy.default) # type: ignore [arg-type]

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
            if part is None:
                raise RequestException(
                    f"Attachment '{filename}' not found in mail UID {mail_uid}.",
                    err.ERROR_MAIL_ATTACHMENT_NOT_FOUND,
                )
            payload = part.get_payload(decode=True)
            if payload is None:
                raise RequestException(
                    f"Attachment '{filename}' has no payload in mail UID {mail_uid}.",
                    err.ERROR_MAIL_ATTACHMENT_NOT_FOUND,
                )
            return payload, part.get_content_type()
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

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
        logger_imap.info("Copying mail UID '%s' from '%s' to '%s'", mail_uid, folder_path, dest_folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii() or not dest_folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path} and/or {dest_folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(self._fix_folder_path(folder_path))
            dest_folder_path = quote(dest_folder_path)
            if create_dest:
                self._imap_create_folder(folder_path=dest_folder_path, no_error_if_exist=True)
            self.select_mailbox(folder_path)
            self.uid_copy(mail_uid, dest_folder_path)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def move_mail_to_mailbox(self, folder_path: str, mail_uid: str|list[str], dest_folder_path: str, create_dest: bool = False) -> None:
        """Move a mail (or list of mails) from one mailbox to another using UID.

        Uses a single atomic UID MOVE when the server supports it (RFC 6851). Otherwise falls
        back to UID COPY + STORE \\Deleted + EXPUNGE of the source folder.

        The fallback is not atomic and, on servers storing a copied mail as one object shared by
        several mailboxes with a single set of flags (e.g. Stalwart), \\Deleted also lands on the
        copy: if another client expunges the destination before the source is expunged, the mail
        is lost from the destination and stays in the source.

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
        logger_imap.info("Moving mail UID '%s' from '%s' to '%s'", mail_uid, folder_path, dest_folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii() or not dest_folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path} and/or {dest_folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(self._fix_folder_path(folder_path))
            dest_folder_path = quote(dest_folder_path)
            if create_dest:
                self._imap_create_folder(folder_path=dest_folder_path, no_error_if_exist=True)
            self.select_mailbox(folder_path)
            self._uid_move_selected(folder_path, mail_uid, dest_folder_path)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def _uid_move_selected(self, folder_path: str, mail_uid: str|list|Iterator, dest_folder_path: str) -> None:
        """Move mails out of the already selected folder_path: UID MOVE if supported,
        UID COPY + STORE \\Deleted + EXPUNGE otherwise."""
        if self.supports_move:
            self.uid_move(mail_uid, dest_folder_path)
            return
        if isinstance(mail_uid, Iterator):
            # Consumed by both COPY and STORE
            mail_uid = list(mail_uid)
        self.uid_copy(mail_uid, dest_folder_path)
        self.uid_store_flags(mail_uid, ['\\Deleted'], operation='+FLAGS')
        self.expunge_folder(folder_path, do_children=False)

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
        logger_imap.debug("Adding flags %s to mail UID '%s' in '%s'", flags, mail_uid, folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(self._fix_folder_path(folder_path))
            self.select_mailbox(folder_path)
            self.uid_store_flags(mail_uid, flags, operation='+FLAGS')
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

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
        logger_imap.debug("Adding flags %s to mail UID '%s' in '%s'", flags, mail_uid, folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(self._fix_folder_path(folder_path))
            self.select_mailbox(folder_path)
            self.uid_store_flags(mail_uid, flags, operation='-FLAGS')
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def get_folder_uid_range(self, folder_path: str) -> str | None:
        """Return a UID set covering every mail currently in a folder, without listing the UIDs.

        Uses ``STATUS (MESSAGES UIDNEXT)``: every UID of the folder is below UIDNEXT, so
        ``1:<UIDNEXT-1>`` targets all of them. Unlike ``1:*``, the upper bound is frozen: a mail
        arriving (or copied into the same folder) between two commands of a multi-command action
        (e.g. COPY then STORE \\Deleted then EXPUNGE for a move) is not caught by the later commands.

        :param folder_path: The folder path.
        :type folder_path: str
        :return: The UID set (e.g. ``"1:4391"``), or None if the folder is empty.
        :rtype: str | None
        :raises RequestException: If the folder does not exist or the operation fails.
        """
        logger_imap.debug("Getting UID range of folder '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(self._fix_folder_path(folder_path))

            success, datas = self._exec_imap4_method(self.connection.status, folder_path, '(MESSAGES UIDNEXT)')
            if not success:
                if datas[0].decode().startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to get status for {folder_path}", err.ERROR_IMAP_FAILED)

            # Parse STATUS response: e.g., b'INBOX (MESSAGES 42 UIDNEXT 4392)'
            status = datas[0].decode() if datas and datas[0] else ""
            messages_match = re.search(r"MESSAGES\s+(\d+)", status)
            uidnext_match = re.search(r"UIDNEXT\s+(\d+)", status)
            if messages_match is None or uidnext_match is None:
                raise RequestException(f"Unexpected STATUS response for {folder_path}: {datas}", err.ERROR_IMAP_FAILED)

            if int(messages_match.group(1)) == 0:
                return None
            return f"1:{int(uidnext_match.group(1)) - 1}"
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def delete_mails_by_uid(self, folder_path: str, mail_uid: str|list[str], move_to_trash: bool = True, permanently: bool = True) -> None:
        """Delete a specific mail by UID according to the requested behaviour.

        * ``move_to_trash=True,  permanently=True``  – move to Trash (default): a single atomic
          UID MOVE if the server supports it, otherwise copy to Trash, flag Deleted, expunge.
        * ``move_to_trash=False, permanently=False`` – flag Deleted only.
        * ``move_to_trash=False, permanently=True``  – flag Deleted then expunge, no Trash copy.
        * ``move_to_trash=True,  permanently=False`` – copy to Trash and flag Deleted, no expunge
          (the source mail is kept, flagged Deleted, on purpose: no MOVE here).

        When the folder is the Trash folder itself, ``move_to_trash`` is ignored: the mail is
        not copied/moved onto itself.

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
        logger_imap.debug(
            "Deleting mail UID '%s' from mailbox '%s' (move_to_trash=%s, permanently=%s)",
            mail_uid, folder_path, move_to_trash, permanently
        )
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(self._fix_folder_path(folder_path))
            if move_to_trash and self._get_special_folder_type(folder_path) == cs.MAIL_FOLDER_TRASH:
                move_to_trash = False
            self.select_mailbox(folder_path)
            trash_folder_path = self.folders_map_type_to_name[cs.MAIL_FOLDER_TRASH]
            if move_to_trash and permanently:
                self._uid_move_selected(folder_path, mail_uid, trash_folder_path)
                return
            if isinstance(mail_uid, Iterator):
                mail_uid = list(mail_uid)
            # Optionally copy to Trash before flagging
            if move_to_trash:
                self.uid_copy(mail_uid, trash_folder_path)
            # Flag mail as deleted
            self.uid_store_flags(mail_uid, ['\\Deleted'], operation='+FLAGS')
            # Optionally expunge immediately
            if permanently:
                self.expunge_folder(folder_path, do_children=False)
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def _get_folder_message_counts(self, folder_path: str) -> tuple[int, int]:
        """Get the total message count and unseen message count for a folder.

        :param folder_path: The name of the folder.
        :type folder_path: str
        :return: tuple of (message_count, unseen_count).
        :rtype: tuple[int, int]
        """
        if self.connection is not None and self.authenticated:
            if not folder_path.isascii():
                raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)
            folder_path = quote(folder_path)

            # Use STATUS command to get counts without selecting the mailbox
            # This is more efficient than SELECT for just getting counts
            success, datas = self._exec_imap4_method(self.connection.status, folder_path, '(MESSAGES UNSEEN)')

            if not success:
                if datas[0].decode().startswith("Mailbox doesn't exist"):
                    raise RequestException(f"Folder '{folder_path}' does not exist", err.ERROR_FOLDER_NAME_NOT_FOUND)
                raise RequestException(f"Failed to get status for  {folder_path}", err.ERROR_IMAP_FAILED)

            # Parse STATUS response: e.g., b'INBOX (MESSAGES 42 UNSEEN 5)'
            message_count = 0
            unseen_count = 0
            if datas:
                match = re.search(r"MESSAGES\s+(\d+).*?UNSEEN\s+(\d+)", datas[0].decode())
                if match:
                    message_count = int(match.group(1))
                    unseen_count = int(match.group(2))
            return message_count, unseen_count
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

    def get_quota(self) -> dict[str, Any] | None:
        """Get quota information for the mailbox using GETQUOTAROOT.

        Returns None if the server does not support the QUOTA extension or if
        the command is not available for this configuration (non-blocking).

        The inbox folder name is retrieved from the folders map to ensure the
        correct folder name is used regardless of server configuration.

        :return: Dictionary containing quota info, or None if unavailable:
            {
                "storage_used": int,   # storage used in KB
                "storage_limit": int,  # storage limit in KB (0 if unlimited)
            }
        :rtype: dict[str, Any] | None
        :raises BugException: If not authenticated.
        """
        folder_path = self.folders_map_type_to_name[cs.MAIL_FOLDER_INBOX]
        logger_imap.debug("Getting quota for folder '%s'", folder_path)
        if self.connection is None or not self.authenticated:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

        if "QUOTA" not in self.capabilities:
            logger_imap.info("QUOTA extension not supported by this IMAP server, skipping quota retrieval")
            return None

        folder_path = self._fix_folder_path(folder_path)
        success, datas = self._exec_imap4_method(self.connection.getquotaroot, folder_path)
        if not success:
            logger_imap.info("GETQUOTAROOT command failed for '%s', quota not available with this server configuration", folder_path)
            return None

        # imaplib.getquotaroot returns [quotaroot_responses, quota_responses]
        # where each element is itself a list of bytes items.
        # We flatten all items and search for the STORAGE entry.
        storage_used = 0
        storage_limit = 0
        for item in datas:
            if not item:
                continue
            # Each item may be a list of bytes (QUOTAROOT or QUOTA responses)
            sub_items = item if isinstance(item, list) else [item]
            for sub in sub_items:
                if not sub:
                    continue
                line = sub.decode() if isinstance(sub, bytes) else str(sub)
                match = re.search(r'STORAGE\s+(\d+)\s+(\d+)', line, re.IGNORECASE)
                if match:
                    storage_used = int(match.group(1))
                    storage_limit = int(match.group(2))
                    break
            if storage_limit or storage_used:
                break

        logger_imap.info("Quota for '%s': used=%d KB, limit=%d KB", folder_path, storage_used, storage_limit)
        return {
            "storage_used": storage_used,
            "storage_limit": storage_limit,
        }

    def save_draft(self, message: EmailMessage, uid: str | None = None) -> dict[str, Any]:
        """
        The method appends the draft email to the Drafts folder with the Draft flag, then tries to determine the new UID of the saved draft.
        If a UID was provided for overwrite, it first attempts to delete the existing draft with that UID before saving the new one.
        """
        raw_bytes = message.as_bytes()
        folder_path = self.folders_map_type_to_name[cs.MAIL_FOLDER_DRAFT]
        logger_imap.debug("Saving draft in '%s' (overwrite uid=%s)", folder_path, uid)
        if self.connection is None or not self.authenticated:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

        if not folder_path.isascii():
            raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)

        fixed_folder = self._fix_folder_path(folder_path)
        quoted_folder = quote(fixed_folder)

        # Delete the existing draft if uid is provided
        if uid is not None:
            try:
                self.delete_mails_by_uid(folder_path, uid, move_to_trash=False, permanently=True)
            except RequestException:
                # If the uid no longer exists, simply create a new draft
                logger_imap.info("Draft UID '%s' not found for overwrite, creating new draft", uid)

        # APPEND the raw bytes with \Draft flag
        self.select_mailbox(quoted_folder, create_if_special=True)
        success, datas = self._exec_imap4_method(
            self.connection.append,  # type: ignore[arg-type]
            quoted_folder,
            r'(\Draft)',
            None,  # type: ignore[arg-type]
            raw_bytes,
        )
        if not success:
            raise RequestException(
                f"Failed to append draft to folder '{folder_path}': {datas}",
                err.ERROR_MAIL_SAVE_DRAFT_FAILED,
            )

        # Try to extract the new UID from APPENDUID (RFC 4315) response
        # Response looks like: [APPENDUID <uidvalidity> <uid>]
        new_uid: str | None = None
        for item in datas:
            line = item.decode() if isinstance(item, bytes) else str(item)
            m = re.search(r'\[APPENDUID\s+\d+\s+(\d+)\]', line, re.IGNORECASE)
            if m:
                new_uid = m.group(1)
                break

        # TODO: fallback just in case but no sure if necessary, so commented to see if we fall in this case
        # if new_uid is None:
        #     # Fallback: search for the last message with \Draft flag in the folder
        #     self.select_mailbox(quoted_folder)
        #     success_search, search_datas = self._exec_imap4_method(
        #         self.connection.uid, 'SEARCH', 'UTF-8', 'DRAFT'  # type: ignore[arg-type]
        #     )
        #     if success_search and search_datas and search_datas[0]:
        #         uid_list = search_datas[0].split()
        #         if uid_list:
        #             new_uid = uid_list[-1].decode() if isinstance(uid_list[-1], bytes) else str(uid_list[-1])

        if new_uid is None:
            raise RequestException(
                "Draft was appended but its UID could not be determined",
                err.ERROR_MAIL_SAVE_DRAFT_FAILED,
            )

        logger_imap.info("Draft saved in '%s' with new UID '%s'", folder_path, new_uid)
        return self.fetch_mail(folder_path, new_uid)


    def save_mail_to_folder(self, message: EmailMessage, folder_type: str, flags: str = r'(\Seen)') -> None:
        """Append an email message to a folder identified by its type (e.g. MAIL_FOLDER_SENT).

        :param message: The email message to append.
        :type message: EmailMessage
        :param folder_type: The folder type constant (e.g. cs.MAIL_FOLDER_SENT).
        :type folder_type: str
        :param flags: IMAP flags to set on the appended message, defaults to r'(\\Seen)'.
        :type flags: str
        :raises RequestException: If the APPEND command fails.
        """
        if self.connection is None or not self.authenticated:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

        folder_path = self.folders_map_type_to_name[folder_type]

        if not folder_path.isascii():
            raise RequestException(f"Mailbox name is not ascii: {folder_path}", err.ERROR_IMAP_NOT_ASCII)

        fixed_folder = self._fix_folder_path(folder_path)
        quoted_folder = quote(fixed_folder)
        raw_bytes = message.as_bytes()

        success, datas = self._exec_imap4_method(
            self.connection.append,  # type: ignore[arg-type]
            quoted_folder,
            flags,
            None,  # type: ignore[arg-type]
            raw_bytes,
        )
        if not success and _is_mailbox_nonexistent_error(datas) and self._create_special_folder_if_missing(quoted_folder):
            # Retry the append after folder creation
            success, datas = self._exec_imap4_method(
                self.connection.append,  # type: ignore[arg-type]
                quoted_folder,
                flags,
                None,  # type: ignore[arg-type]
                raw_bytes,
            )
        if not success:
            raise RequestException(
                f"Failed to append mail to folder '{folder_path}': {datas}",
                err.ERROR_MAIL_SAVE_SENT_FAILED,
            )
        logger_imap.info("Mail saved in folder '%s'", folder_path)

    def delete_mail_permanently_from_folder_type(self, folder_type: str, mail_uid: str) -> None:
        """Permanently delete a mail (without moving to Trash) from a folder identified by its type.

        :param folder_type: The folder type constant (e.g. cs.MAIL_FOLDER_DRAFT).
        :type folder_type: str
        :param mail_uid: The UID of the mail to delete.
        :type mail_uid: str
        :raises RequestException: If the operation fails.
        """
        folder_path = self.folders_map_type_to_name[folder_type]
        self.delete_mails_by_uid(folder_path, mail_uid, move_to_trash=False, permanently=True)

    def build_search_criteria(self, search_params: dict, deleted: bool) -> str:
        """Build an IMAP SEARCH criteria string from the generic search_params dict.

        Each populated field produces one independent search-key "group". Groups are
        then combined using ``search_params["operator"]``:

        ``from``, ``to`` and ``bcc`` each accept a list of addresses: a mail matches
        the field if it matches *any* of the given addresses (OR-ed across the list),
        regardless of the top-level ``operator``. ``to`` additionally matches a mail
        whose ``To`` *or* ``Cc`` header contains the address (OR-ed across the two
        headers). ``bcc`` only matches against the ``Bcc`` header.

        ``labels`` combine with each other by ``labels_operator``, or by the top-level
        ``operator`` when it is absent: with "AND" a mail must carry *every* given
        label, with "OR" carrying *any* of them is enough. The labels then form one
        group, combined with the other groups by ``operator`` (so "any of these labels,
        and unread" is ``labels_operator="OR"`` with the default "AND" operator). Each
        label is encoded with ``encode_imap_tag`` so it matches the keyword stored on
        the mail.

        * "AND" (default): groups are simply space-joined (IMAP's implicit AND).
        * "OR": groups are combined with a right-nested IMAP ``OR`` operator, so that
          a mail matches if it satisfies *any* of the provided criteria.

        When ``deleted`` is False, ``NOT DELETED`` is a system-level filter (not a
        user search criterion) and is therefore always AND-ed in regardless of the
        operator. When ``deleted`` is True, no filter on the deleted flag is applied
        at all, so mails are matched whether or not they are flagged \\Deleted.

        ``size`` filters by mail size using the native IMAP ``LARGER``/``SMALLER`` search
        keys: operator ">" maps to ``LARGER`` and "<" maps to ``SMALLER``. ``value`` is
        converted to bytes according to ``unit`` (kb/mb/gb, binary multiples of 1024).

        ``date_range.start``/``date_range.end`` accept either a full ISO 8601 timestamp
        or a bare date (``YYYY-MM-DD``). IMAP's ``SINCE``/``BEFORE`` only compare dates
        (time is ignored), so a bare ``start`` date is already inclusive of that whole
        day. A bare ``end`` date is made inclusive of that whole day by searching
        ``BEFORE`` the following day.

        :param search_params: Validated search parameters (from MailboxSearchSchema).
        :type search_params: dict
        :param deleted: If False, mails flagged \\Deleted are excluded from the
            results. If True, they are included alongside non-deleted mails (no
            filtering on the deleted flag).
        :type deleted: bool
        :raises RequestException: If a date value cannot be parsed.
        :return: IMAP SEARCH criteria string (e.g. "(NOT DELETED SUBJECT \"foo\")" or "ALL").
        :rtype: str
        """
        operator = search_params.get("operator") or "AND"
        field_groups: list[str] = []

        if search_params.get("text"):
            field_groups.append(f'TEXT "{search_params["text"]}"')

        if search_params.get("from_"):
            from_parts = [f'FROM "{escape_imap_string(addr)}"' for addr in search_params["from_"]]
            field_groups.append(_group_imap_search_parts_or(from_parts))

        if search_params.get("to"):
            to_parts = [
                f'(OR TO "{escape_imap_string(addr)}" CC "{escape_imap_string(addr)}")'
                for addr in search_params["to"]
            ]
            field_groups.append(_group_imap_search_parts_or(to_parts))

        if search_params.get("bcc"):
            bcc_parts = [f'BCC "{escape_imap_string(addr)}"' for addr in search_params["bcc"]]
            field_groups.append(_group_imap_search_parts_or(bcc_parts))

        if search_params.get("subject"):
            field_groups.append(f'SUBJECT "{search_params["subject"]}"')

        if search_params.get("is_read") is True:
            field_groups.append("SEEN")
        elif search_params.get("is_read") is False:
            field_groups.append("UNSEEN")

        if search_params.get("is_flagged") is True:
            field_groups.append("FLAGGED")
        elif search_params.get("is_flagged") is False:
            field_groups.append("UNFLAGGED")

        if search_params.get("has_attachment") is True:
            # IMAP can only search the top-level Content-Type: a calendar part nested in a
            # multipart/alternative can't be matched here.
            field_groups.append(_group_imap_search_parts_or(
                [f'HEADER Content-Type "{content_type}"' for content_type in ("multipart/mixed", *cs.MAIL_ICS_CONTENT_TYPES)]
            ))

        if search_params.get("labels"):
            label_parts = [
                f'KEYWORD "{escape_imap_string(encode_imap_tag(label))}"'
                for label in search_params["labels"]
            ]
            labels_operator = search_params.get("labels_operator") or operator
            group_labels = _group_imap_search_parts_or if labels_operator == "OR" else _group_imap_search_parts
            field_groups.append(group_labels(label_parts))

        if search_params.get("size"):
            size = search_params["size"]
            unit_multiplier = {"kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3}[size.get("unit") or "kb"]
            size_in_bytes = size["value"] * unit_multiplier
            size_keyword = "LARGER" if size["operator"] == ">" else "SMALLER"
            field_groups.append(f"{size_keyword} {size_in_bytes}")

        if search_params.get("date_range"):
            date_range = search_params["date_range"]
            date_parts: list[str] = []
            if date_range.get("start"):
                try:
                    dt = datetime.fromisoformat(date_range["start"].replace("Z", "+00:00"))
                    date_parts.append(f'SINCE {dt.strftime("%d-%b-%Y")}')
                except (ValueError, AttributeError) as exc:
                    raise RequestException(
                        f"Invalid start date: {date_range['start']}",
                        err.ERROR_MAIL_SEARCH_INVALID_DATE
                    ) from exc
            if date_range.get("end"):
                end_str = date_range["end"]
                try:
                    dt = datetime.fromisoformat(end_str.replace("Z", "+00:00"))
                except (ValueError, AttributeError) as exc:
                    raise RequestException(
                        f"Invalid end date: {end_str}",
                        err.ERROR_MAIL_SEARCH_INVALID_DATE
                    ) from exc
                if "T" not in end_str:
                    # Date-only end (no time given): IMAP BEFORE excludes the given day,
                    # so push to the next day to make the end date itself inclusive.
                    dt = dt + timedelta(days=1)
                date_parts.append(f'BEFORE {dt.strftime("%d-%b-%Y")}')
            if date_parts:
                field_groups.append(_group_imap_search_parts(date_parts))

        combined = _combine_imap_search_or(field_groups) if operator == "OR" else " ".join(field_groups)

        criteria_parts: list[str] = [] if deleted else ["NOT DELETED"]
        if combined:
            criteria_parts.append(combined)

        return "(" + " ".join(criteria_parts) + ")" if criteria_parts else "ALL"

    def _search_uids_in_folder(self, folder_path: str, criteria: str) -> str | None:
        """Execute an IMAP SEARCH in a single folder and return the UID set string, or None if no results.

        :param folder_path: IMAP folder path to search in.
        :type folder_path: str
        :param criteria: IMAP SEARCH criteria string.
        :type criteria: str
        :raises RequestException: If the SEARCH command fails.
        :raises BugException: If not authenticated.
        :return: Space-separated UID string, or None if no matches.
        :rtype: str | None
        """
        if self.connection is None or not self.authenticated:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

        folder_path = self._fix_folder_path(folder_path)
        try:
            self.select_mailbox(folder_path, readonly=True)
        except RequestException:
            logger_imap.warning("Folder '%s' not found or not selectable, skipping", folder_path)
            return None

        success, datas = self._exec_imap4_method(self.connection.uid, 'SEARCH', "CHARSET", "UTF-8", criteria.encode()) # type: ignore [arg-type]
        if not success:
            raise RequestException(
                f"IMAP SEARCH failed in folder '{folder_path}' with criteria: {criteria}",
                err.ERROR_MAIL_SEARCH_FAILED
            )

        if not datas or not datas[0]:
            return None

        uid_set = datas[0].decode().strip()
        return uid_set if uid_set else None

    def search_mails_without_content(self, folders: list[str], criteria: str) -> Iterator[tuple[str, dict]]:
        """Execute an IMAP SEARCH with the given criteria string on each folder and
        fetch the matching mails (headers only, no body content).

        Yields tuples of (folder_path, mail_dict) for every matching mail across
        all requested folders.  ``mail_dict`` has the same shape as
        ``_parse_mail_without_content_fetching`` output, enriched with
        ``"folder"`` (the IMAP folder path).

        :param folders: List of IMAP folder paths to search in.
        :type folders: list[str]
        :param criteria: IMAP SEARCH criteria string
        :type criteria: str
        :raises RequestException: If a SEARCH or FETCH command fails.
        :raises BugException: If not authenticated.
        :return: Yields (folder_path, mail_dict) tuples.
        :rtype: Iterator[tuple[str, dict]]
        """
        logger_imap.debug("Searching mails (without content) in folders %s with criteria: %s", folders, criteria)
        if self.connection is None or not self.authenticated:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

        for folder_path in folders:
            uid_set = self._search_uids_in_folder(folder_path, criteria)
            if uid_set is None:
                continue

            # Fetch headers + bodystructure for all matching UIDs in one round-trip
            success, fetch_datas = self._exec_imap4_method(
                self.connection.uid, 'FETCH', uid_set.replace(' ', ','),
                '(BODY.PEEK[HEADER] BODYSTRUCTURE FLAGS UID RFC822.SIZE)'
            )
            if not success:
                raise RequestException(
                    f"IMAP FETCH failed in folder '{folder_path}' for UIDs {uid_set}",
                    err.ERROR_MAIL_SEARCH_FAILED
                )

            for message_parts, bodystruct in self._group_fetch_response(fetch_datas):
                has_attachment = self._parse_body_structure_for_attachment(bodystruct)
                mail_dict = self._parse_mail_without_content_fetching(message_parts, has_attachment)
                mail_dict["folder"] = folder_path
                yield folder_path, mail_dict

    def search_mails_with_content(self, folders: list[str], criteria: str) -> Iterator[tuple[str, dict]]:
        """Execute an IMAP SEARCH with the given criteria string on each folder and
        fetch the matching mails with full body content.

        Yields tuples of (folder_path, mail_dict) for every matching mail across
        all requested folders.  ``mail_dict`` has the same shape as
        ``_parse_mail_with_content_fetching`` output, enriched with
        ``"folder"`` (the IMAP folder path).

        :param folders: List of IMAP folder paths to search in.
        :type folders: list[str]
        :param criteria: IMAP SEARCH criteria string
        :type criteria: str
        :raises RequestException: If a SEARCH or FETCH command fails.
        :raises BugException: If not authenticated.
        :return: Yields (folder_path, mail_dict) tuples.
        :rtype: Iterator[tuple[str, dict]]
        """
        logger_imap.debug("Searching mails (with content) in folders %s with criteria: %s", folders, criteria)
        if self.connection is None or not self.authenticated:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

        for folder_path in folders:
            uid_set = self._search_uids_in_folder(folder_path, criteria)
            if uid_set is None:
                continue

            # Fetch full body for all matching UIDs in one round-trip
            success, fetch_datas = self._exec_imap4_method(
                self.connection.uid, 'FETCH', uid_set.replace(' ', ','),
                '(BODY.PEEK[] FLAGS UID)'
            )
            if not success:
                raise RequestException(
                    f"IMAP FETCH failed in folder '{folder_path}' for UIDs {uid_set}",
                    err.ERROR_MAIL_SEARCH_FAILED
                )

            for part in fetch_datas:
                if not isinstance(part, tuple):
                    continue
                mail_dict = self._parse_mail_with_content_fetching(part)
                mail_dict["folder"] = folder_path
                yield folder_path, mail_dict

    def logout(self) -> None:
        """
        Log out from the IMAP server.

        Beware that after this state you will have to reinstantiate a connector

        :raises RequestException: If the operation fails.
        """
        logger_imap.info("Logging out from IMAP server")
        if self.connection is not None and not self.broken:
            self._exec_imap4_method(self.connection.logout)
            self.authenticated = False
            self.connected = False


    def empty_folder(self, folder_path: str) -> int:
        """Completely empty a folder by deleting all mails permanently.

        Performs the following IMAP operations in sequence:
        1. UID STORE 1:* +FLAGS.SILENT (\\Deleted) - Mark all as deleted
        2. EXPUNGE - Permanently remove deleted mails
        3. DELETE ALL SUBFOLDERS - Remove all subfolders of the specified folder

        :param folder_path: The name of the folder to empty.
        :type folder_path: str
        :return: The number of messages that were permanently deleted.
        :rtype: int
        :raises RequestException: If not connected to the server or if the operation fails.
        """
        logger_imap.debug("Emptying mailbox '%s'", folder_path)
        if self.connection is not None and self.authenticated:
            # select_mailbox will handle _fix_folder_path and quote
            nb_mails = self.select_mailbox(folder_path)

            expunged_count = 0

            # If folder is not empty, mark and expunge all mails
            if nb_mails > 0:
                # Step 1: UID STORE 1:* +FLAGS.SILENT (\Deleted) - Mark all as deleted
                success, datas = self._exec_imap4_method(self.connection.uid, 'STORE', '1:*', '+FLAGS.SILENT', '(\\Deleted)')
                if not success:
                    raise RequestException(f"Failed to mark mails as deleted in {folder_path}", err.ERROR_IMAP_FAILED)

                logger_imap.debug("Marked mails as deleted in mailbox '%s': %s", folder_path, datas)

                # Step 2: EXPUNGE - Permanently remove deleted mails
                success, datas = self._exec_imap4_method(self.connection.expunge)
                if not success:
                    raise RequestException(f"Failed to expunge mailbox {folder_path}", err.ERROR_IMAP_FAILED)

                # Count only valid EXPUNGE responses (which contain message IDs)
                # Filter out empty or non-tuple responses
                if datas:
                    expunged_count = len([d for d in datas if d])

                logger_imap.debug("EXPUNGE response for '%s': %s (expunged_count=%d)", folder_path, datas, expunged_count)
            else:
                logger_imap.info("Mailbox '%s' is already empty", folder_path)

            # Step 3: DELETE ALL SUBFOLDERS (always execute this, even if folder is empty)
            delimiter = self._get_delimiter_for(folder_path)
            pattern_folder_path = quote(f"{folder_path}{delimiter}*")
            try:
                for folder in self._imap_list_folders(pattern_folder_path):
                    logger_imap.debug("Deleting subfolder '%s' of '%s'", folder.path, folder_path)
                    success, _ = self._exec_imap4_method(self.connection.delete, folder.path)
                    if not success:
                        logger_imap.warning("Failed to delete subfolder '%s', continuing anyway", folder.path)
            except RequestException as e:
                logger_imap.warning("Error while listing subfolders of '%s': %s, continuing anyway", folder_path, e)

            logger_imap.info("Emptied mailbox '%s', permanently deleted %d message(s)", folder_path, expunged_count)
            return expunged_count
        else:
            raise BugException("Not authenticated meaning self.connect() and self.login() was not called beforehands")

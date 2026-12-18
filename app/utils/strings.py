import base64
import functools
import re
import unicodedata

from yarl import URL
from . import constants as cs

# Unicode names of atomic latin letters carry their ASCII base: "LATIN SMALL LETTER O WITH
# STROKE" -> "o", "LATIN SMALL LIGATURE OE" -> "oe". Bases longer than 2 letters (THORN, ETH)
# have no ASCII equivalent and are kept as-is.
_REX_LATIN_BASE = re.compile(r"^LATIN (?:SMALL|CAPITAL) (?:LETTER|LIGATURE) ([A-Z]{1,2})(?: WITH [A-Z ]+)?$")


def _fold_latin_letter(char: str) -> str:
    """Reduce an atomic latin letter to its ASCII base; other characters are returned unchanged."""
    matched = _REX_LATIN_BASE.match(unicodedata.name(char, ""))
    if not matched:
        return char
    base: str = matched.group(1)
    return base if " CAPITAL " in unicodedata.name(char) else base.lower()


def strip_accents(text: str) -> str:
    """Lowercase and remove accents so two spellings of the same word compare equal.

    Strips combining diacritics (NFKD), casefolds (also turns eszett into "ss"), then folds the
    remaining atomic latin letters (o-stroke, l-stroke, ae/oe ligatures...) to their ASCII base
    through their Unicode name. Non-latin scripts (cyrillic, greek, CJK...) are left untouched.
    """
    decomposed: str = unicodedata.normalize("NFKD", text)
    no_accents: str = "".join(c for c in decomposed if not unicodedata.combining(c))
    folded: str = no_accents.casefold()
    return "".join(_fold_latin_letter(c) if ord(c) > 127 else c for c in folded)

class SecretString(str):
    """
    A class that override the __repr__ to censor secrets/passwords
    """

    def set_censored(self, censored_value:str="SecretString('***')") -> None:
        """
        :param censored_value: Value to show in the log instead of the true value
        :type censored_value: str
        """
        self._censored = censored_value # pylint: disable=attribute-defined-outside-init

    def __repr__(self) -> str:
        if hasattr(self, "_censored"):
            return self._censored
        return "SecretString('***')"

@functools.lru_cache(maxsize=256)
def _compile_like_pattern(pattern: str) -> re.Pattern[str]:
    """Regex of a LIKE pattern: ``*`` any characters, ``?`` one character, the rest literal, case ignored."""
    regex = "".join(".*" if char == "*" else "." if char == "?" else re.escape(char) for char in pattern)
    return re.compile(regex, re.IGNORECASE | re.DOTALL)


def like_match(value: str, pattern: str) -> bool:
    """
    Case insensitive LIKE match of the whole value: ``*`` matches any characters, ``?`` one character
    (SOGo 5 ``caseInsensitiveMatches``, used by US_MODULE_ACCESS).

    :param value: The value to check
    :type value: str
    :param pattern: The pattern, e.g. ``employees`` or ``*@sales.acme.org``
    :type pattern: str
    :return: True if the whole value matches the pattern
    :rtype: bool
    """
    return _compile_like_pattern(pattern).fullmatch(value) is not None


def get_domain_from_mail(string_input: str) -> str|None:
    """
    Get a mail string and return the domain if there is one.
    Domain in mail pov so domain for user@domain
    """
    if '@' in string_input:
        tmp : list[str] = string_input.split('@')
        if len(tmp) == 2:
            return tmp[1]
    return None

# Code of each special character of a value in the name SOGo 5 gives a subscribed folder (asCSSIdentifier,
# SoObjects/SOGo/NSString+Utilities.m): "bob@example.org" is written "bob_A_example_D_org"
_SOGO5_IDENTIFIER_ESCAPES: dict[str, str] = {
    "_": "_U_",
    ".": "_D_",
    "#": "_H_",
    "@": "_A_",
    "*": "_S_",
    ":": "_C_",
    ";": "_SC_",
    ",": "_CO_",
    " ": "_SP_",
    "'": "_SQ_",
    '"': "_DQ_",
    "(": "_LP_",
    ")": "_RP_",
    "[": "_LS_",
    "]": "_RS_",
    "{": "_LC_",
    "}": "_RC_",
    "&": "_AM_",
    "+": "_P_",
    "$": "_DS_",
}


def sogo5_identifier(value: str) -> str:
    """Write a value as SOGo 5 does in the name of a subscribed folder (asCSSIdentifier): each special character is
    replaced by its code, and a value starting with a digit is prefixed with "_"."""
    escaped: str = "".join(_SOGO5_IDENTIFIER_ESCAPES.get(char, char) for char in value)
    return "_" + escaped if value[:1].isdecimal() else escaped


def lower_login_domain(login: str) -> str:
    """Lower the case of the domain of a login (RFC 4343), keeping the local part as is."""
    local_part, separator, domain = login.partition("@")
    return local_part + separator + domain.lower()


def lower_addresses(*mails: str | None) -> frozenset[str]:
    """Return the mail addresses of a person in lowercase, the empty ones left out, to compare them without their
    case."""
    return frozenset(mail.lower() for mail in mails if mail)


def same_address(left: str | None, right: str | None) -> bool:
    """Return whether two mail addresses are the same, compared without their case; an empty one matches none."""
    return bool(left and right and left.lower() == right.lower())


def readable_size(octets: int) -> str:
    """Return a size as a person reads it: octets below 1 KB, else KB or MB with one decimal, 1024-based."""
    if octets < 1024:
        return f"{octets} B"
    if octets < 1024 * 1024:
        return f"{octets / 1024:.1f} KB"
    return f"{octets / (1024 * 1024):.1f} MB"


def get_domain_from_contact(string_input: str) -> str|None:
    """
    A contact is either directly a mail "foo@bar.nu" or a full name
    "Foo Bar <foo@bar.nu>"
    """
    mail = string_input.strip()
    if "<" in mail:
        try:
            idx = mail.index("<")
            mail = mail[idx+1:-1]  # extracting mail between < and >
            if '<' in mail or '>' in mail:
                raise ValueError(f"Contact is not conformed to 'CN <mail>': '{string_input}'")
        except (ValueError, IndexError) as e:
            raise ValueError(f"Contact is not conformed to 'CN <mail>': '{string_input}'") from e
    return get_domain_from_mail(mail)

def parse_url_str(url_str:str) -> dict:
    """
    Return a dict form an url string

    {
        'protocol': str, http, https, mysql...
        'hostname': str, hostname or ip
        'port': int, port
        'username': str|None, username of None value
        'password': str|None, password of None value
        'params': dict[str, str|list[str]], key = value
    }

    :param url_str: string of the url
    :type url_str: str
    :return: response dict
    :rtype: dict
    """
    parsed = URL(url_str)

    # Preserve all query values as lists
    params: dict = {}
    for k, v in parsed.query.items():
        if k in params:
            if isinstance(params[k], list):
                params[k].append(v)
            else:
                params[k] = [params[k], v]
        else:
            params[k] = v

    return {
        'protocol': parsed.scheme,
        'hostname': parsed.host if parsed.host else "", # pylint: disable=[using-constant-test]
        'port': parsed.port if parsed.port else 80, # pylint: disable=[using-constant-test]
        'username': parsed.user if parsed.user else "", # pylint: disable=[using-constant-test]
        'password': parsed.password if parsed.password else "", # pylint: disable=[using-constant-test]
        'params': params
    }


def get_imap_config_from_url(imap_str: str) -> dict:
    """
    Get a string of an imapr server url and convert it to a dict
    matching the csogo configuration:
    {
        "server": my.server.com;
        "port": 993,
        "encrytpion": SSL/TLS
    }
    Only put info from the string (if there is no port, the dict won't have the port key)

    :param imap_str: _description_
    :type imap_str: str
    :return: _description_
    :rtype: dict
    """
    ret :dict = {}
    imap_url = URL(imap_str)
    query    = imap_url.query
    tls      = query.get("tls", None)

    # Not supported by the imaplib in python
    # Was a mode to tell to check if the tls certificate is trusted and reject otherwise.
    # tlsVerifyMode = query.get("tlsVerifyMode", None)

    encryption: str|None = None
    default_port = 143

    if (scheme := imap_url.scheme) and scheme.lower() == "imaps":
        # Implicit tls
        encryption = cs.SOCKET_ENC_IMPLICIT_TLS
        default_port = 993
    if tls and tls.lower() == "yes":
        # explicit tls (starttls)
        encryption = cs.SOCKET_ENC_EXPLICIT_TLS
        default_port = 143

    if (host := imap_url.host_subcomponent):
        ret["server"] = host
    ret["port"] = port if (port := imap_url.explicit_port) else default_port
    if encryption:
        ret["encryption"] = encryption

    return ret


def get_sieve_config_from_url(sieve_str: str) -> dict:
    """
    Convert a per-user Sieve server (US_SIEVE_HOST_FIELDNAME, SOGo 5 SieveHostFieldName) to the
    keys of the Sieve client configuration it overrides.

    Accepted values, as in SOGo 5:
    * ``host``: the server only
    * ``sieve://host``, ``sieve://host:4190``, ``sieve://host:4190/?tls=YES`` (``tls=YES``: StartTLS)

    Only the parts given are returned: a missing port or encryption keeps the domain value
    (SOGO_D_SIEVE_PORT, SOGO_D_SIEVE_ENCRYPTION).

    :param sieve_str: Sieve server URL or hostname
    :type sieve_str: str
    :return: Subset of {"server", "port", "encryption"}
    :rtype: dict
    """
    if "://" not in sieve_str:
        return {"server": sieve_str} if sieve_str else {}

    ret: dict = {}
    sieve_url = URL(sieve_str)
    if (host := sieve_url.host_subcomponent):
        ret["server"] = host
    if (port := sieve_url.explicit_port):
        ret["port"] = port
    if (tls := sieve_url.query.get("tls")) and tls.lower() == "yes":
        ret["encryption"] = cs.SOCKET_ENC_EXPLICIT_TLS
    return ret


def quote(input_str:str) -> str:
    """
    Quote a string with "

    :param input: string to quote
    :type input: str
    :return: the string quoted
    :rtype: str
    """
    # Check if the string is already wrapped in double quotes
    if input_str.startswith('"') and input_str.endswith('"'):
        return input_str
    # Escape backslashes and double quotes
    escaped = input_str.replace('\\', '\\\\').replace('"', '\\"')
    return '"' + escaped + '"'

def unquote(input_str:str) -> str:
    """
    Reverse of quote(): remove the surrounding " and unescape the string.
    A string not wrapped in " is returned unchanged.

    :param input_str: string to unquote
    :type input_str: str
    :return: the string unquoted
    :rtype: str
    """
    if len(input_str) >= 2 and input_str.startswith('"') and input_str.endswith('"'):
        return input_str[1:-1].replace('\\"', '"').replace('\\\\', '\\')
    return input_str

def imap_join_folders(delimiter: str, first_path: str, second_path: str) -> str:
    """
    Join two imap folder_path together accordinf to the delimiter
    """
    if first_path[-1] == '"':
        # first paht like this '"my name"'
        first_path = first_path[1:-1]
    if second_path[0] == '"':
        # second path like this '"my name"'
        second_path = second_path[1:-1]
    return quote(f"{first_path}{delimiter}{second_path}")

# Prefix marking a tag as base32-encoded. Kept short and IMAP-atom-safe (letters/digits only)
# so it never collides with a plain user tag that happens to look like base32.
_IMAP_TAG_ENCODED_PREFIX = "B32-"


def encode_imap_tag(tag: str) -> str:
    """Encode a user-provided tag into a value that is safe to use as an IMAP flag/keyword.

    Per RFC 3501, a flag is an "atom" and cannot contain spaces, control characters or any of
    the special chars ( ) { % * " \\ ] plus SP and CTL. IMAP servers (Dovecot included) will
    otherwise silently split on whitespace, turning a single tag like "test avec espace" into
    three distinct flags ("test", "avec", "espace").

    To keep the round-trip lossless (spaces, accents, underscores, punctuation...), the tag is
    base32-encoded (padding stripped) and prefixed with a marker. Base32 only produces
    ``[A-Z2-7]`` characters, which are always valid IMAP atom characters.

    Tags that are already plain IMAP-safe atoms (letters/digits/._- only, no spaces) are
    returned unchanged to keep flags human-readable on the wire when possible.
    System flags (starting with '\\', e.g. \\Seen, \\Deleted) are always returned unchanged.

    :param tag: The raw tag value to encode.
    :type tag: str
    :return: A value safe to use as a single IMAP flag.
    :rtype: str
    """
    if tag.startswith('\\'):
        return tag
    if re.fullmatch(r'[A-Za-z0-9._-]+', tag):
        return tag
    encoded = base64.b32encode(tag.encode('utf-8')).decode('ascii').rstrip('=')
    return _IMAP_TAG_ENCODED_PREFIX + encoded


def decode_imap_tag(flag: str) -> str:
    """Decode an IMAP flag/keyword previously encoded with :func:`encode_imap_tag`.

    Flags that don't carry the encoding prefix (system flags, or plain tags that were kept
    as-is because they were already IMAP-safe) are returned unchanged.

    :param flag: The IMAP flag value as received from the server.
    :type flag: str
    :return: The original, human-readable tag value.
    :rtype: str
    """
    if not flag.startswith(_IMAP_TAG_ENCODED_PREFIX):
        return flag
    encoded = flag[len(_IMAP_TAG_ENCODED_PREFIX):]
    padding = '=' * (-len(encoded) % 8)
    try:
        return base64.b32decode(encoded + padding).decode('utf-8')
    except (ValueError, UnicodeDecodeError):
        # Not actually one of our encoded tags (unlikely collision); return as-is.
        return flag


def string_to_sort_score(s: str) -> int:
    """Convert a string to an integer score for sorting purposes."""
    score = 0
    for char in s:
        score = (score << 8) | ord(char)  # Décalage de 8 bits pour chaque caractère
    return score

def escape_imap_string(value: str) -> str:
    """Escape special characters for IMAP protocol."""
    # RFC 9051: Escape backslashes and double quotes
    return value.replace("\\", "\\\\").replace('"', '\\"')


def contains_nul(value: object) -> bool:
    """Return whether a NUL character is in a string of a value read from JSON, in the keys and the values of its
    objects and in the items of its arrays: no text column of the database stores it. Walked with a stack, a body
    nested at any depth."""
    pending: list[object] = [value]
    while pending:
        current: object = pending.pop()
        if isinstance(current, str):
            if "\x00" in current:
                return True
        elif isinstance(current, dict):
            pending.extend(current.keys())
            pending.extend(current.values())
        elif isinstance(current, list):
            pending.extend(current)
    return False


def get_invitation_filename(ics_payload: bytes) -> str:
    """Build the attachment name of a calendar part without filename: "<event uid>.ics".

    The UID is chosen by the mail's sender: characters unsafe in a filename or a URL path are
    replaced by "_", and its length is capped.

    :param ics_payload: The decoded content of the calendar part
    :type ics_payload: bytes
    :return: The filename, or MAIL_INVITATION_FALLBACK_FILENAME if the content holds no UID
    :rtype: str
    """
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_payload.decode("utf-8", errors="replace"))
    match = re.search(r"^UID(?:;[^:\r\n]*)?:[ \t]*(.+?)[ \t]*\r?$", unfolded, re.MULTILINE | re.IGNORECASE)
    if match is None:
        return cs.MAIL_INVITATION_FALLBACK_FILENAME
    return f"{re.sub(r'[^\w.@-]', '_', match.group(1))[:200]}.ics"

# -*- coding: utf-8 -*-
"""
SOGo 5 parameters -> SOGo 6 settings: the rule table of the migration script (sogo5_config_migrate.py).

Python standard library only, Python >= 3.9: the script may run on the SOGo 5 host.

Each table maps a SOGo 5 key to one of:

* "SOGO_X_KEY": direct copy, the value is converted to the type of the SOGo 6 key (bool, int, list, str).
* Rule(...): a transform. Rule.fn(ctx) returns {SOGo 6 key: value}. The same Rule object can be listed under
  several SOGo 5 keys: it then runs once per scope with all of them (group rule, e.g. Jitsi URL + room prefix).
* drop(reason): known, not migrated on purpose. The reason is printed in the report.
* todo(reason): no SOGo 6 decision yet (NOT_DECIDED in the report).
* deploy(hint): belongs to gunicorn / Docker / Kubernetes / reverse proxy now (DEPLOYMENT in the report).
* debug(): debug or logging switch (IGNORED_DEBUG in the report).

The dictionaries follow the SOGo 5 scope of the key, which is how it is read from sogo.conf:
system_526 (S, top level only), domain_526 (D), users_default_526 (U, the domain/system value is the
user's default) and user_source_256 (keys of a SOGoUserSources entry).
The value is written where the SOGo 6 key prefix says: SOGO_S_ -> system, SOGO_D_ / US_ -> domain
(an S key goes to the default domain), SOGO_U_ -> user defaults, SOGO_P_ -> process.

The SOGo 5 behaviour reproduced by each rule comes from the SOGo 5 / SOPE code (file:line in the comments),
not always from the Installation Guide: https://www.sogo.nu/files/docs/SOGoInstallationGuide.html
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote

# Report categories
MIGRATED = "MIGRATED"
DEFAULT_PRESERVED = "DEFAULT_PRESERVED"
BEHAVIOUR_CHANGE = "BEHAVIOUR_CHANGE"
DROPPED = "DROPPED"
DEPLOYMENT = "DEPLOYMENT"
NOT_DECIDED = "NOT_DECIDED"
MANUAL = "MANUAL"
UNKNOWN = "UNKNOWN"
IGNORED_DEBUG = "IGNORED_DEBUG"
ERROR = "ERROR"

CATEGORIES = (
    ERROR,
    MANUAL,
    UNKNOWN,
    BEHAVIOUR_CHANGE,
    NOT_DECIDED,
    MIGRATED,
    DEFAULT_PRESERVED,
    DROPPED,
    DEPLOYMENT,
    IGNORED_DEBUG,
)


@dataclass(frozen=True, eq=False)
class Rule:
    """
    How one SOGo 5 key (or a group of keys sharing this object) becomes SOGo 6 settings.

    :param targets: SOGo 6 keys this rule can write (for the report and the defaults policy)
    :param fn: fn(ctx) -> {SOGo 6 key: value}. None: nothing is written (see category)
    :param category: report category when the key is present and the rule writes nothing special
    :param note: shown in the report
    :param inputs: other SOGo 5 keys read by fn that are not listed in the tables under this rule
    :param when_absent: also run fn when none of the inputs is in sogo.conf (SOGo 5 default to keep, section E)
    :param per_domain: S rule that gives a value per domain (evaluated in every domain, reading top-level keys)
    :param warn: for drop(): the reason is a WARNING when the key is present
    """

    targets: Tuple[str, ...] = ()
    fn: Optional[Callable[["Any"], Dict[str, Any]]] = None
    category: str = MIGRATED
    note: str = ""
    inputs: Tuple[str, ...] = ()
    when_absent: bool = False
    per_domain: bool = False
    warn: bool = False


def drop(reason: str, warn: bool = False) -> Rule:
    """Known key, not migrated on purpose."""
    return Rule(category=DROPPED, note=reason, warn=warn)


def todo(reason: str = "no SOGo 6 decision yet") -> Rule:
    """No SOGo 6 equivalent decided yet."""
    return Rule(category=NOT_DECIDED, note=reason)


def deploy(hint: str) -> Rule:
    """Now a deployment setting (gunicorn, container, reverse proxy)."""
    return Rule(category=DEPLOYMENT, note=hint)


def debug(reason: str = "debug / logging switch") -> Rule:
    """Debug or logging key."""
    return Rule(category=IGNORED_DEBUG, note=reason)


###########################################################################################################
# Value helpers (SOGo 5 semantics)
###########################################################################################################


def bool_value(value: Any) -> bool:
    """
    Like -[NSString boolValue]: true if the trimmed string starts with Y, y, T, t or a digit 1-9.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        text = value.strip()
        return bool(text) and (text[0] in "YyTt" or text[0] in "123456789")
    return False


def int_value(value: Any, ctx: Any = None, key: str = "") -> Optional[int]:
    """
    int(str); a decimal string becomes an int (WARNING if it was not whole). None if not a number.
    """
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    try:
        number = float(str(value).strip())
    except ValueError:
        if ctx is not None:
            ctx.error(f"{key or ctx.key} = {value!r} is not a number")
        return None
    if not number.is_integer() and ctx is not None:
        ctx.warn(f"{key or ctx.key} = {value!r} is not a whole number: {int(number)} used")
    return int(number)


def list_value(value: Any) -> List[Any]:
    """
    Array as is; a single string where a list is expected becomes a one-item list (SOGo 5 accepts both).
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, str) and value == "":
        return []
    return [value]


def str_list(value: Any) -> List[str]:
    """
    List of strings; a string with commas ("uid, mail") is split (SOGo 5 componentsSeparatedByString for some keys).
    """
    items: List[str] = []
    for item in list_value(value):
        if isinstance(item, str) and "," in item:
            items.extend(part.strip() for part in item.split(",") if part.strip())
        elif item is not None and str(item).strip():
            items.append(str(item).strip())
    return items


def is_loopback(host: str) -> bool:
    """True for localhost and loopback addresses."""
    host = host.strip("[]").lower()
    return host in ("localhost", "::1") or host.startswith("127.") or host.endswith(".localhost")


def _query(query: str) -> Dict[str, str]:
    params: Dict[str, str] = {}
    for part in query.split("&"):
        if not part:
            continue
        name, _, value = part.partition("=")
        params[unquote(name)] = unquote(value)
    return params


@dataclass
class ServerUrl:
    """A SOGo 5 server value split into its parts. scheme is "" when the value had none."""

    scheme: str = ""
    host: str = ""
    port: int = 0
    query: Dict[str, str] = field(default_factory=dict)
    user: str = ""
    password: str = ""
    path: str = ""


def parse_server(value: str) -> ServerUrl:
    """
    Split h, h:p, scheme://[user[:pwd]@]h[:p][/path][?query] (what NSURL / SOPE accept).

    :raises ValueError: on a bad port
    """
    text = str(value).strip()
    url = ServerUrl()
    if "://" in text:
        url.scheme, text = text.split("://", 1)
        url.scheme = url.scheme.lower()
    if "?" in text:
        text, query = text.split("?", 1)
        url.query = _query(query)
    if "/" in text:
        text, url.path = text.split("/", 1)
    if "@" in text:
        creds, text = text.rsplit("@", 1)
        url.user, _, url.password = creds.partition(":")
        url.user, url.password = unquote(url.user), unquote(url.password)
    if text.startswith("["):  # [IPv6]:port
        host, _, rest = text[1:].partition("]")
        url.host = host
        port = rest[1:] if rest.startswith(":") else ""
    elif text.count(":") == 1:
        url.host, port = text.split(":")
    else:
        url.host, port = text, ""
    if port:
        if not port.isdigit():
            raise ValueError(f"bad port {port!r}")
        url.port = int(port)
    return url


def check_cert_from_verify_mode(query: Dict[str, str], host: str) -> str:
    """
    *_CHECK_CERT from the SOPE tlsVerifyMode query parameter (NGActiveSSLSocket.m):
    absent -> trusted, none -> none, allowInsecureLocalhost -> none for localhost only.
    """
    mode = ""
    for name, value in query.items():
        if name.lower() == "tlsverifymode":
            mode = value.lower()
    if mode == "none":
        return "none"
    if mode == "allowinsecurelocalhost":
        return "none" if is_loopback(host) else "trusted"
    return "trusted"


def _server_targets(prefix: str, host: str, port: int, enc: str, check: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {f"{prefix}_SERVER": host, f"{prefix}_PORT": port, f"{prefix}_ENCRYPTION": enc}
    if enc != "None":
        out[f"{prefix}_CHECK_CERT"] = check
    return out


def _server_notes(ctx: Any, prefix: str, check: str) -> None:
    if check == "none":
        ctx.warn(f"{prefix}_CHECK_CERT = none: the server certificate is not checked (as in SOGo 5)")
    ctx.info(f"{prefix}_CA_PATH is not set (no SOGo 5 equivalent): set it if the server uses a private CA")


###########################################################################################################
# Rules: authentication (C7, SOGoLoginTypeByDomain section 5.5, H2)
###########################################################################################################

# SOGo 5 key -> SOGo 6 key, plus the type conversion done by the auth rule
OPENID_KEYS = {
    "SOGoOpenIdConfigUrl": ("SOGO_D_OPENID_CONFIG_URL", "str"),
    "SOGoOpenIdClient": ("SOGO_D_OPENID_CLIENT_ID", "str"),  # OAuth client id (D12)
    "SOGoOpenIdClientSecret": ("SOGO_D_OPENID_CLIENT_SECRET", "str"),
    "SOGoOpenIdScope": ("SOGO_D_OPENID_SCOPE", "str"),
    "SOGoOpenIdEmailParam": ("SOGO_D_OPENID_EMAIL", "str"),
    "SOGoOpenIdEnableRefreshToken": ("SOGO_D_OPENID_REFRESH_ENABLE", "bool"),
    "SOGoOpenIdTokenCheckInterval": ("SOGO_D_OPENID_TOKEN_CHECK_INTERVAL", "int"),
    "SOGoOpenIdLogoutEnabled": ("SOGO_D_OPENID_ENDSESSION_ENABLED", "bool"),
}

# Pseudo keys set from a SOGoLoginTypeByDomain entry (section 5.5)
LOGIN_TYPE_KEY = "SOGoLoginTypeByDomain.type"


def _auth(ctx: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    login_type = ctx.get(LOGIN_TYPE_KEY)
    if login_type is not None:
        # SOGoRootPage.m:907: compared case-sensitively, only plain and openid can log in
        if login_type in ("plain", "openid"):
            auth_type = login_type
        else:
            ctx.error(
                f"SOGoLoginTypeByDomain type = {login_type!r}: SOGo 5 refused the login for this domain "
                "(HTTP 400), only plain and openid work"
            )
            return {}
    else:
        value = ctx.get("SOGoAuthenticationType")
        text = str(value or "").strip().lower()  # SOGoSystemDefaults.m:741 lowercases it
        if text in ("cas", "saml2"):
            ctx.warn(
                f"SOGoAuthenticationType = {value}: {text.upper()} is not implemented in SOGo 6 yet, "
                "authentication not migrated (writing plain would change how users log in)"
            )
            ctx.set_category(MANUAL)
            return {}
        if text == "openid":
            auth_type = "openid"
        else:
            auth_type = "plain"
            if text not in ("", "ldap", "sql", "plain"):
                ctx.warn(
                    f"SOGoAuthenticationType = {value!r} is unknown: SOGo 5 used the login form, migrated as plain"
                )
    out["SOGO_D_AUTH_TYPE"] = auth_type
    openid_present = [k for k in OPENID_KEYS if ctx.get(k) is not None]
    if auth_type != "openid":
        if openid_present:
            ctx.info(f"{', '.join(openid_present)} ignored: authentication is not openid")
        return out
    for key, (target, kind) in OPENID_KEYS.items():
        value = ctx.get(key)
        if value is None:
            continue
        if kind == "bool":
            out[target] = bool_value(value)
        elif kind == "int":
            number = int_value(value, ctx, key)
            if number is not None:
                out[target] = number
        else:
            out[target] = str(value)
    redirect = ctx.answer_openid_redirect()
    if redirect:
        out["SOGO_D_OPENID_ALLOW_REDIRECT"] = redirect
    return out


AUTH_RULE = Rule(
    targets=("SOGO_D_AUTH_TYPE", "SOGO_D_OPENID_ALLOW_REDIRECT") + tuple(t for t, _ in OPENID_KEYS.values()),
    fn=_auth,
    inputs=(LOGIN_TYPE_KEY,),
    when_absent=True,
    per_domain=True,
    note="C7: plain / openid; SOGoLoginTypeByDomain wins over SOGoAuthenticationType",
)


###########################################################################################################
# Rules: failed logins (G4)
###########################################################################################################


def _failed_login(ctx: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    count = (
        int_value(ctx.get("SOGoMaximumFailedLoginCount"), ctx, "SOGoMaximumFailedLoginCount")
        if ctx.has("SOGoMaximumFailedLoginCount")
        else 0
    )
    interval = ctx.get("SOGoMaximumFailedLoginInterval")
    block = ctx.get("SOGoFailedLoginBlockInterval")
    if count:
        out["SOGO_D_LOGIN_CHECK_MAX_ATTEMPT"] = count
        # The SOGo 5 interval default is 10 s (SOGoSystemDefaults.m:899), the SOGo 6 default 600 s
        span = int_value(interval, ctx, "SOGoMaximumFailedLoginInterval") if interval is not None else 10
        if span is not None:
            out["SOGO_D_LOGIN_CHECK_TIME_SPAN"] = max(span, 5)
            if span < 60:
                ctx.warn("a window this short only blocks fast attacks, consider a longer SOGO_D_LOGIN_CHECK_TIME_SPAN")
    elif interval is not None:
        number = int_value(interval, ctx, "SOGoMaximumFailedLoginInterval")
        if number is not None:
            out["SOGO_D_LOGIN_CHECK_TIME_SPAN"] = max(number, 5)
    if block is not None:
        number = int_value(block, ctx, "SOGoFailedLoginBlockInterval")
        if number is not None:
            out["SOGO_D_LOGIN_CHECK_BLOCK_TIME"] = max(number, 5)
    if out:
        ctx.info("SOGo 6 does what the SOGo 5 docs say: a sliding window of TIME_SPAN, then a real block of BLOCK_TIME")
    return out


FAILED_LOGIN_RULE = Rule(
    targets=("SOGO_D_LOGIN_CHECK_MAX_ATTEMPT", "SOGO_D_LOGIN_CHECK_TIME_SPAN", "SOGO_D_LOGIN_CHECK_BLOCK_TIME"),
    fn=_failed_login,
    note="G4",
)


###########################################################################################################
# Rules: password recovery (C22, D11) - per domain, applied once domain names are known (script finalize)
###########################################################################################################


def _password_recovery(ctx: Any) -> Dict[str, Any]:
    enabled = bool_value(ctx.get("SOGoPasswordRecoveryEnabled"))
    domains = ctx.get("SOGoPasswordRecoveryDomains")
    if not enabled:
        if domains is not None:
            ctx.info("SOGoPasswordRecoveryDomains ignored: SOGoPasswordRecoveryEnabled is NO")
        return {}
    allowed = True
    if domains is not None:
        listed = {str(d).strip().lower() for d in list_value(domains)}
        allowed = ctx.domain_name_matches(listed)
    if not allowed:
        return {"SOGO_D_PWD_RECOVERY": False}
    if ctx.auth_type() != "plain":
        ctx.warn("SOGO_D_PWD_RECOVERY needs SOGO_D_AUTH_TYPE = plain")
    ctx.info("password recovery itself is not implemented yet in SOGo 6")
    return {"SOGO_D_PWD_RECOVERY": True, "SOGO_D_PWD_RECOVERY_METHOD": ["secretQuestion", "secondaryEmail"]}


def _login_domains(ctx: Any) -> Dict[str, Any]:
    names = []
    for item in list_value(ctx.get("SOGoLoginDomains")):
        name = ctx.domain_name_for(str(item))
        if name not in names:
            names.append(name)
    return {"SOGO_S_LOGIN_DOMAINS": names}


PASSWORD_RECOVERY_RULE = Rule(
    targets=("SOGO_D_PWD_RECOVERY", "SOGO_D_PWD_RECOVERY_METHOD"),
    fn=_password_recovery,
    per_domain=True,
    note="C22 / D11",
)


###########################################################################################################
# Rules: mail servers (C5, C6, C8)
###########################################################################################################


def _imap_url(ctx: Any, value: Any) -> Optional[ServerUrl]:
    try:
        return parse_server(value)
    except ValueError as exc:
        ctx.error(f"cannot read the server value {value!r}: {exc}")
        return None


def _imap_server(ctx: Any) -> Dict[str, Any]:
    value = ctx.get("SOGoIMAPServer")
    if value is None:
        ctx.info(
            "SOGoIMAPServer is not set: no IMAP settings written; without IMAP the mail module cannot work "
            "(remove mail from SOGO_D_MODULE_ACCESS for a calendar-only setup)"
        )
        return {}
    url = _imap_url(ctx, value)
    if url is None:
        return {}
    # SOGoUser.m ~698: imaps + tls=YES -> StartTLS 143, imaps -> SSL/TLS 993, else tls=YES -> StartTLS
    tls = url.query.get("tls", "").lower() == "yes"
    if url.scheme == "imaps" and not tls:
        enc, port = "SSL/TLS", 993
    else:
        enc, port = ("StartTLS" if tls else "None"), 143
    if url.scheme not in ("", "imap", "imaps"):
        ctx.warn(f"unknown scheme {url.scheme!r} in SOGoIMAPServer, read as imap")
    port = url.port or port
    check = check_cert_from_verify_mode(url.query, url.host)
    out = _server_targets("SOGO_D_IMAP", url.host, port, enc, check)
    if enc != "None":
        _server_notes(ctx, "SOGO_D_IMAP", check)
    return out


IMAP_RULE = Rule(
    targets=("SOGO_D_IMAP_SERVER", "SOGO_D_IMAP_PORT", "SOGO_D_IMAP_ENCRYPTION", "SOGO_D_IMAP_CHECK_CERT"),
    fn=_imap_server,
    note="C5",
)


def _sieve_server(ctx: Any) -> Dict[str, Any]:
    value = ctx.get("SOGoSieveServer")
    if value is None:
        imap = ctx.get("SOGoIMAPServer")
        if imap is None:
            return {}
        url = _imap_url(ctx, imap)
        if url is None:
            return {}
        # SOGoSieveManager.m ~745: no SOGoSieveServer -> IMAP host, port 4190, no TLS
        return {"SOGO_D_SIEVE_SERVER": url.host, "SOGO_D_SIEVE_PORT": 4190, "SOGO_D_SIEVE_ENCRYPTION": "None"}
    text = str(value).strip()
    if "://" not in text:
        if ":" in text:
            # SOGo 5 read "h" as a URL scheme and "h:p" as the host: it never worked
            ctx.error(
                f"SOGoSieveServer = {text!r} (host:port without sieve://) never worked in SOGo 5: "
                "write sieve://host:port"
            )
            return {}
        return {"SOGO_D_SIEVE_SERVER": text, "SOGO_D_SIEVE_PORT": 4190, "SOGO_D_SIEVE_ENCRYPTION": "None"}
    url = _imap_url(ctx, text)
    if url is None:
        return {}
    tls = url.query.get("tls", "").lower() == "yes"
    enc = "StartTLS" if tls else "None"
    check = check_cert_from_verify_mode(url.query, url.host)
    out = _server_targets("SOGO_D_SIEVE", url.host, url.port or 4190, enc, check)
    if enc != "None":
        _server_notes(ctx, "SOGO_D_SIEVE", check)
    return out


SIEVE_RULE = Rule(
    targets=("SOGO_D_SIEVE_SERVER", "SOGO_D_SIEVE_PORT", "SOGO_D_SIEVE_ENCRYPTION", "SOGO_D_SIEVE_CHECK_CERT"),
    fn=_sieve_server,
    when_absent=True,
    note="C5",
)


def _smtp_server(ctx: Any) -> Dict[str, Any]:
    value = ctx.get("SOGoSMTPServer")
    if value is None:
        ctx.info(
            "SOGoSMTPServer is not set: no SMTP settings written; without SMTP, mails, calendar invitations "
            "and email reminders cannot be sent"
        )
        return {}
    url = _imap_url(ctx, value)
    if url is None:
        return {}
    # SOPE NGSmtpClient.m ~177: smtps -> SSL/TLS, tls=YES (case-sensitive) -> StartTLS
    tls_value = url.query.get("tls")
    tls = tls_value == "YES"
    if tls_value is not None and not tls and tls_value.lower() == "yes":
        ctx.warn(f"tls={tls_value}: SOGo 5 compared it case-sensitively and ignored it, migrated without TLS")
    if tls:
        enc = "StartTLS"
    elif url.scheme == "smtps":
        enc = "SSL/TLS"
    else:
        enc = "None"
    port = url.port or (465 if url.scheme == "smtps" and not tls else 25)
    check = check_cert_from_verify_mode(url.query, url.host)
    out = _server_targets("SOGO_D_SMTP", url.host, port, enc, check)
    if enc != "None":
        _server_notes(ctx, "SOGO_D_SMTP", check)
    return out


SMTP_RULE = Rule(
    targets=("SOGO_D_SMTP_SERVER", "SOGO_D_SMTP_PORT", "SOGO_D_SMTP_ENCRYPTION", "SOGO_D_SMTP_CHECK_CERT"),
    fn=_smtp_server,
    note="C5",
)


def _smtp_auth(ctx: Any) -> Dict[str, Any]:
    value = ctx.get("SOGoSMTPAuthenticationType")
    if value is None:
        return {}
    text = str(value).strip().lower()  # SOGoMailer.m:296
    if text in ("plain", "xoauth2"):
        return {"SOGO_D_SMTP_AUTH_MECH": text}
    if text in ("", "none"):
        return {}
    ctx.warn(f"SOGoSMTPAuthenticationType = {value!r} was ignored by SOGo 5 (only plain and xoauth2 authenticate)")
    return {}


def _imap_auth(ctx: Any) -> Dict[str, Any]:
    # SOPE uses NGImap4AuthMechanism for IMAP and Sieve (NGImap4Client.m:721, NGSieveClient.m:97,431-464)
    value = ctx.get("NGImap4AuthMechanism")
    if value is None:
        return {"SOGO_D_IMAP_AUTH_MECH": "login", "SOGO_D_SIEVE_AUTH_MECH": "plain"}
    text = str(value).strip()
    if text.lower() == "plain":
        return {"SOGO_D_IMAP_AUTH_MECH": "plain", "SOGO_D_SIEVE_AUTH_MECH": "plain"}
    if text == "xoauth2":
        return {"SOGO_D_IMAP_AUTH_MECH": "xoauth2", "SOGO_D_SIEVE_AUTH_MECH": "xoauth2"}
    if text.lower() == "xoauth2":
        ctx.warn(f"NGImap4AuthMechanism = {text}: did not work in SOGo 5 (case-sensitive), migrated as xoauth2")
        return {"SOGO_D_IMAP_AUTH_MECH": "xoauth2", "SOGO_D_SIEVE_AUTH_MECH": "xoauth2"}
    ctx.warn(f"NGImap4AuthMechanism = {text!r} is not supported by SOGo 6: IMAP uses login, Sieve plain")
    return {"SOGO_D_IMAP_AUTH_MECH": "login", "SOGO_D_SIEVE_AUTH_MECH": "plain"}


def _sieve_folder_encoding(ctx: Any) -> Dict[str, Any]:
    value = ctx.get("SOGoSieveFolderEncoding")
    if value == "UTF-8":  # SOGoMailAccount.m:80: case-sensitive, anything else is UTF-7
        return {"SOGO_D_SIEVE_FOLDER_ENCODING": "utf-8"}
    if value is not None and str(value) != "UTF-7":
        ctx.warn(f"SOGoSieveFolderEncoding = {value!r}: SOGo 5 only knew exactly UTF-8, it used UTF-7")
    return {"SOGO_D_SIEVE_FOLDER_ENCODING": "utf-7"}


def _timeout(target: str) -> Callable[[Any], Dict[str, Any]]:
    def _fn(ctx: Any) -> Dict[str, Any]:
        number = int_value(ctx.get(ctx.key), ctx)
        if number is None:
            return {}
        if not 1 <= number <= 300:
            clamped = min(max(number, 1), 300)
            ctx.warn(f"{ctx.key} = {number} is outside 1..300: {clamped} used")
            number = clamped
        return {target: number}

    return _fn


###########################################################################################################
# Rules: mail settings
###########################################################################################################

MODULE_NAMES = {"Mail": "mail", "Calendar": "calendar", "Contacts": "contact"}


def _module_list(target: str) -> Callable[[Any], Dict[str, Any]]:
    """C2: exact SOGo 5 strings only (compared case-sensitively); absent -> [] (SOGo 5 default: nothing disabled)."""

    def _fn(ctx: Any) -> Dict[str, Any]:
        result: List[str] = []
        for item in list_value(ctx.get(ctx.key)):
            if item in MODULE_NAMES:
                if MODULE_NAMES[item] not in result:
                    result.append(MODULE_NAMES[item])
            else:
                ctx.warn(f"{item!r} ignored: SOGo 5 only knew exactly Mail, Calendar, Contacts")
        return {target: result}

    return _fn


def _filtering(ctx: Any) -> Dict[str, Any]:
    """D1: filtering on if any of the four is on; each feature keeps its value (SOGo 5 default NO each)."""
    scripts = bool_value(ctx.get("SOGoSieveScriptsEnabled"))
    vacation = bool_value(ctx.get("SOGoVacationEnabled"))
    forward = bool_value(ctx.get("SOGoForwardEnabled"))
    notify = bool_value(ctx.get("SOGoNotificationEnabled"))
    filtering = scripts or vacation or forward or notify
    if filtering and not scripts:
        ctx.warn(
            "mail filtering turned on for vacation / forward / notify: the custom filter editor becomes "
            "visible to users (SOGo 6 has no flag to hide it)"
        )
    return {
        "SOGO_D_MAIL_FILTERING_ENABLED": filtering,
        "SOGO_D_VACATION_ENABLED": vacation,
        "SOGO_D_FORWARD_ENABLED": forward,
        "SOGO_D_NOTIFY_ENABLED": notify,
    }


FILTERING_RULE = Rule(
    targets=(
        "SOGO_D_MAIL_FILTERING_ENABLED",
        "SOGO_D_VACATION_ENABLED",
        "SOGO_D_FORWARD_ENABLED",
        "SOGO_D_NOTIFY_ENABLED",
    ),
    fn=_filtering,
    when_absent=True,
    note="D1",
)


def _forward_constraints(ctx: Any) -> Dict[str, Any]:
    """Review F: written to SOGO_D_FORWARD_* and SOGO_D_NOTIFY_* (SOGo 5 applied the constraint to both)."""
    value = ctx.get("SOGoForwardConstraints")
    domains = str_list(ctx.get("SOGoForwardConstraintsDomains"))
    level = int_value(value, ctx, "SOGoForwardConstraints") if value is not None else 0
    if level is None:
        return {}
    out: Dict[str, Any] = {}
    if level == 0:
        scope = "all"
        if domains:
            ctx.info("SOGoForwardConstraintsDomains ignored: SOGoForwardConstraints = 0 (no constraint)")
    elif level == 1:
        scope = "domain"
        ctx.info(
            "SOGoForwardConstraints = 1 -> scope domain: SOGo 6 needs an existing user the user can see "
            "(SOGo 5 only compared mail domains)"
        )
    elif level in (2, 3):
        scope = "domain"
        if level == 2:
            ctx.warn("SOGoForwardConstraints = 2: SOGo 6 also allows the addresses of the users of the domain")
        if domains:
            out["SOGO_D_FORWARD_WHITELIST"] = domains
            out["SOGO_D_NOTIFY_WHITELIST"] = domains
    else:
        ctx.error(f"SOGoForwardConstraints = {value!r}: only 0 to 3 exist")
        return {}
    out["SOGO_D_FORWARD_SCOPE"] = scope
    out["SOGO_D_NOTIFY_SCOPE"] = scope
    return out


FORWARD_CONSTRAINTS_RULE = Rule(
    targets=("SOGO_D_FORWARD_SCOPE", "SOGO_D_NOTIFY_SCOPE", "SOGO_D_FORWARD_WHITELIST", "SOGO_D_NOTIFY_WHITELIST"),
    fn=_forward_constraints,
    note="review F",
)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _junk_settings(ctx: Any) -> Dict[str, Any]:
    """C9 (SOGoMailFolder.m:855): only vendor generic sends reports."""
    value = ctx.get("SOGoMailJunkSettings")
    if not isinstance(value, dict):
        ctx.error("SOGoMailJunkSettings must be a dictionary")
        return {}
    vendor = value.get("vendor")
    if vendor is None or str(vendor).lower() != "generic":
        if vendor is not None:
            ctx.warn(f"vendor = {vendor!r}: SOGo 5 only sent reports for generic, nothing migrated")
        return {}
    out: Dict[str, Any] = {"SOGO_D_MAIL_JUNK_SETTINGS": "mail"}
    for name, target in (
        ("junkEmailAddress", "SOGO_D_MAIL_JUNK_MAIL_SPAM"),
        ("notJunkEmailAddress", "SOGO_D_MAIL_JUNK_MAIL_HAM"),
    ):
        address = value.get(name)
        if address is None:
            ctx.warn(f"{name} is missing: SOGo 5 could not send this report direction either")
        elif EMAIL_RE.match(str(address)):
            out[target] = str(address)
        else:
            ctx.error(f"{name} = {address!r} is not a valid address")
    if "limit" in value:
        ctx.info("limit not migrated: SOGo 6 will send the reports as background jobs")
    for name in value:
        if name not in ("vendor", "junkEmailAddress", "notJunkEmailAddress", "limit"):
            ctx.warn(f"unknown entry {name!r} in SOGoMailJunkSettings, ignored")
    ctx.info("SOGo 6 does not send junk reports yet (setting stored)")
    return out


def _soft_quota(ctx: Any) -> Dict[str, Any]:
    """C4: integer percentage with two decimals (10000 = 100.00 %)."""
    value = ctx.get("SOGoSoftQuotaRatio")
    try:
        ratio = float(str(value))
    except ValueError:
        ctx.error(f"SOGoSoftQuotaRatio = {value!r} is not a number")
        return {}
    if not 0 < ratio <= 1:
        ctx.error(f"SOGoSoftQuotaRatio = {value!r} must be in ]0, 1]")
        return {}
    return {"SOGO_D_SOFT_EMAIL_QUOTA": max(round(ratio * 10000), 1)}


def _file_content(ctx: Any, key: str) -> Optional[str]:
    path = ctx.get(key)
    if path is None:
        return None
    content, error = ctx.read_file(str(path))
    if error:
        ctx.error(f"{key} = {path}: {error} (use --files-root to read a copy of the SOGo 5 host files)")
        return None
    return content.replace("\r\n", "\n").replace("\r", "\n")


def _sieve_template(target: str) -> Callable[[Any], Dict[str, Any]]:
    """C10: SOGo 6 wants the raw Sieve content, read at migration time."""

    def _fn(ctx: Any) -> Dict[str, Any]:
        content = _file_content(ctx, ctx.key)
        if content is None:
            return {}
        ctx.info("Sieve syntax is checked by SOGo 6 on import (--validate-with-app checks it now)")
        return {target: content}

    return _fn


def _vacation_template(ctx: Any) -> Dict[str, Any]:
    """C10: header + 4 newlines + footer, proposed in the user's vacation form (never added at send time)."""
    header = _file_content(ctx, "SOGoVacationHeaderTemplateFile") if ctx.has("SOGoVacationHeaderTemplateFile") else None
    footer = _file_content(ctx, "SOGoVacationFooterTemplateFile") if ctx.has("SOGoVacationFooterTemplateFile") else None
    parts = [p.strip("\n") for p in (header, footer) if p and p.strip()]
    if not parts:
        return {}
    text = "\n\n\n\n".join(parts)
    if "%{daysBetweenResponse}" in text:
        ctx.warn("%{daysBetweenResponse} is not replaced in SOGo 6: edit the template")
    ctx.info(
        "users who already had a vacation message keep their own text, without the header/footer "
        "(SOGo 5 added them at send time)"
    )
    return {"SOGO_D_VACATION_TEMPLATE_TEXT": text}


VACATION_TEMPLATE_RULE = Rule(targets=("SOGO_D_VACATION_TEMPLATE_TEXT",), fn=_vacation_template, note="C10")


def _jitsi(ctx: Any) -> Dict[str, Any]:
    base = ctx.get("SOGoCalendarJitsiBaseUrl")
    prefix = ctx.get("SOGoCalendarJitsiRoomPrefix")
    url = str(base) if base is not None else "https://meet.jit.si"  # SOGoDomainDefaults.m:182
    if prefix is not None:
        prefix = str(prefix)
        if prefix.endswith("/"):
            url = url.rstrip("/") + "/" + prefix.lstrip("/")
        else:
            ctx.info(
                f"SOGoCalendarJitsiRoomPrefix = {prefix!r} not migrated (only a prefix ending in / is merged "
                "into SOGO_D_JITSI_BASE_URL)"
            )
    if base is None and (prefix is None or not prefix.endswith("/")):
        return {}
    return {"SOGO_D_JITSI_BASE_URL": url}


JITSI_RULE = Rule(targets=("SOGO_D_JITSI_BASE_URL",), fn=_jitsi, note="review F")


def _creation_notif(ctx: Any) -> Dict[str, Any]:
    """D8: covers calendars and address books; absent -> false (SOGo 5 default NO)."""
    value = bool_value(ctx.get("SOGoFoldersSendEMailNotifications"))
    return {"SOGO_U_CALENDAR_CREATION_NOTIF": value, "SOGO_U_ADDRESSBOOK_CREATION_NOTIF": value}


def _public_access(ctx: Any) -> Dict[str, Any]:
    value = bool_value(ctx.get("SOGoEnablePublicAccess"))  # D9
    return {"SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE": value, "SOGO_D_CARDAV_PUBLIC_ACCESS_ENABLE": value}


def _identities(ctx: Any) -> Dict[str, Any]:
    """C1: inverted; absent -> identities allowed (SOGo 6 default: disabled)."""
    return {"SOGO_D_IDENTITIES_ENABLED": not bool_value(ctx.get("SOGoCreateIdentitiesDisabled"))}


def _autocompletion_min(ctx: Any) -> Dict[str, Any]:
    number = int_value(ctx.get("SOGoSearchMinimumWordLength"), ctx)
    if number is None:
        return {}
    return {"SOGO_D_AUTOCOMPLETION_MIN_LEN": max(number + 1, 2)}  # C3


def _appointment_notifications(ctx: Any) -> Dict[str, Any]:
    if not bool_value(ctx.get(ctx.key)):
        ctx.warn("SOGoAppointmentSendEMailNotifications = NO is not migrated: SOGo 6 always sends invitation emails")
    return {}


def _warn_list(message: str) -> Callable[[Any], Dict[str, Any]]:
    def _fn(ctx: Any) -> Dict[str, Any]:
        values = ", ".join(str(v) for v in list_value(ctx.get(ctx.key)))
        ctx.warn(message.format(values=values))
        return {}

    return _fn


###########################################################################################################
# Rules: user defaults
###########################################################################################################


def _hour(target: str) -> Callable[[Any], Dict[str, Any]]:
    """C11: "8" -> "08:00" (an HH:MM value is kept)."""

    def _fn(ctx: Any) -> Dict[str, Any]:
        value = str(ctx.get(ctx.key)).strip()
        match = re.match(r"^(\d{1,2})(?::(\d{2}))?$", value)
        if not match or int(match.group(1)) > 24 or int(match.group(2) or 0) > 59:
            ctx.error(f"{ctx.key} = {value!r} is not an hour")
            return {}
        return {target: f"{int(match.group(1)):02d}:{match.group(2) or '00'}"}

    return _fn


def _refresh_view(ctx: Any) -> Dict[str, Any]:
    """C11: manually 0, every_minute 1, every_N_minutes N, once_per_hour 60."""
    value = str(ctx.get("SOGoRefreshViewCheck")).strip()
    minutes: Optional[int]
    if value == "manually":
        minutes = 0
    elif value == "every_minute":
        minutes = 1
    elif value == "once_per_hour":
        minutes = 60
    else:
        match = re.match(r"^every_(\d+)_minutes$", value)
        minutes = int(match.group(1)) if match else None
    if minutes is None:
        ctx.error(f"SOGoRefreshViewCheck = {value!r} is unknown")
        return {}
    return {"SOGO_U_REFRESH_MAIL_VIEW": minutes}


WEEKDAYS = {"SU": 0, "MO": 1, "TU": 2, "WE": 3, "TH": 4, "FR": 5, "SA": 6}


def _weekdays(ctx: Any) -> Dict[str, Any]:
    days: List[int] = []
    for item in list_value(ctx.get("SOGoCalendarWeekdays")):
        day = WEEKDAYS.get(str(item).strip().upper())
        if day is None:
            ctx.warn(f"unknown day {item!r} ignored")
        elif day not in days:
            days.append(day)
    return {"SOGO_U_CALENDAR_DAYS_SHOWED": sorted(days)}


def _first_week(ctx: Any) -> Dict[str, Any]:
    """C13: January1 -> 1, First4DayWeek -> 4, FirstFullWeek -> 7."""
    value = str(ctx.get("SOGoFirstWeekOfYear")).strip()
    mapping = {"january1": 1, "first4dayweek": 4, "firstfullweek": 7}
    if value.lower() not in mapping:
        ctx.error(f"SOGoFirstWeekOfYear = {value!r} is unknown (January1, First4DayWeek, FirstFullWeek)")
        return {}
    return {"SOGO_U_CALENDAR_FIRST_WEEK_CONTAINS_DATE": mapping[value.lower()]}


def _default_reminder(ctx: Any) -> Dict[str, Any]:
    """C17: iCalendar duration before the start -> minutes; NONE -> null. Absent: SOGo 5 default NONE."""
    value = ctx.get("SOGoCalendarDefaultReminder")
    text = "NONE" if value is None else str(value).strip().upper()
    if text in ("NONE", ""):
        return {"SOGO_U_EVENT_DEFAULT_REMINDER": None}
    match = re.match(r"^-P(?:T(\d+)([MH])|(\d+)([DW]))$", text)
    if not match:
        ctx.warn(f"SOGoCalendarDefaultReminder = {value!r} is not a duration before the start: not migrated")
        return {}
    if match.group(1):
        number, unit = int(match.group(1)), match.group(2)
    else:
        number, unit = int(match.group(3)), match.group(4)
    return {"SOGO_U_EVENT_DEFAULT_REMINDER": number * {"M": 1, "H": 60, "D": 1440, "W": 10080}[unit]}


DEFAULT_REMINDER_RULE = Rule(
    targets=("SOGO_U_EVENT_DEFAULT_REMINDER",), fn=_default_reminder, when_absent=True, note="C17"
)


def _login_module(ctx: Any) -> Dict[str, Any]:
    """C6 (SOGoUserHomePage.m:79-89): case-sensitive, anything else falls back to Contacts."""
    value = ctx.get("SOGoLoginModule")
    if value in MODULE_NAMES:
        return {"SOGO_U_FIRST_MODULE": MODULE_NAMES[value]}
    ctx.warn(f"SOGoLoginModule = {value!r}: SOGo 5 fell back to Contacts, migrated as contact")
    return {"SOGO_U_FIRST_MODULE": "contact"}


def _attachment_position(ctx: Any) -> Dict[str, Any]:
    return {"SOGO_U_ATTACHMENT_POSITION": "above" if bool_value(ctx.get(ctx.key)) else "below"}  # C14


def _forwarding_format(ctx: Any) -> Dict[str, Any]:
    value = str(ctx.get("SOGoMailMessageForwarding")).strip().lower()
    if value == "inline":
        return {"SOGO_U_MAIL_FORWARDING_FORMAT": "inline"}
    if value == "attached":
        return {"SOGO_U_MAIL_FORWARDING_FORMAT": "attachment"}
    ctx.warn(f"SOGoMailMessageForwarding = {value!r} is unknown: not migrated")
    return {}


def _mark_read_delay(ctx: Any) -> Dict[str, Any]:
    number = int_value(ctx.get(ctx.key), ctx)
    if number is None:
        return {}
    if number < 0:
        ctx.warn("never marking mails as read does not exist in SOGo 6: mails are always marked as read")
        return {}
    return {"SOGO_U_MARK_READ_DELAY": number}


def _use_signature(ctx: Any) -> Dict[str, Any]:
    """Review F: each flag set to YES adds its value (SOGo 5 default YES each)."""
    result = []
    for key, name in (
        ("SOGoMailUseSignatureOnNew", "new"),
        ("SOGoMailUseSignatureOnReply", "reply"),
        ("SOGoMailUseSignatureOnForward", "forward"),
    ):
        value = ctx.get(key)
        if value is None or bool_value(value):
            result.append(name)
    return {"SOGO_U_USE_SIGNATURE": result}


USE_SIGNATURE_RULE = Rule(targets=("SOGO_U_USE_SIGNATURE",), fn=_use_signature, note="review F")


def _lower_choice(target: str) -> Callable[[Any], Dict[str, Any]]:
    def _fn(ctx: Any) -> Dict[str, Any]:
        value = str(ctx.get(ctx.key)).strip()
        choices = ctx.choices(target)
        for choice in choices:
            if str(choice).lower() == value.lower():
                return {target: choice}
        ctx.error(f"{ctx.key} = {value!r}: SOGo 6 accepts {', '.join(map(str, choices))}")
        return {}

    return _fn


def _timezone(ctx: Any) -> Dict[str, Any]:
    value = str(ctx.get("SOGoTimeZone")).strip()
    choices = ctx.choices("SOGO_U_TIMEZONE")
    if choices and value not in choices:
        ctx.warn(f"SOGoTimeZone = {value!r} is not in the SOGo 6 time zone list: not written (default UTC)")
        return {}
    return {"SOGO_U_TIMEZONE": value}


def _invitation_whitelist(ctx: Any) -> Dict[str, Any]:
    """C21: dict uid -> display name -> list of uids (dict order)."""
    value = ctx.get("PreventInvitationsWhitelist")
    if isinstance(value, dict):
        return {"SOGO_U_NO_INVITATION_WHITELIST": [str(k) for k in value]}
    return {"SOGO_U_NO_INVITATION_WHITELIST": [str(v) for v in list_value(value)]}


HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")
CUSTOM_CATEGORY_COLOR = "#6b7280"


def normalize_color(value: Any) -> Optional[str]:
    """#RRGGBB / #RGB -> lowercase #rrggbb; anything else -> None."""
    text = str(value).strip() if value is not None else ""
    if not HEX_COLOR_RE.match(text):
        return None
    text = text.lower()
    if len(text) == 4:
        text = "#" + "".join(c * 2 for c in text[1:])
    return text


def _builtin_categories(ctx: Any, target: str) -> Dict[str, Dict[str, Any]]:
    return {c["name"]: c for c in (ctx.default(target) or []) if c.get("is_default")}


def _calendar_categories(ctx: Any) -> Dict[str, Any]:
    """C18: built-in names -> CAL_<NAME> keys; colors from SOGoCalendarCategoriesColors (dict name -> color)."""
    names = ctx.get("SOGoCalendarCategories")
    colors = ctx.get("SOGoCalendarCategoriesColors")
    if names is None:
        if colors is not None:
            ctx.info(
                "SOGoCalendarCategoriesColors not migrated without SOGoCalendarCategories "
                "(SOGo 6 built-ins keep their colors)"
            )
        return {}
    colors = colors if isinstance(colors, dict) else {}
    builtins = _builtin_categories(ctx, "SOGO_U_CALENDAR_CATEGORIES")
    result, bad_colors = [], []
    for name in list_value(names):
        name = str(name)
        key = "CAL_" + name.upper().replace(" ", "_")
        builtin = builtins.get(key)
        color = normalize_color(colors.get(name))
        if color is None:
            if name in colors:
                bad_colors.append(name)
            color = builtin["color"] if builtin else CUSTOM_CATEGORY_COLOR
        if builtin:
            result.append({"name": key, "color": color, "is_default": True})
        else:
            result.append({"name": name, "color": color, "is_default": False})
    if bad_colors:
        ctx.info(f"invalid colors replaced by the default one: {', '.join(bad_colors)}")
    extra = [n for n in colors if n not in [str(x) for x in list_value(names)]]
    if extra:
        ctx.info(f"colors of categories not in the list ignored: {', '.join(map(str, extra))}")
    return {"SOGO_U_CALENDAR_CATEGORIES": result}


CALENDAR_CATEGORIES_RULE = Rule(targets=("SOGO_U_CALENDAR_CATEGORIES",), fn=_calendar_categories, note="C18")

SOGO5_LABELS = {
    "$label1": "Important",
    "$label2": "Work",
    "$label3": "Personal",
    "$label4": "To Do",
    "$label5": "Later",
}


def _mail_categories(ctx: Any) -> Dict[str, Any]:
    """C19: the name is the IMAP keyword; $label1-5 are built-ins; $forwarded / $mdnsent are IMAP flags."""
    value = ctx.get("SOGoMailLabelsColors")
    if not isinstance(value, dict):
        ctx.error("SOGoMailLabelsColors must be a dictionary")
        return {}
    builtins = _builtin_categories(ctx, "SOGO_U_MAIL_CATEGORIES")
    result, renamed, bad_colors = [], [], []
    for keyword, entry in value.items():
        if keyword in ("$forwarded", "$mdnsent"):
            continue
        entry = list_value(entry)
        label = str(entry[0]) if entry else ""
        builtin = builtins.get(keyword)
        color = normalize_color(entry[1]) if len(entry) > 1 else None
        if color is None:
            if len(entry) > 1:
                bad_colors.append(keyword)
            color = builtin["color"] if builtin else CUSTOM_CATEGORY_COLOR
        if builtin:
            if label and label != SOGO5_LABELS.get(keyword):
                renamed.append(f"{keyword} ({label})")
            result.append({"name": keyword, "color": color, "is_default": True, "label": ""})
        else:
            result.append({"name": keyword, "color": color, "is_default": False, "label": label})
    if renamed:
        ctx.info(f"display names of built-in labels dropped (the UI translates them): {', '.join(renamed)}")
    if bad_colors:
        ctx.info(f"invalid colors replaced by the default one: {', '.join(bad_colors)}")
    return {"SOGO_U_MAIL_CATEGORIES": result}


def _contact_categories(ctx: Any) -> Dict[str, Any]:
    """C20: built-ins -> CONTACT_<NAME> with their color; others -> #6b7280."""
    builtins = _builtin_categories(ctx, "SOGO_U_CONTACT_CATEGORIES")
    result, custom = [], []
    for name in list_value(ctx.get("SOGoContactsCategories")):
        name = str(name)
        key = "CONTACT_" + name.upper().replace(" ", "_")
        if key in builtins:
            result.append({"name": key, "color": builtins[key]["color"], "is_default": True})
        else:
            custom.append(name)
            result.append({"name": name, "color": CUSTOM_CATEGORY_COLOR, "is_default": False})
    if custom:
        ctx.info(f"custom categories get the color {CUSTOM_CATEGORY_COLOR}: {', '.join(custom)}")
    return {"SOGO_U_CONTACT_CATEGORIES": result}


def _sieve_filters(ctx: Any) -> Dict[str, Any]:
    """C25: SOGo 6 has no admin default filters."""
    names = []
    for item in list_value(ctx.get("SOGoSieveFilters")):
        if isinstance(item, dict):
            names.append(f"{item.get('name', '?')} ({'active' if bool_value(item.get('active')) else 'inactive'})")
    ctx.warn(
        f"default Sieve filters not migrated: {', '.join(names) or '(none)'}. Users who saved their own filters "
        "get them with the user-data migration; for a filter every user must have, use a global script on the "
        "Sieve server (Dovecot sieve_before / sieve_after); otherwise recreate it per user in SOGo 6"
    )
    ctx.set_category(MANUAL)
    return {}


###########################################################################################################
# Tables
###########################################################################################################

system_526: Dict[str, Any] = {
    # Authentication: now per domain (SOGO_D_AUTH_TYPE)
    "SOGoAuthenticationType": AUTH_RULE,
    "SOGoCASServiceURL": drop("CAS is not implemented in SOGo 6 yet", warn=True),
    "SOGoCASLogoutEnabled": drop("CAS is not implemented in SOGo 6 yet", warn=True),
    "SOGoSAML2CertificateLocation": todo("SAML2 is not implemented in SOGo 6 yet"),
    "SOGoSAML2IdpCertificateLocation": todo("SAML2 is not implemented in SOGo 6 yet"),
    "SOGoSAML2IdpMetadataLocation": todo("SAML2 is not implemented in SOGo 6 yet"),
    "SOGoSAML2IdpPublicKeyLocation": todo("SAML2 is not implemented in SOGo 6 yet"),
    "SOGoSAML2LoginAttribute": todo("SAML2 is not implemented in SOGo 6 yet"),
    "SOGoSAML2LogoutEnabled": todo("SAML2 is not implemented in SOGo 6 yet"),
    "SOGoSAML2LogoutURL": todo("SAML2 is not implemented in SOGo 6 yet"),
    "SOGoSAML2PrivateKeyLocation": todo("SAML2 is not implemented in SOGo 6 yet"),
    "OCSOpenIdURL": drop("SOGo 6 does not need this table"),
    "SOGoOpenIdConfigUrl": AUTH_RULE,
    "SOGoOpenIdClient": AUTH_RULE,
    "SOGoOpenIdClientSecret": AUTH_RULE,
    "SOGoOpenIdScope": AUTH_RULE,
    "SOGoOpenIdEmailParam": AUTH_RULE,
    "SOGoOpenIdEnableRefreshToken": AUTH_RULE,
    "SOGoOpenIdTokenCheckInterval": AUTH_RULE,
    "SOGoOpenIdLogoutEnabled": AUTH_RULE,
    "SOGoOpenIdSendDomainInfo": drop("not needed in SOGo 6"),
    "SOGoDAVAuthenticationType": drop(
        "not migrated: DAV authentication is configured in the SOGo 6 DAV server", warn=True
    ),  # D-ID-7
    "SOGoLoginSuffix": drop(
        "not migrated: to let users log in without their domain, set SOGO_S_LOGIN_DOMAINS with this single domain",
        warn=True,
    ),  # D-ID-6
    "SOGoTrustProxyAuthentication": todo(),
    "SOGoEncryptionKey": todo(),
    # Cache: memcached replaced by Redis
    "SOGoCacheCleanupInterval": drop("Redis entries expire by themselves"),
    "SOGoMemcachedHost": deploy("replaced by Redis: set SOGO_P_REDIS_URL"),
    # Calendar
    "SOGoCalendarEnableJitsiLink": "SOGO_D_JITSI_LINK_ENABLED",  # SOGo 5 default NO, SOGo 6 true
    # DAV
    "SOGoAddressBookDAVAccessEnabled": "SOGO_D_CARDAV_ENABLED",
    "SOGoCalendarDAVAccessEnabled": "SOGO_D_CALDAV_ENABLED",
    "SOGoSupportedLanguages": drop("SOGo 6 offers every language"),
    "WOLogFile": deploy("none: the SOGo 6 log path is SOGO_LOG_PATH"),
    # Login
    "SOGoMaximumFailedLoginCount": FAILED_LOGIN_RULE,
    "SOGoMaximumFailedLoginInterval": FAILED_LOGIN_RULE,
    "SOGoFailedLoginBlockInterval": FAILED_LOGIN_RULE,
    "SOGoForbidUnknownDomainsAuth": "SOGO_S_REJECT_UNKNOWN_DOMAIN",
    "SOGoDomainAllowed": "SOGO_S_KNOWN_DOMAIN",
    # Multi-domain (LOGIN_IDENTITY)
    "SOGoEnableDomainBasedUID": drop(
        "SOGo 6 identity is US_FIELD_UID, unique across all user sources (D-ID-2); "
        "identities are renamed by the data migration"
    ),
    "SOGoLoginDomains": Rule(
        targets=("SOGO_S_LOGIN_DOMAINS",), fn=_login_domains, note="domain ids mapped to SOGo 6 domain names (D-ID-3)"
    ),
    "SOGoDomainsVisibility": drop(
        "visibility now follows US_UNIT_FIELD / US_DOMAIN_PARTITION: read the user sources documentation", warn=True
    ),
    # Mail submission limits
    "SOGoMaximumMessageSubmissionCount": "SOGO_D_MAIL_MAX_SUBMISSION",
    "SOGoMaximumRecipientCount": "SOGO_D_MAIL_MAX_RECIPIENT",
    "SOGoMaximumSubmissionInterval": "SOGO_D_MAIL_MAX_SUBMISSION_INTERVAL",
    "SOGoMessageSubmissionBlockInterval": "SOGO_D_MAIL_MAX_SUBMISSION_BLOCK_INTERVAL",
    "SOGoEnableMailCleaning": "SOGO_D_MAIL_PURGE_ALLOW",  # SOGo 5 default NO, SOGo 6 true
    "SOGoEnableEMailAlarms": "SOGO_D_REMINDER_ALLOW_MAIL",  # SOGo 5 default NO, SOGo 6 true
    # D2: system in SOGo 5, default of the user key in SOGo 6
    "SOGoDisableOrganizerEventCheck": "SOGO_U_DAV_FORCE_SYNC_FROM_CLIENT",
    "WOSendMail": "SOGO_S_SENDMAIL",
    "SOGoZipPath": drop("SOGo 6 builds zip files itself"),
    # Password recovery (C22, D11)
    "SOGoPasswordRecoveryEnabled": PASSWORD_RECOVERY_RULE,
    "SOGoPasswordRecoveryDomains": PASSWORD_RECOVERY_RULE,
    "SOGoJWTSecret": drop("SOGo 6 signs its own tokens"),
    "SOGoPasswordRecoveryBaseURLs": todo("missing in SOGo 6, to add later"),
    "SOGoMaximumFailedPasswordRecoveryCount": todo("missing in SOGo 6 (only SOGO_D_PWD_RECOVERY_DELAY), to add later"),
    "SOGoMaximumFailedTotpCount": todo("missing in SOGo 6, to add later"),
    # Process / web server: gunicorn, container, reverse proxy (section 8.3)
    "SxVMemLimit": deploy("container memory limit"),
    "WOPidFile": deploy("none (gunicorn)"),
    "WOWorkersCount": deploy("gunicorn workers"),
    "WOListenQueueSize": deploy("gunicorn backlog"),
    "WOMaxUploadSize": deploy("Flask MAX_CONTENT_LENGTH, reverse proxy body size"),
    "SOGoMaximumMessageSizeLimit": deploy("Flask MAX_CONTENT_LENGTH, reverse proxy body size"),
    "WOPort": deploy("gunicorn bind"),
    "WOWatchDogRequestTimeout": deploy("gunicorn timeout (the SOGo 5 value is in minutes)"),
    "WOUseWatchDog": deploy("gunicorn restarts its workers"),
    "WOHttpAllowHost": deploy("reverse proxy / firewall"),
    "WOHttpAdaptorReceiveTimeout": deploy("gunicorn timeout"),
    "WOHttpAdaptorSendTimeout": deploy("gunicorn timeout"),
    "WOApplicationRedirectURL": deploy("reverse proxy redirect"),
    "PGMaxOpenConnectionCount": deploy("database pool size"),
    "MySQL4MaxOpenConnectionCount": deploy("database pool size"),
    "MySQL4Encoding": deploy("SOGO_P_DB_ENC (asked with the database settings)"),
    "MySQL4SSLEnabled": deploy("SOGO_P_DB_SSL (asked with the database settings)"),
    "MySQL4SSLCaPath": deploy("SOGO_P_DB_CA_PATH (asked with the database settings)"),
    "MySQL4SSLCertPath": deploy("client certificates are not supported by SOGo 6"),
    "MySQL4SSLKeyPath": deploy("client certificates are not supported by SOGo 6"),
    "NGImap4ConnectionAlwaysSelect": deploy("SOPE framework setting, no SOGo 6 equivalent"),
    # Secrets
    "SOGoSecretType": deploy("not migrated; SOGo 6 secrets are in process.conf / environment"),
    "SOGoSecretValue": deploy("not migrated; keep the value, the data migration needs it to decrypt SOGo 5 data"),
    # API rate limits
    "SOGoMaximumRequestCount": "SOGO_D_API_MAX_REQUEST",
    "SOGoMaximumRequestInterval": "SOGO_D_API_MAX_REQUEST_INTERVAL",
    "SOGoRequestBlockInterval": "SOGO_D_API_MAX_REQUEST_BLOCK_INTERVAL",
    "SOGoXSRFValidationEnabled": drop("SOGo 6 is an API server with token authentication"),
    "SOGoURLEncryptionEnabled": drop("SOGo 6 does not hide the mail in its URLs"),
    "SOGoURLEncryptionPassphrase": drop("SOGo 6 does not hide the mail in its URLs"),
    "SOGoPageTitle": drop("UI setting"),
    "SOGoHelpURL": todo(),
    "SOGoFaviconRelativeURL": drop("UI setting"),
    "SOGoContentSecurityPolicy": drop("set by the frontend / reverse proxy"),
    # Network timeouts (SOPE, read globally)
    "NGImap4ConnectionTimeout": Rule(
        targets=("SOGO_D_IMAP_TIMEOUT",),
        fn=_timeout("SOGO_D_IMAP_TIMEOUT"),
        note="Sieve will take this value too once SOGO_D_SIEVE_TIMEOUT exists",
    ),
    "NGSmtpConnectionTimeout": Rule(targets=("SOGO_D_SMTP_TIMEOUT",), fn=_timeout("SOGO_D_SMTP_TIMEOUT")),
    # SOGo 5 tables (kept for the data migration, not for process.conf: SOGo 6 may use another database)
    "SOGoProfileURL": drop("SOGo 6 has its own tables; the database settings are asked (process.conf)"),
    "OCSFolderInfoURL": drop("SOGo 6 has its own tables"),
    "OCSSessionsFolderURL": drop("SOGo 6 has its own tables"),
    "OCSEMailAlarmsFolderURL": drop("SOGo 6 has its own tables"),
    "OCSAdminURL": drop("SOGo 6 has its own tables"),
    "OCSCacheFolderURL": drop("SOGo 6 has its own tables"),
    "OCSStoreURL": drop("SOGo 6 has its own tables"),
    "OCSAclURL": drop("SOGo 6 has its own tables"),
    # ActiveSync: handled with EAS later
    "SOGoEASDebugEnabled": debug(),
    "SOGoEASDisableUI": drop("ActiveSync settings come with EAS later"),
    "SOGoEASSearchInBody": drop("ActiveSync settings come with EAS later"),
    "SOGoInternalSyncInterval": drop("ActiveSync settings come with EAS later"),
    "SOGoMaximumPingInterval": drop("ActiveSync settings come with EAS later"),
    "SOGoMaximumSyncInterval": drop("ActiveSync settings come with EAS later"),
    "SOGoMaximumSyncResponseSize": drop("ActiveSync settings come with EAS later"),
    "SOGoMaximumSyncWindowSize": drop("ActiveSync settings come with EAS later"),
    "SOGoMaximumPictureSize": drop("ActiveSync settings come with EAS later"),
    # Read by the SOGo 5 code, undocumented
    "SOGoWebAccessEnabled": drop("not needed in SOGo 6"),
    "NGImap4ConnectionStringSeparator": drop("SOGo 6 reads the namespace from the IMAP server"),
    "NGImap4PoolingCleanupInterval": drop("SOGo 6 does not pool IMAP connections"),
    "SOGoSLAPDSocketPath": drop("sogo-slapd-sockd tool not in SOGo 6"),
    "SOGoCrashOnSessionCreate": debug(),
    "SOGoDebugRequests": debug(),
    "SOGoDebugLeaks": debug(),
    "SOGoRememberLastModule": drop("not migrated: users choose their first module again"),
}

domain_526: Dict[str, Any] = {
    # Admin
    "SOGoSuperUsernames": Rule(
        fn=_warn_list(
            "super users not migrated ({values}): the SOGo 6 admin model is different and not implemented yet"
        ),
        category=MANUAL,
    ),
    "SOGoPasswordChangeEnabled": "SOGO_D_PWD_CHANGE_ENABLED",
    "SOGoUIAdditionalJSFiles": Rule(
        fn=_warn_list("custom UI scripts are not supported by SOGo 6 yet: {values}"), category=MANUAL
    ),
    "SOGoUIxAdditionalPreferences": drop("dead in SOGo 5 (no code reads it)"),
    # Mail
    "SOGoSubscriptionFolderFormat": drop("subscribed folder names are not customizable in SOGo 6"),
    "SOGoMailJunkSettings": Rule(
        targets=("SOGO_D_MAIL_JUNK_SETTINGS", "SOGO_D_MAIL_JUNK_MAIL_SPAM", "SOGO_D_MAIL_JUNK_MAIL_HAM"),
        fn=_junk_settings,
        note="C9",
    ),
    "SOGoMailKeepDraftsAfterSend": todo(),
    "SOGoMailAuxiliaryUserAccountsReadOnly": drop("handled later"),
    "mailJunkIcon": drop("UI cosmetics"),
    "SOGoMailAttachTextDocumentsInline": drop("not needed in SOGo 6"),
    # Calendar
    "SOGoAppointmentSendEMailNotifications": Rule(
        fn=_appointment_notifications, category=DROPPED, note="SOGo 6 always sends invitation emails"
    ),
    "SOGoCalendarDefaultRoles": drop("default share roles are chosen in the SOGo 6 share dialog"),
    "SOGoCalendarJitsiBaseUrl": JITSI_RULE,
    "SOGoCalendarJitsiRoomPrefix": JITSI_RULE,
    "SOGoHideSystemEMail": drop("SOGo 6 has no system email built from the uid"),
    "SOGoiPhoneForceAllDayTransparency": drop("old iPhone workaround"),
    "SOGoNotifyOnPersonalModifications": drop("set by each user on the calendar"),
    "SOGoNotifyOnExternalModifications": drop("set by each user on the calendar"),
    "SOGoFreeBusyDefaultInterval": drop("the SOGo 6 UI decides the free/busy span"),
    "SOGoDAVCalendarStartTimeLimit": "SOGO_D_CALDAV_START_TIME",
    # Contacts
    "SOGoContactsDefaultRoles": drop("default share roles are chosen in the SOGo 6 share dialog"),
    # Folders
    "SOGoACLsSendEMailNotifications": todo(),
    "SOGoDisableExport": Rule(
        targets=("SOGO_D_FOLDER_DISABLE_EXPORT",),
        fn=_module_list("SOGO_D_FOLDER_DISABLE_EXPORT"),
        when_absent=True,
        note="C2",
    ),
    "SOGoDisableSharing": Rule(
        targets=("SOGO_D_FOLDER_DISABLE_SHARING",),
        fn=_module_list("SOGO_D_FOLDER_DISABLE_SHARING"),
        when_absent=True,
        note="C2",
    ),
    "SOGoDisableSharingAnyAuthUser": Rule(
        targets=("SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH",),
        fn=_module_list("SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH"),
        when_absent=True,
        note="C2",
    ),
    "SOGoEnablePublicAccess": Rule(
        targets=("SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE", "SOGO_D_CARDAV_PUBLIC_ACCESS_ENABLE"),
        fn=_public_access,
        note="D9",
    ),
    "SOGoFoldersSendEMailNotifications": Rule(
        targets=("SOGO_U_CALENDAR_CREATION_NOTIF", "SOGO_U_ADDRESSBOOK_CREATION_NOTIF"),
        fn=_creation_notif,
        when_absent=True,
        note="D8",
    ),
    "SOGoSearchMinimumWordLength": Rule(targets=("SOGO_D_AUTOCOMPLETION_MIN_LEN",), fn=_autocompletion_min, note="C3"),
    # Identities
    "SOGoCreateIdentitiesDisabled": Rule(
        targets=("SOGO_D_IDENTITIES_ENABLED",), fn=_identities, when_absent=True, note="C1"
    ),
    "SOGoMailCustomFromEnabled": "SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED",
    # Mail editor
    "SOGoForceRawHtmlSignature": drop("the SOGo 6 editor keeps the HTML signature"),
    # Mailing
    "SOGoMailDomain": drop(
        "SOGo 6 has no system email built from the uid: users need a mail in their user source"
    ),  # G1; still read to suggest a domain name
    "SOGoMailDisableXForward": drop("SOGo 6 does not add an X-Forward header"),
    "SOGoForceExternalLoginWithEmail": Rule(
        targets=("US_MAIL_SERVER_LOGIN", "US_MAIL_FILTERING_LOGIN", "US_MAIL_OUTGOING_LOGIN"),
        note="applied to the user sources (D17)",
    ),
    "SOGoSoftQuotaRatio": Rule(targets=("SOGO_D_SOFT_EMAIL_QUOTA",), fn=_soft_quota, note="C4"),
    "SOGoMailUseOutlookStyleReplies": drop("dead in SOGo 5 (no code reads it)"),
    "SOGoMailListViewColumnsOrder": drop("dead in SOGo 5 (no code reads it)"),
    "SOGoMailCertificateEnabled": drop("S/MIME is always allowed in SOGo 6"),
    # Password
    "SOGoPasswordRecoveryFrom": "SOGO_D_SMTP_MASTER_FROM",
    # User sources: the USER_SOURCE block (see convert_user_source)
    "SOGoUserSources": Rule(targets=("USER_SOURCE",), note="see the user sources"),
    # Read by the LDAP sources: SOGo 6 stores them per source (review I.4)
    "SOGoLDAPContactInfoAttribute": Rule(
        targets=("US_EXTRA_CONTACT_INFO",), note="copied into the user sources of this scope that do not set it"
    ),
    "SOGoLDAPQueryTimeout": Rule(
        targets=("US_LDAP_QUERY_TIMEOUT",), note="copied into the user sources of this scope that do not set it"
    ),
    "SOGoLDAPQueryLimit": drop("SOGo 6 paginates the results"),
    "SOGoLDAPGroupExpansionEnabled": drop("SOGo 6 always expands groups"),
    # Outgoing server
    "SOGoMailingMechanism": "SOGO_D_MAIL_OUTGOING_TYPE",
    "SOGoSMTPServer": SMTP_RULE,
    "SOGoSMTPAuthenticationType": Rule(targets=("SOGO_D_SMTP_AUTH_MECH",), fn=_smtp_auth, note="C6"),
    "SOGoSMTPMasterUserEnabled": "SOGO_D_SMTP_MASTER_ENABLED",
    "SOGoSMTPMasterUserUsername": "SOGO_D_SMTP_MASTER_LOGIN",
    "SOGoSMTPMasterUserPassword": "SOGO_D_SMTP_MASTER_PWD",
    # Incoming server
    "NGImap4AuthMechanism": Rule(
        targets=("SOGO_D_IMAP_AUTH_MECH", "SOGO_D_SIEVE_AUTH_MECH"), fn=_imap_auth, when_absent=True, note="C8"
    ),
    "SOGoIMAPCASServiceName": drop("CAS is not implemented in SOGo 6 yet"),
    "SOGoIMAPServer": IMAP_RULE,
    "SOGoSieveServer": SIEVE_RULE,
    "SOGoSieveFolderEncoding": Rule(targets=("SOGO_D_SIEVE_FOLDER_ENCODING",), fn=_sieve_folder_encoding, note="C6"),
    "SOGoIMAPAclStyle": drop("SOGo 6 uses RFC 4314 ACLs"),
    "SOGoIMAPAclConformsToIMAPExt": drop("SOGo 6 reads the server capabilities"),
    "SOGoMailSpoolPath": drop("SOGo 6 stores drafts in its database"),
    "NGMimeBuildMimeTempDirectory": drop("SOGo 6 builds messages in memory"),
    "NGImap4DisableIMAP4Pooling": drop("SOGo 6 does not pool IMAP connections"),
    "NGImap4ConnectionGroupIdPrefix": "SOGO_D_IMAP_GROUP_PREFIX",  # G3
    # Webmail
    "SOGoExternalAvatarsEnabled": "SOGO_D_ALLOW_EXT_AVATAR",
    "SOGoRefreshViewIntervals": drop("not needed in SOGo 6"),  # J
    # Sieve
    "SOGoSieveScriptsEnabled": FILTERING_RULE,
    "SOGoVacationEnabled": FILTERING_RULE,
    "SOGoForwardEnabled": FILTERING_RULE,
    "SOGoNotificationEnabled": FILTERING_RULE,
    "SOGoSieveScriptHeaderTemplateFile": Rule(
        targets=("SOGO_D_SIEVE_HEADER",), fn=_sieve_template("SOGO_D_SIEVE_HEADER"), note="C10"
    ),
    "SOGoSieveScriptFooterTemplateFile": Rule(
        targets=("SOGO_D_SIEVE_FOOTER",), fn=_sieve_template("SOGO_D_SIEVE_FOOTER"), note="C10"
    ),
    "SOGoVacationPeriodEnabled": drop("every Sieve server has the date extension now"),
    "SOGoVacationDefaultSubject": "SOGO_D_VACATION_TEMPLATE_SUBJECT",
    "SOGoVacationHeaderTemplateFile": VACATION_TEMPLATE_RULE,
    "SOGoVacationFooterTemplateFile": VACATION_TEMPLATE_RULE,
    "SOGoVacationAllowZeroDays": "SOGO_D_VACATION_ALLOW_RESPONSE_ALWAYS",
    "SOGoForwardConstraints": FORWARD_CONSTRAINTS_RULE,
    "SOGoForwardConstraintsDomains": FORWARD_CONSTRAINTS_RULE,
}

users_default_526: Dict[str, Any] = {
    # General
    "SOGoLanguage": "SOGO_U_LANGUAGE",
    "SOGoTimeZone": Rule(targets=("SOGO_U_TIMEZONE",), fn=_timezone, note="D13"),
    "SOGoTimeFormat": drop("display choice: SOGo 6 offers a short list, users pick again"),  # C12
    "SOGoLongDateFormat": drop("display choice: SOGo 6 offers a short list, users pick again"),
    "SOGoShortDateFormat": drop("display choice: SOGo 6 offers a short list, users pick again"),
    "SOGoDayStartTime": Rule(targets=("SOGO_U_WORKDAY_START_TIME",), fn=_hour("SOGO_U_WORKDAY_START_TIME"), note="C11"),
    "SOGoDayEndTime": Rule(targets=("SOGO_U_WORKDAY_END_TIME",), fn=_hour("SOGO_U_WORKDAY_END_TIME"), note="C11"),
    "SOGoBusyOffHours": "SOGO_U_BUSY_OFF_HOURS",
    # Password recovery: per-user data (C22, D15), handled by the user-data migration
    "SOGoPasswordRecoveryMode": drop("per-user choice, migrated with the user data", warn=True),
    "SOGoPasswordRecoveryQuestion": drop("per-user data, migrated with the user data", warn=True),
    "SOGoPasswordRecoveryQuestionAnswer": drop("per-user data, migrated with the user data", warn=True),
    "SOGoPasswordRecoverySecondaryEmail": drop("per-user data, migrated with the user data", warn=True),
    # Mail folder names: admin defaults -> domain keys (D16)
    "SOGoDraftsFolderName": "SOGO_D_MAIL_DRAFT",
    "SOGoSentFolderName": "SOGO_D_MAIL_SENT",
    "SOGoTrashFolderName": "SOGO_D_MAIL_TRASH",
    "SOGoJunkFolderName": "SOGO_D_MAIL_JUNK",
    "SOGoTemplatesFolderName": "SOGO_D_MAIL_TEMPLATE",
    # Mail
    "SOGoMailShowSubscribedFoldersOnly": "SOGO_U_ALLOW_MAILFOLDER_SUBSCRIBE",  # D6
    "SOGoMailSynchronizeOnlyDefaultFolders": drop("ActiveSync setting, comes with EAS later"),
    "SOGoMailFetchAllUnseenCountFolders": "SOGO_U_SHOW_ALL_UNSEEN_COUNT",
    "SOGoMailAuxiliaryUserAccountsEnabled": "SOGO_D_ALLOW_EXT_MAIL_ACCOUNT",
    "SOGoMailMessageForwarding": Rule(targets=("SOGO_U_MAIL_FORWARDING_FORMAT",), fn=_forwarding_format, note="C14"),
    "SOGoMailDisplayFullEmail": drop("the SOGo 6 UI shows the address in a tooltip"),
    "SOGoMailDisplayRemoteInlineImages": drop("remote images are always blocked first in SOGo 6"),
    "SOGoMailHideInlineAttachments": "SOGO_U_HIDE_INLINE_ATTACHMENT",
    "SOGoMailCustomFullName": drop("dead in SOGo 5 (no code reads it)"),
    "SOGoMailCustomEmail": drop("dead in SOGo 5 (no code reads it)"),
    "SOGoMailReplyTo": drop("dead in SOGo 5 (no code reads it)"),
    "SOGoMailReplyPlacement": Rule(targets=("SOGO_U_REPLY_POSITION",), fn=_lower_choice("SOGO_U_REPLY_POSITION")),
    "SOGoMailSignaturePlacement": Rule(
        targets=("SOGO_U_SIGNATURE_POSITION",), fn=_lower_choice("SOGO_U_SIGNATURE_POSITION")
    ),
    "SOGoMailUseSignatureOnNew": USE_SIGNATURE_RULE,
    "SOGoMailUseSignatureOnReply": USE_SIGNATURE_RULE,
    "SOGoMailUseSignatureOnForward": USE_SIGNATURE_RULE,
    "SOGoMailComposeMessageType": Rule(
        targets=("SOGO_U_COMPOSE_MAIL_TYPE_DEFAULT",), fn=_lower_choice("SOGO_U_COMPOSE_MAIL_TYPE_DEFAULT")
    ),
    "SOGoMailComposeWindow": Rule(
        targets=("SOGO_U_COMPOSE_MAIL_WINDOW",), fn=_lower_choice("SOGO_U_COMPOSE_MAIL_WINDOW")
    ),
    "SOGoMailComposeFontSize": drop("not applied by SOGo 6"),
    "SOGoMailSortByThreads": "SOGO_U_SORT_BY_THREAD",
    "SOGoMailDisplayAttachmentAbove": Rule(
        targets=("SOGO_U_ATTACHMENT_POSITION",), fn=_attachment_position, note="C14"
    ),
    "SOGoMailAutoMarkAsReadDelay": Rule(targets=("SOGO_U_MARK_READ_DELAY",), fn=_mark_read_delay, note="C15"),
    "SOGoMailAutoSave": drop(
        "not migrated: SOGo 6 autosaves drafts every SOGO_D_MAIL_DRAFT_AUTOSAVE seconds (domain setting)", warn=True
    ),  # C16
    "SOGoMailReceiptAllow": drop("user preference, migrated with the user data"),  # D7
    "SOGoMailReceiptNonRecipientAction": drop("user preference, migrated with the user data"),
    "SOGoMailReceiptOutsideDomainAction": drop("user preference, migrated with the user data"),
    "SOGoMailReceiptAnyAction": drop("user preference, migrated with the user data"),
    "SOGoMailLabelsColors": Rule(targets=("SOGO_U_MAIL_CATEGORIES",), fn=_mail_categories, note="C19"),
    # Accounts and identities: user data
    "AuxiliaryMailAccounts": drop("user data, migrated with the user data"),
    "SOGoMailIdentities": drop("user data, migrated with the user data"),
    "SOGoMailCertificate": drop("user data, migrated with the user data"),
    "SOGoMailCertificateAlwaysSign": drop("user data, migrated with the user data"),
    "SOGoMailCertificateAlwaysEncrypt": drop("user data, migrated with the user data"),
    "SOGoMailForceDefaultIdentity": drop("user data, migrated with the user data"),
    "SOGoMailSignature": drop("old user-profile key, user data"),
    # Web
    "SOGoLoginModule": Rule(targets=("SOGO_U_FIRST_MODULE",), fn=_login_module, note="C6"),
    "SOGoGravatarEnabled": "SOGO_U_EXT_AVATAR_ENABLED",  # D14
    "SOGoAlternateAvatar": drop("Gravatar fallback style not in SOGo 6"),
    "SOGoRefreshViewCheck": Rule(targets=("SOGO_U_REFRESH_MAIL_VIEW",), fn=_refresh_view, note="C11"),
    "SOGoDesktopNotifications": "SOGO_U_BROWSER_NOTIF",
    "SOGoAnimationMode": drop("not relevant for SOGo 6"),
    "SOGoUIxLastModule": drop("old user-profile key, user data"),
    # MFA
    "SOGoTOTPEnabled": drop("users set up TOTP again in SOGo 6"),
    # Calendar
    "SOGoDefaultCalendar": drop("SOGo 5 mode vs SOGo 6 calendar id: users pick their default calendar again"),
    "SOGoFirstDayOfWeek": "SOGO_U_CALENDAR_VIEW_FIRST_DAY",
    "SOGoFirstWeekOfYear": Rule(targets=("SOGO_U_CALENDAR_FIRST_WEEK_CONTAINS_DATE",), fn=_first_week, note="C13"),
    "SOGoCalendarWeekdays": Rule(targets=("SOGO_U_CALENDAR_DAYS_SHOWED",), fn=_weekdays, note="C11"),
    "SOGoCalendarShouldDisplayWeekend": drop("deprecated in SOGo 5 already"),
    "SOGoCalendarCategories": CALENDAR_CATEGORIES_RULE,
    "SOGoCalendarCategoriesColors": CALENDAR_CATEGORIES_RULE,
    "SOGoCalendarEventsDefaultClassification": Rule(
        targets=("SOGO_U_EVENT_DEFAULT_CLASS",), fn=_lower_choice("SOGO_U_EVENT_DEFAULT_CLASS")
    ),
    "SOGoCalendarTasksDefaultClassification": Rule(
        targets=("SOGO_U_TASK_DEFAULT_CLASS",), fn=_lower_choice("SOGO_U_TASK_DEFAULT_CLASS")
    ),
    "SOGoCalendarDefaultReminder": DEFAULT_REMINDER_RULE,
    "PreventInvitations": "SOGO_U_NO_INVITATION",
    "PreventInvitationsWhitelist": Rule(
        targets=("SOGO_U_NO_INVITATION_WHITELIST",), fn=_invitation_whitelist, note="C21"
    ),
    "InvitationNotificationsOnCalDavDisabled": "SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV",
    "SOGoReminderEnabled": drop("old UI reminder preference"),
    "SOGoReminderTime": drop("old UI reminder preference"),
    "SOGoRemindWithASound": drop("old UI reminder preference"),
    # Contacts
    "SOGoMailAddOutgoingAddresses": "SOGO_U_COLLECT_UNKNWON_ADDRESSES",
    "SOGoSelectedAddressBook": drop("user preference, migrated with the user data"),  # D5
    "SOGoContactsCategories": Rule(targets=("SOGO_U_CONTACT_CATEGORIES",), fn=_contact_categories, note="C20"),
    # Sieve
    "SOGoSieveFilters": Rule(fn=_sieve_filters, category=MANUAL, note="C25"),
    "Vacation": drop("user data, migrated with the user data"),
    "Forward": drop("user data, migrated with the user data"),
    "Notification": drop("user data, migrated with the user data"),
}

# Values SOGo 5 uses when a key with a direct mapping is absent (SOGoDefaults.plist, *Defaults.m getters).
# Only listed when the converted value can differ from the SOGo 6 default (section 7).
SOGO5_DEFAULTS: Dict[str, Any] = {
    "SOGoCalendarEnableJitsiLink": "NO",
    "SOGoEnableMailCleaning": "NO",
    "SOGoEnableEMailAlarms": "NO",
    "SOGoAddressBookDAVAccessEnabled": "YES",
    "SOGoCalendarDAVAccessEnabled": "YES",
    "SOGoExternalAvatarsEnabled": "YES",
    "SOGoMailingMechanism": "smtp",
    "SOGoGravatarEnabled": "NO",
    "SOGoDraftsFolderName": "Drafts",
    "SOGoSentFolderName": "Sent",
    "SOGoTrashFolderName": "Trash",
    "SOGoJunkFolderName": "Junk",
    "SOGoTemplatesFolderName": "Templates",
    "SOGoDayStartTime": "8",
    "SOGoDayEndTime": "18",
    "SOGoMailAuxiliaryUserAccountsEnabled": "NO",
    "SOGoPasswordChangeEnabled": "NO",
}

# Legacy names SOGo 5 still renames on load (review I.3): old -> current
LEGACY_NAMES: Dict[str, str] = {
    "AgenorProfileURL": "SOGoProfileURL",
    "SOGoServerTimeZone": "SOGoTimeZone",
    "SOGoFallbackIMAP4Server": "SOGoIMAPServer",
    "SOGoDefaultMailDomain": "SOGoMailDomain",
    "LDAPContactInfoAttribute": "SOGoLDAPContactInfoAttribute",
    "SOGoLDAPSources": "SOGoUserSources",
    "SOGoNoDraftDeleteAfterSend": "SOGoMailKeepDraftsAfterSend",
    "SOGoShowTextAttachmentsInline": "SOGoMailAttachTextDocumentsInline",
    "SOGoUIxDefaultModule": "SOGoLoginModule",
    "SOGoDefaultModule": "SOGoLoginModule",
    "SOGoDefaultLanguage": "SOGoLanguage",
    "Language": "SOGoLanguage",
    "TimeFormat": "SOGoTimeFormat",
    "ShortDateFormat": "SOGoShortDateFormat",
    "LongDateFormat": "SOGoLongDateFormat",
    "DayStartTime": "SOGoDayStartTime",
    "DayEndTime": "SOGoDayEndTime",
    "WeekStartDay": "SOGoFirstDayOfWeek",
    "FirstWeek": "SOGoFirstWeekOfYear",
    "ComposeMessagesType": "SOGoMailComposeMessageType",
    "MessageForwarding": "SOGoMailMessageForwarding",
    "SignaturePlacement": "SOGoMailSignaturePlacement",
    "ReplyPlacement": "SOGoMailReplyPlacement",
    "SelectedAddressBook": "SOGoSelectedAddressBook",
    "RefreshViewCheck": "SOGoRefreshViewCheck",
    "TimeZone": "SOGoTimeZone",
    "SOGoShouldDisplayWeekend": "SOGoCalendarShouldDisplayWeekend",
    "showSubscribedFoldersOnly": "SOGoMailShowSubscribedFoldersOnly",
    "SOGoGoogleAuthenticatorEnabled": "SOGoTOTPEnabled",
    "ReminderEnabled": "SOGoReminderEnabled",
    "ReminderTime": "SOGoReminderTime",
    "RemindWithASound": "SOGoRemindWithASound",
    "SOGoForceIMAPLoginWithEmail": "SOGoForceExternalLoginWithEmail",
}

# Debug keys by name pattern (review I.5)
DEBUG_PATTERNS = (
    re.compile(r".*DebugEnabled$"),
    re.compile(r".*LogEnabled$"),
    re.compile(r"^WODebug"),
    re.compile(r"^WOProfile"),
    re.compile(r"^WOLog"),
    re.compile(r"^NGLogDefaultLogLevel$"),
    re.compile(r"^SoDebug"),
)
# Any other key with these prefixes is a SOPE framework setting
SOPE_PREFIXES = ("WO", "Sx", "NG", "GCS", "PG", "MySQL4", "LDAP", "So")


###########################################################################################################
# User sources (spec section 6.5)
###########################################################################################################

# Keys of a SOGoUserSources entry. A string is a direct copy (type from the SOGo 6 schema); None: handled
# by convert_user_source; drop(): not migrated.
user_source_256: Dict[str, Any] = {
    "type": None,
    "id": None,
    "displayName": None,
    "canAuthenticate": None,
    "isAddressBook": None,
    "listRequiresDot": None,
    "MailFieldNames": None,
    "SearchFieldNames": "US_SEARCH_FIELD",
    "IMAPHostFieldName": "US_IMAP_HOST_FIELDNAME",
    "IMAPLoginFieldName": None,
    "SieveHostFieldName": "US_SIEVE_HOST_FIELDNAME",
    "userPasswordAlgorithm": None,
    "keyPath": None,
    "globalAddressBookFirstEntriesCount": drop("SOGo 6 paginates the results"),
    "disableSubgroups": drop("SOGo 5 workaround not needed in SOGo 6"),
    "ModulesConstraints": None,
    "mapping": None,
    "KindFieldName": "US_FIELD_KIND",
    "MultipleBookingsFieldName": "US_RESOURCE_MULTIBOOKING",
    # LDAP
    "hostname": None,
    "port": None,
    "encryption": None,
    "passwordPolicy": "US_LDAP_PWD_POLICY",
    "updateSambaNTLMPasswords": "US_LDAP_PWD_UPDATE_SAMBA",
    "CNFieldName": None,
    "IDFieldName": None,
    "UIDFieldName": None,
    "baseDN": "US_LDAP_BASE_DN",
    "filter": None,
    "scope": None,
    "bindDN": "US_LDAP_BIND_DN",
    "bindPassword": "US_LDAP_BIND_DN_PWD",
    "bindAsCurrentUser": "US_LDAP_BIND_AS_USER",
    "bindFields": "US_LDAP_BIND_FIELD",
    "lookupFields": "US_LDAP_ATTR_FIELD",
    "GroupObjectClasses": "US_LDAP_GROUP_CLASS",
    "SOGoLDAPQueryTimeout": "US_LDAP_QUERY_TIMEOUT",
    "SOGoLDAPGroupExpansionEnabled": drop("SOGo 6 always expands groups"),
    "modifiers": drop("users are not edited from SOGo 6: use the directory tools"),
    "objectClasses": drop("users are not edited from SOGo 6: use the directory tools"),
    "abOU": drop("address books are stored in the SOGo 6 database"),
    "MSExchangeHostname": drop("Exchange free/busy proxy not in SOGo 6"),
    "SOGoLDAPContactInfoAttribute": "US_EXTRA_CONTACT_INFO",
    "SOGoLDAPQueryLimit": drop("SOGo 6 paginates the results"),
    # SQL
    "viewURL": None,
    "userPasswordPolicy": None,
    "prependPasswordScheme": "US_DB_PREPEND_PWD_SCHEME",
    "authenticationFilter": None,
    "LoginFieldNames": None,
    "DomainFieldName": None,
}

# Domain-level SOGo 5 keys that SOGo 6 stores per source (review I.4): copied into the sources that do not set them
SOURCE_SCOPE_KEYS = (
    "SOGoLDAPContactInfoAttribute",
    "SOGoLDAPQueryTimeout",
    "SOGoLDAPQueryLimit",
    "SOGoLDAPGroupExpansionEnabled",
)

# C6 password algorithms: SOGo 5 scheme -> (SOGo 6 value without suffix, SOGo 5 default encoding is hex)
PWD_SCHEMES: Dict[str, Tuple[str, bool]] = {
    "plain": ("plain", False),
    "none": ("plain", False),
    "cleartext": ("plain", False),
    "crypt": ("crypt", False),
    "md5-crypt": ("md5-crypt", False),
    "sha256-crypt": ("sha256-crypt", False),
    "sha512-crypt": ("sha512-crypt", False),
    "blf-crypt": ("blf-crypt", False),
    "md5": ("md5", True),
    "plain-md5": ("md5", True),
    "ldap-md5": ("ldap-md5", False),
    "smd5": ("smd5", False),
    "sha": ("sha", True),
    "ssha": ("ssha", False),
    "sha256": ("sha256", False),
    "sha512": ("sha512", False),
    "ssha256": ("ssha256", False),
    "ssha512": ("ssha512", False),
    "cram-md5": ("cram-md5", False),
    "pbkdf2": ("pbkdf2", False),
    "argon2i": ("argon2i", False),
    "argon2": ("argon2i", False),
    "argon2id": ("argon2id", False),
    "sym-aes-128-cbc": ("sym-aes-128-cbc", False),
}
HEX_SCHEMES = {"md5", "ldap-md5", "sha", "sha256", "sha512", "smd5", "ssha", "ssha256", "ssha512"}
SAFE_PWD_ALGOS = {"argon2id", "argon2i", "blf-crypt", "sha512-crypt", "sha256-crypt", "pbkdf2"}


def convert_password_algorithm(value: str) -> Tuple[Optional[str], str]:
    """
    C6: SOGo 5 scheme[.hex|.b64|.base64] -> SOGo 6 US_PWD_ALGO. Returns (value, error).
    """
    text = str(value).strip().lower()
    scheme, suffix = text, ""
    for ending in (".hex", ".b64", ".base64"):
        if text.endswith(ending):
            scheme, suffix = text[: -len(ending)], ending
            break
    if scheme == "md4":
        return None, "md4 is not supported by SOGo 6"
    if scheme not in PWD_SCHEMES:
        return None, f"unknown password algorithm {value!r}"
    algo, default_hex = PWD_SCHEMES[scheme]
    if suffix == ".hex" or (not suffix and default_hex):
        if algo not in HEX_SCHEMES:
            return None, f"{value!r}: hex encoding does not exist for {algo}"
        return f"{algo}.hex", ""
    return algo, ""


PWD_POLICY_LABELS = {
    "POLICY_MIN_UPPERCASE_LETTER": "US_DB_PWD_UPPERCASE_MIN",
    "POLICY_MIN_LOWERCASE_LETTER": "US_DB_PWD_LOWERCASE_MIN",
    "POLICY_MIN_DIGIT": "US_DB_PWD_DIGITS_MIN",
    "POLICY_MIN_SPECIAL_SYMBOLS": "US_DB_PWD_SPECIAL_MIN",
}
# SOGo 5 SPECIAL_SYMBOL_ALLOWED, regex escapes removed
SOGO5_SPECIAL_SYMBOLS = "%$&*(){}!?@#.,:;+=[]\\|<>/-_"


def convert_password_policy(policy: Any, ctx: Any) -> Dict[str, Any]:
    """C24: SOGo 5 0 = no minimum; SOGo 6 0 = not allowed, -1 = allowed, not required."""
    entries = list_value(policy)
    if not entries:
        return {}
    values: Dict[str, int] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            ctx.warn(f"userPasswordPolicy entry {entry!r} is not a dictionary, skipped")
            continue
        label, value = entry.get("label"), entry.get("value")
        if label not in PWD_POLICY_LABELS and label != "POLICY_MIN_LENGTH":
            ctx.warn(f"userPasswordPolicy label {label!r} is unknown, skipped")
            continue
        try:
            values[str(label)] = int(str(value))
        except ValueError:
            ctx.warn(f"userPasswordPolicy {label} = {value!r} is not an integer, skipped")
    out: Dict[str, Any] = {"US_DB_PWD_POLICY": True}
    for label, target in PWD_POLICY_LABELS.items():
        count = values.get(label, 0)
        out[target] = count if count > 0 else -1
    length = values.get("POLICY_MIN_LENGTH", 0)
    out["US_DB_PWD_LEN_MIN"] = length if length >= 1 else 1
    out["US_DB_PWD_SPECIAL_ALLOWED"] = SOGO5_SPECIAL_SYMBOLS
    return out


_FILTER_TOKEN = re.compile(
    r"\s*(?:(\()|(\))|('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")|(!=|<>|<=|>=|=|<|>)|"
    r"([A-Za-z_][A-Za-z0-9_.\-]*)|(-?\d+)|(\S))"
)


def translate_filter(text: str) -> Tuple[Optional[str], str]:
    """
    C23: EOQualifier subset -> SOGo 6 US_FILTER grammar (app/utils/db/Condition.string_filter_to_conditions).
    Returns (filter, reason it could not be translated).
    """
    tokens: List[Tuple[str, str]] = []
    for match in _FILTER_TOKEN.finditer(text):
        lpar, rpar, quoted, op, word, number, other = match.groups()
        if lpar:
            tokens.append(("(", "("))
        elif rpar:
            tokens.append((")", ")"))
        elif quoted:
            tokens.append(("value", "'" + quoted[1:-1] + "'" if quoted[0] == '"' else quoted))
        elif op:
            if op in ("<", ">"):
                return None, f"operator {op} is not supported by SOGo 6"
            tokens.append(("op", {"=": "==", "<>": "!="}.get(op, op)))
        elif word:
            upper = word.upper()
            if upper in ("AND", "OR"):
                tokens.append(("bool", upper))
            elif upper in ("NOT", "LIKE", "CASEINSENSITIVELIKE", "IN", "IS", "NULL"):
                return None, f"{word} is not supported by SOGo 6"
            else:
                tokens.append(("word", word))
        elif number:
            tokens.append(("value", number))
        elif other:
            return None, f"{other!r} is not supported by SOGo 6"
    # check the shape: cond := word op value | ( expr ); expr := cond (bool cond)*
    pos = 0

    def expr() -> bool:
        nonlocal pos
        if not cond():
            return False
        while pos < len(tokens) and tokens[pos][0] == "bool":
            pos += 1
            if not cond():
                return False
        return True

    def cond() -> bool:
        nonlocal pos
        if pos < len(tokens) and tokens[pos][0] == "(":
            pos += 1
            if not expr() or pos >= len(tokens) or tokens[pos][0] != ")":
                return False
            pos += 1
            return True
        if (
            pos + 2 < len(tokens)
            and tokens[pos][0] == "word"
            and tokens[pos + 1][0] == "op"
            and tokens[pos + 2][0] == "value"
        ):
            value = tokens[pos + 2][1]
            if tokens[pos + 1][1] in ("<=", ">=") and not re.match(r"^-?\d+$", value):
                return False
            if "*" in value:
                return False
            pos += 3
            return True
        return False

    if not tokens or not expr() or pos != len(tokens):
        return None, "the filter does not match the SOGo 6 grammar"
    out = []
    for kind, value in tokens:
        out.append(f" {value} " if kind in ("bool", "op") else value)
    return "".join(out).strip(), ""


def _ldap_hosts(src: Dict[str, Any], ctx: Any) -> Optional[Dict[str, Any]]:
    """C5 LDAP rules (LDAPSource.m ~336, SOPE NGLdapConnection.m ~98) and the failover edge case."""
    hostname = src.get("hostname")
    if hostname is None:
        return {}
    encryption_key = str(src.get("encryption", "")).strip().upper()
    explicit_port = int_value(src["port"], ctx, "port") if "port" in src else None
    hosts, settings = [], set()
    for item in str(hostname).replace(",", " ").split():
        try:
            url = parse_server(item) if "://" in item else ServerUrl(host=item)
        except ValueError as exc:
            ctx.error(f"hostname {item!r}: {exc}")
            return None
        if url.scheme == "ldapi":
            ctx.warn(
                "ldapi:// (Unix socket) is not supported by SOGo 6: expose slapd on TCP (ldap:// or ldaps://) "
                "and set this source by hand"
            )
            return None
        if url.scheme == "ldaps":
            enc, port = "SSL/TLS", 636
            check = (
                "none"
                if any(k.lower() == "tlsverifymode" and v.lower() == "none" for k, v in url.query.items())
                else "trusted"
            )
        else:
            if url.scheme not in ("", "ldap"):
                ctx.error(f"hostname {item!r}: unknown scheme {url.scheme!r}")
                return None
            if encryption_key == "SSL":
                enc, port = "SSL/TLS", 636
            elif encryption_key == "STARTTLS":
                enc, port = "StartTLS", 389
            else:
                enc, port = "None", 389
            check = "legacy"
        port = url.port or port
        if explicit_port:
            port = explicit_port
        hosts.append(url.host)
        settings.add((enc, port, check))
    if len(settings) != 1:
        ctx.error("the hosts of hostname do not share one port and one encryption: source not migrated")
        return None
    enc, port, check = settings.pop()
    out: Dict[str, Any] = {"US_LDAP_HOSTNAME": " ".join(hosts), "US_LDAP_PORT": port, "US_LDAP_ENCRYPTION": enc}
    if enc != "None":
        out["US_LDAP_CHECK_CERT"] = check
        if check == "legacy":
            ctx.info("US_LDAP_CHECK_CERT = legacy: ldap.conf (TLS_REQCERT) decides, as in SOGo 5; consider trusted")
        elif check == "none":
            ctx.warn("US_LDAP_CHECK_CERT = none: the server certificate is not checked (as in SOGo 5)")
        ctx.info("US_LDAP_CA_PATH is not set (no SOGo 5 equivalent): set it if the server uses a private CA")
    return out


def _view_url(value: str, ctx: Any) -> Optional[Dict[str, Any]]:
    try:
        url = parse_server(value)
    except ValueError as exc:
        ctx.error(f"viewURL: {exc}")
        return None
    db_type = {"mysql": "mysql", "postgresql": "postgresql", "postgres": "postgresql"}.get(url.scheme)
    if db_type is None:
        ctx.error(f"viewURL scheme {url.scheme!r} is not supported by SOGo 6 (mysql, postgresql)")
        return None
    parts = [p for p in url.path.split("/") if p]
    if len(parts) != 2:
        ctx.error("viewURL must end with /<database>/<table>")
        return None
    out: Dict[str, Any] = {
        "US_DB_TYPE": db_type,
        "US_DB_HOST": url.host,
        "US_DB_NAME": parts[0],
        "US_DB_TABLE": parts[1],
        "US_DB_USER": url.user,
        "US_DB_PASS": url.password,
    }
    if url.port:
        out["US_DB_PORT"] = url.port
    return out


def convert_user_source(src: Dict[str, Any], scope: Dict[str, Any], ctx: Any) -> Optional[Dict[str, Any]]:
    """
    One SOGoUserSources entry -> one USER_SOURCE block. Returns None when the source cannot be migrated.

    :param src: the SOGo 5 source dictionary
    :param scope: the effective SOGo 5 values of the scope (top level, or top level + domain)
    :param ctx: report context of this source (ctx.key_info / warn / error / unknown)
    """
    out: Dict[str, Any] = {}
    source_id = src.get("id")
    if not source_id:
        ctx.error("the source has no id: not migrated")
        return None
    out["US_UID"] = str(source_id)
    # type (C6, SOGoUserManager.m:73)
    raw_type = src.get("type")
    looks_ldap = any(k in src for k in ("hostname", "baseDN", "bindDN")) and "viewURL" not in src
    if raw_type is None:
        if not looks_ldap:
            ctx.error("type is not set and the source does not look like LDAP: not migrated")
            return None
        kind = "ldap"
    elif str(raw_type).lower() in ("ldap", "ldapsource"):
        kind = "ldap"
    elif str(raw_type).lower() in ("sql", "sqlsource"):
        kind = "db"
    else:
        ctx.error(f"type = {raw_type!r} is unknown: not migrated")
        return None
    out["US_TYPE"] = kind
    out["US_NAME"] = str(src.get("displayName") or source_id)
    if src.get("displayName") is not None:
        out["US_DISPLAY_NAME"] = str(src["displayName"])
    out["US_CAN_AUTH"] = bool_value(src.get("canAuthenticate", False))
    out["US_IS_ADDRESSBOOK"] = bool_value(src.get("isAddressBook", False))
    out["US_HAS_RESOURCE"] = bool(src.get("KindFieldName") or src.get("MultipleBookingsFieldName"))
    if kind == "ldap":
        ctx.info(
            "LDAP resources found by objectClass calendarResource (SOGo 5, no setting) are not detected: "
            "set US_HAS_RESOURCE if the directory has some"
        )
    if "listRequiresDot" in src:
        out["US_AUTO_SEARCH"] = not bool_value(src["listRequiresDot"])

    mail_fields = str_list(src.get("MailFieldNames"))
    if kind == "ldap":
        out["US_MAIL"] = mail_fields or ["mail"]
        out["US_FIELD_CN"] = str(src.get("CNFieldName", "cn"))
        uid_field = str(src.get("UIDFieldName", "uid"))
        out["US_FIELD_UID"] = uid_field
        out["US_LDAP_ID"] = str(src.get("IDFieldName", "cn"))
        hosts = _ldap_hosts(src, ctx)
        if hosts is None:
            return None
        out.update(hosts)
        if "scope" in src:
            scope_value = str(src["scope"]).strip().upper()
            if scope_value not in ("BASE", "ONE", "SUB"):
                ctx.warn(f"scope = {src['scope']!r} is unknown: SOGo 5 used SUB")
                scope_value = "SUB"
            out["US_LDAP_SCOPE"] = scope_value
    else:
        out["US_MAIL"] = ["mail"] + [f for f in mail_fields if f != "mail"]
        out["US_FIELD_CN"] = "c_cn"
        out["US_DB_FIELD_PWD"] = "c_password"
        uid_field = "c_uid"
        login_fields = str_list(src.get("LoginFieldNames"))
        if not login_fields or "c_uid" in login_fields:
            out["US_FIELD_UID"] = "c_uid"
            others = [f for f in login_fields if f != "c_uid"]
            if others:
                ctx.warn(f"logins with {', '.join(others)} no longer work in SOGo 6 (LoginFieldNames, D-ID-4)")
        else:
            out["US_FIELD_UID"] = login_fields[0]
            ctx.warn(
                f"LoginFieldNames: the identity changes from c_uid to {login_fields[0]} (renamed by the data "
                "migration); this column must be unique across all user sources"
                + (f"; logins with {', '.join(login_fields[1:])} no longer work" if len(login_fields) > 1 else "")
            )
        if "viewURL" in src:
            view = _view_url(str(src["viewURL"]), ctx)
            if view is None:
                return None
            out.update(view)
        if src.get("DomainFieldName"):
            out["US_UNIT_FIELD"] = str(src["DomainFieldName"])
            message = (
                "DomainFieldName -> US_UNIT_FIELD: visibility between users now follows US_UNIT_FIELD / "
                "US_DOMAIN_PARTITION: read the user sources documentation and check the configuration"
            )
            if scope.get("SOGoDomainsVisibility") is not None:
                message += " (SOGoDomainsVisibility is not migrated)"
            ctx.warn(message)

    # password algorithm (C6)
    if "userPasswordAlgorithm" in src:
        algo, error = convert_password_algorithm(src["userPasswordAlgorithm"])
        if error:
            ctx.error(f"userPasswordAlgorithm: {error}")
        elif algo:
            out["US_PWD_ALGO"] = algo
            if algo not in SAFE_PWD_ALGOS:
                ctx.warn(f"US_PWD_ALGO {algo} is not safe: keep it only for the existing passwords")
    if "keyPath" in src:
        out["US_SIM_KEY_TYPE"] = "path"
        out["US_SIM_KEY_VALUE"] = str(src["keyPath"])
    if "userPasswordPolicy" in src:
        out.update(convert_password_policy(src["userPasswordPolicy"], ctx))

    # filters (C23)
    for key in ("filter", "authenticationFilter"):
        if key in src:
            translated, reason = translate_filter(str(src[key]))
            if translated is None:
                ctx.warn(f"{key} = {src[key]!r} not migrated ({reason}): rewrite it in US_FILTER")
            else:
                out["US_FILTER"] = translated
                ctx.info(f"{key} = {src[key]!r} -> US_FILTER = {translated!r}: check it, it decides who can log in")

    # module constraints (review F)
    if "ModulesConstraints" in src:
        access: Dict[str, Dict[str, str]] = {}
        constraints = src["ModulesConstraints"]
        if not isinstance(constraints, dict):
            ctx.error("ModulesConstraints must be a dictionary")
        else:
            for module, rule in constraints.items():
                name = {"Mail": "Mail", "Calendar": "Calendar", "Contacts": "Contact", "Contact": "Contact"}.get(module)
                if name is None:
                    ctx.warn(f"ModulesConstraints {module} has no SOGo 6 equivalent, dropped")
                    continue
                if isinstance(rule, dict):
                    access[name] = {str(k): str(v) for k, v in rule.items()}
            if access:
                out["US_MODULE_ACCESS"] = access
    if "mapping" in src:
        if isinstance(src["mapping"], dict):
            out["US_MAPPING"] = src["mapping"]
            ctx.info("mapping copied as is: the SOGo 6 vCard mapping is still to be done, review it")
        else:
            ctx.error("mapping must be a dictionary")

    # mail logins (D4, D17, D-ID-4)
    if src.get("IMAPLoginFieldName"):
        login = str(src["IMAPLoginFieldName"])
        out.update({"US_MAIL_SERVER_LOGIN": login, "US_MAIL_FILTERING_LOGIN": login, "US_MAIL_OUTGOING_LOGIN": login})
    elif not bool_value(scope.get("SOGoForceExternalLoginWithEmail", "NO")):
        out.update(
            {
                "US_MAIL_SERVER_LOGIN": uid_field,
                "US_MAIL_FILTERING_LOGIN": uid_field,
                "US_MAIL_OUTGOING_LOGIN": uid_field,
            }
        )
        ctx.info(f"IMAP / SMTP / Sieve logins = {uid_field} (SOGo 5 used the uid; SOGo 6 defaults to the email)")

    # SOGoEnableDomainBasedUID (D-ID-2)
    if bool_value(scope.get("SOGoEnableDomainBasedUID", "NO")) and uid_field not in out["US_MAIL"]:
        ctx.warn(
            "SOGo 6 needs a US_FIELD_UID unique across all user sources: if the same uid exists in several "
            "domains, set US_FIELD_UID to the mail field (SOGoEnableDomainBasedUID)"
        )

    # direct copies
    for key, value in src.items():
        rule = user_source_256.get(key, "unknown")
        if isinstance(rule, str) and rule != "unknown":
            converted = ctx.convert(rule, value, key)
            if converted is not None:
                out[rule] = converted
        elif isinstance(rule, Rule):
            ctx.dropped(key, rule)
        elif rule == "unknown":
            ctx.unknown(key, list(user_source_256))

    # scope keys copied into the source (review I.4); SOGo 5 default for the contact info (SOGoDefaults.plist)
    for key in SOURCE_SCOPE_KEYS:
        target = user_source_256[key]
        if key in src or not isinstance(target, str):
            continue
        if scope.get(key) is not None:
            converted = ctx.convert(target, scope[key], key)
            if converted is not None:
                out[target] = converted
        elif key == "SOGoLDAPContactInfoAttribute" and kind == "ldap" and out["US_IS_ADDRESSBOOK"]:
            out[target] = "description"
    return out

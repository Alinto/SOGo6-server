from __future__ import annotations
from typing import TYPE_CHECKING, Any, Generator

import base64
from datetime import datetime
from logging import DEBUG
import re
import time
import ldap #Warning! pylint and mypy are disabled on this lib as it's build on a C library; Therefore they are lost on liting.
import ldap.dn
import ldap.filter
import ldap.sasl
import ldap.controls
import ldap.controls.ppolicy
# python-ldap https://www.python-ldap.org/en/latest/
# ldap C https://git.openldap.org/rouzier/openldap

from app.manager.user_source.ClientUserSource import ClientUserSource
from app.utils import constants as cs
from app.utils import errors as err
from app.utils import exceptions as exc
from app.utils.db import Condition
from app.utils.logger.logger import ProtocolLogFile, log_protocol, logger_ldap
from app.utils.maths.crypto_common import PasswordTooLongError, encode_password_for_ldap, samba_nt_hash
from app.utils.password_policy import VIOLATION_LEN_MAX_BYTES
from app.utils.strings import SecretBytes, SecretString


if TYPE_CHECKING:
    from ldap.ldapobject import LDAPObject
#MAP
scope_map = {
    cs.LDAP_SCOPE_BASE: ldap.SCOPE_BASE,  #Only search in current base
    cs.LDAP_SCOPE_ONE: ldap.SCOPE_ONELEVEL,    #Search in current base and one level below
    cs.LDAP_SCOPE_SUB: ldap.SCOPE_SUBTREE #Search in current base and all levels below
}


# python-ldap trace (calls with their arguments) written to logger_ldap, see ClientLdap.connect
_LDAP_TRACE_FILE = ProtocolLogFile(logger_ldap)
# Attributes never written in the logs
_SECRET_ATTRIBUTE = re.compile(r"pass|pwd|secret", re.IGNORECASE)


def _log_entries(entries: list[tuple[str, dict[str, list[bytes]]]]) -> None:
    """
    Write the result of a search at DEBUG (protocol log), with the values of password-like attributes hidden

    :param entries: Result of a search
    :type entries: list[tuple[str, dict[str, list[bytes]]]]
    """
    if not logger_ldap.isEnabledFor(DEBUG):
        return
    shown = [(dn, {name: ["***"] if _SECRET_ATTRIBUTE.search(name) else values for name, values in attrs.items()})
             for dn, attrs in entries if isinstance(attrs, dict)]
    log_protocol(logger_ldap, f"=> {len(entries)} entries: {shown!r}")


# --- Password change
# rootDSE supportedCapabilities of Active Directory and Samba 4 (same check as SOGo 5)
AD_CAPABILITY_OID = b"1.2.840.113556.1.4.800"
# Windows codes at the start of the "info" of an AD error, or after "data" for a refused bind
AD_ERROR_WRONG_PASSWORD = "00000056"
AD_ERROR_PASSWORD_RESTRICTION = "0000052d"
AD_BIND_ACCOUNT_LOCKED = "data 775"
# Seconds waited for each answer: a change without answer is uncertain, not failed
PWD_CHANGE_TIMEOUT = 5

PPOLICY_ACCOUNT_LOCKED = "accountLocked"
PPOLICY_DEFAULT = "insufficientPasswordQuality"
# Errors of the password policy control (draft-behera-ldap-password-policy) about a password change
PPOLICY_ERRORS: dict[int, str] = {
    1: PPOLICY_ACCOUNT_LOCKED,
    3: "passwordModNotAllowed",
    4: "mustSupplyOldPassword",
    5: PPOLICY_DEFAULT,
    6: "passwordTooShort",
    7: "passwordTooYoung",
    8: "passwordInHistory",
    9: "passwordTooLong",
}


def get_ppolicy_error(error: ldap.LDAPError) -> str | None:
    """
    Reason given by the password policy control in the answer of an LDAP server

    :param error: Error raised by python-ldap
    :type error: ldap.LDAPError
    :return: One of PPOLICY_ERRORS, None without control (server without ppolicy, 389-ds...) or for another reason
    :rtype: str | None
    """
    details = error.args[0] if error.args and isinstance(error.args[0], dict) else {}
    for control in ldap.controls.DecodeControlTuples(details.get("ctrls") or []):
        if isinstance(control, ldap.controls.ppolicy.PasswordPolicyControl) and control.error is not None:
            return PPOLICY_ERRORS.get(int(control.error))
    return None


def get_error_info(error: ldap.LDAPError) -> str:
    """
    Diagnostic text of the server, in lower case: AD gives its Windows error codes there
    """
    details = error.args[0] if error.args and isinstance(error.args[0], dict) else {}
    return str(details.get("info", "")).lower()


def to_unicode_pwd(password: str) -> SecretBytes:
    """
    Value of the AD attribute unicodePwd: the password between double quotes, in UTF-16LE
    """
    return SecretBytes(f'"{password}"'.encode("utf-16-le"))


def build_ldap_uri(hosts: str, port: int, enc: str) -> str:
    """
    Build the libldap URI for one or several LDAP hosts.

    Several hosts (replicas) are separated by spaces or commas in US_LDAP_HOSTNAME.
    libldap tries them in order and uses the first that answers (failover).
    The port, encryption and certificate settings apply to every host.

    :param hosts: one or several hostnames/IPs, separated by spaces or commas
    :type hosts: str
    :param port: port of the LDAP servers
    :type port: int
    :param enc: one of cs.SOCK_ENC_LIST, SSL/TLS gives ldaps:// URIs
    :type enc: str
    :return: space-separated list of URIs, e.g. "ldap://ldap1:389 ldap://ldap2:389"
    :rtype: str
    """
    scheme = "ldaps" if enc == cs.SOCKET_ENC_IMPLICIT_TLS else "ldap"
    host_list = [host for host in hosts.replace(",", " ").split() if host]
    return " ".join(f"{scheme}://{host}:{port}" for host in host_list)


def ldap_escape(og_value:str|int|datetime, with_wildcard:bool = False) -> str|int:
    """
    Ldap escape to avoid injection but that allow wildcard char '*'

    :param og_str: string to escape
    :type og_str: str
    :return: escaped string but with '*' wildcard
    :rtype: str
    """
    if isinstance(og_value, int):
        return og_value
    if isinstance(og_value, datetime):
        return int(og_value.timestamp())
    s = ldap.filter.escape_filter_chars(og_value,escape_mode=0)
    if with_wildcard:
        s = s.replace(r"\2a", '*')
    return s

def condition_to_filter(condition: Condition.Condition) -> str:
    """
    Return the filter value for a ldap query
    """

    if isinstance(condition, Condition.EqualCondition):
        ldap_filter = f"({ldap_escape(condition.param_name, with_wildcard=True)}={ldap_escape(condition.param_value, with_wildcard=True)})"
    elif isinstance(condition, Condition.LikeCondition):
        ldap_filter = f"({ldap_escape(condition.param_name, with_wildcard=True)}={ldap_escape(condition.pattern, with_wildcard=True)})"
    elif isinstance(condition, Condition.NotEqualCondition):
        ldap_filter = f"({ldap_escape(condition.param_name, with_wildcard=True)}!={ldap_escape(condition.param_value, with_wildcard=True)})"
    elif isinstance(condition, Condition.NotLikeCondition):
        ldap_filter = f"({ldap_escape(condition.param_name, with_wildcard=True)}!={ldap_escape(condition.pattern, with_wildcard=True)})"
    elif isinstance(condition, Condition.TrueCondition):
        ldap_filter = "(objectClass=*)"
    elif isinstance(condition, Condition.AndCondition):
        ldap_filter = "(&"
        for cond in condition.conditions:
            ldap_filter += f"{condition_to_filter(cond)}"
        ldap_filter += ")"
    elif isinstance(condition, Condition.OrCondition):
        ldap_filter = "(|"
        for cond in condition.conditions:
            ldap_filter += f"{condition_to_filter(cond)}"
        ldap_filter += ")"
    elif isinstance(condition, Condition.LessOrEqualCondition):
        ldap_filter = f"({ldap_escape(condition.param_name, with_wildcard=True)}<={ldap_escape(condition.param_value, with_wildcard=True)})"
    elif isinstance(condition, Condition.GreaterOrEqualCondition):
        ldap_filter = f"({ldap_escape(condition.param_name, with_wildcard=True)}>={ldap_escape(condition.param_value, with_wildcard=True)})"
    else:
        raise exc.BugException(f"Trying to convert a Condition not implemented for ldap: {condition}")

    return ldap_filter

def parse_python_ldap_record(record: tuple[str, dict[str, list[bytes]]], pop_password:bool = True) -> dict[str, list[str]]:
    """
    python-ldap return values as bytes, just transform them into strings and add the dn too


    :param record: _description_
    :type record: tuple[str, dict[str, list[bytes]]]
    :rtype: _type_
    """
    user_dict: dict[str, list[str]] = {}
    #TODO: properly fetch the schema of the ldap server, and check witch attributes is text and which are not
    for attribute, values in record[1].items():
        if pop_password and attribute == "password":
            continue
        try:
            user_dict[attribute] = [x.decode() for x in values]
        except UnicodeDecodeError:
            user_dict[attribute] = [base64.b64encode(x).decode() for x in values]
    user_dict["dn"] = [record[0]]
    return user_dict


class ClientLdap(ClientUserSource):
    """
    Manager for ldap server
    Doc: https://www.python-ldap.org/
    """

    def __init__(self,
                 ldap_host:str,
                 ldap_port:int,
                 ldap_enc:str,
                 ldap_bind_dn:str,
                 ldap_bind_pwd:str,
                 ldap_base_dn:str,
                 ldap_scope:str,
                 ldap_uid:str,
                 ldap_id:str,
                 ldap_cn:str,
                 ldap_mails:list[str],
                 ldap_bind_fields:list[str]|None = None,
                 ldap_bind_as_user:bool = False,
                 ldap_filter: Condition.Condition|None = None,
                 ldap_pwd_policy:bool = False,
                 ldap_check_cert:str = cs.CERT_TRUSTED,
                 ldap_ca_path:str = "",
                 ldap_pwd_algo:str = "",
                 ldap_pwd_update_samba:bool = False
                 ) -> None:
        super().__init__()
        #Hostname
        self.host = ldap_host
        self.port = ldap_port
        self.enc = ldap_enc
        self.check_cert = ldap_check_cert
        self.ca_path = ldap_ca_path

        #bind
        self.bind_dn = ldap_bind_dn
        self.bind_pwd = ldap_bind_pwd
        self.bind_as_user = ldap_bind_as_user
        self.pwd_policy = ldap_pwd_policy
        self.pwd_algo = ldap_pwd_algo
        self.pwd_update_samba = ldap_pwd_update_samba
        self.bind_fields = ldap_bind_fields

        #Additional directive for query

        self.filter = condition_to_filter(ldap_filter) if ldap_filter else None

        self.binded = False

        #base
        self.base_dn = ldap_base_dn
        self.scope = scope_map[ldap_scope]

        #ldap field
        self.ldap_uid = ldap_uid
        self.ldap_id = ldap_id
        self.ldap_cn = ldap_cn
        self.ldap_main_mail = ldap_mails[0]

        #Client
        self.ldap_conn: LDAPObject|None = None


    def _get_dn_for_user(self, username:str, domain:str) -> str:
        """
        _summary_

        :param username: _description_
        :type username: _type_
        :return: _description_
        :rtype: str
        """
        if self.ldap_conn is not None and self.connected:
            #If there is bind_fields, it means we have to fecth the base_dn directly from ldap

            new_base_dn = self.base_dn
            ##If there is "%d" in base dn replace it with the domain of the user
            if r"%d" in new_base_dn:
                new_base_dn = new_base_dn.replace(r"%d", domain)

            if self.bind_fields:
                # bind with admin creds
                self._bind(self.bind_dn, self.bind_pwd, use_admin=True)

                #init the filter with bind fields
                or_conds = []
                l_filter = ""
                for field in self.bind_fields:
                    or_conds.append(Condition.EqualCondition(field, username))
                if len(or_conds) == 1:
                    l_filter = condition_to_filter(or_conds[0])
                elif len(or_conds) > 1:
                    l_filter = condition_to_filter(Condition.OrCondition(*or_conds))

                #Add the others filters
                if self.filter:
                    l_filter = f"(&{l_filter}{self.filter})"
                new_base_dn = self._search_dn(new_base_dn, l_filter)
            else:
                
                ##Add the IDfield with username
                new_base_dn = f"{self.ldap_id}={ldap_escape(username)},{new_base_dn}"
            return new_base_dn
        else:
            raise exc.BugException("self.connection is still None, meaning self.connect() method didn't catch or raise correctly an error")


    def connect(self) -> None:
        """
        Connect to the ldap server
        """
        uri_with_scheme = build_ldap_uri(self.host, self.port, self.enc)

        try:
            # When logger_ldap is at DEBUG for this request (level or user trace), python-ldap writes each call with
            # its arguments to it (trace level 1). The bind password is a SecretString: written as '***'.
            # Never trace level 2 (raw results): a search without attributes returns password hashes.
            # The results are written by _log_entries instead, secrets hidden
            trace_level = 1 if logger_ldap.isEnabledFor(DEBUG) else 0
            self.ldap_conn = ldap.initialize(uri_with_scheme, trace_level=trace_level, trace_file=_LDAP_TRACE_FILE)
            # Not sur if mandatory. I don't know if some sogo users stiil used ldap2 version
            self.ldap_conn.protocol_version = ldap.VERSION3

            if self.enc in (cs.SOCKET_ENC_IMPLICIT_TLS, cs.SOCKET_ENC_EXPLICIT_TLS):
                self._set_tls_options()

            if self.enc == cs.SOCKET_ENC_EXPLICIT_TLS:
                self.ldap_conn.start_tls_s()
        except ldap.LDAPError as e:
            logger_ldap.error("Cannot connect to the ldap server (%s) because %s", self.host, e)
            raise exc.RequestException(f"Cannot connect to the ldap server ({self.host})", error=err.ERROR_LDAP_CANNOT_CONNECT) from e

        self.connected = True

    def _set_tls_options(self) -> None:
        """
        Set the certificate check options on this connection only.

        The options are set on the connection object, not globally with ldap.set_option,
        so two user sources with different settings do not override each other.
        legacy: set nothing, libldap uses its defaults (ldap.conf, TLS_REQCERT).
        OPT_X_TLS_NEWCTX must be set last: it creates the TLS context with the options above.
        """
        if self.ldap_conn is None or self.check_cert == cs.CERT_LEGACY:
            return

        if self.check_cert == cs.CERT_TRUSTED:
            self.ldap_conn.set_option(ldap.OPT_X_TLS_REQUIRE_CERT, ldap.OPT_X_TLS_DEMAND)
            if self.ca_path:
                self.ldap_conn.set_option(ldap.OPT_X_TLS_CACERTFILE, self.ca_path)
        elif self.check_cert == cs.CERT_NONE:
            self.ldap_conn.set_option(ldap.OPT_X_TLS_REQUIRE_CERT, ldap.OPT_X_TLS_NEVER)
        self.ldap_conn.set_option(ldap.OPT_X_TLS_NEWCTX, 0)

    def _bind(self, bind_dn:str, bind_pwd:str, use_admin:bool = True, throw_error: bool = True) -> tuple[bool, Any]:
        """
        Login to the ldap server.
        In this context it means a simple bind authentication.

        Username here is the bind dn (ex: 'cn=admin,dc=example,dc=org')
        and password is the bind password.

        return a tuple:
        * boolean to say if the bind was suucessfull
        * the answer of the ldap server (will be useful for password policy)

        :param username: the bind dn
        :type username: str
        :param password: the bind password
        :type password: str
        """
        #check that dn is correct
        if not ldap.dn.is_dn(bind_dn):
            logger_ldap.error("Cannot bind with bind dn: %s. Because it's not a valid dn", bind_dn)
            raise exc.RequestException(f"Cannot bind with bind dn: {bind_dn}. Because it's not a valid dn", error=err.ERROR_LDAP_BIND_WRONG_CRED)
        
        #Censored the password for the log
        h_password = SecretString(bind_pwd)

        #Add ppolicy if needed
        serverctrls: None|list[ldap.controls.RequestControl] = None
        if self.pwd_policy and not use_admin:
            serverctrls = [ldap.controls.ppolicy.PasswordPolicyControl(criticality=False)]

        if self.ldap_conn is not None:
            try:
                ret =self.ldap_conn.simple_bind_s(bind_dn, h_password, serverctrls=serverctrls)
                self.binded = True
                return True, ret
            except ldap.INVALID_CREDENTIALS as e:
                if throw_error:
                    logger_ldap.error("Invalid bind Credentials for bind dn: %s", bind_dn)
                    raise exc.RequestException(f"Invalid bind Credentials for bind {bind_dn}", error=err.ERROR_LDAP_BIND_WRONG_CRED) from e
                else:
                    logger_ldap.warning("Invalid bind Credentials for bind dn: %s", bind_dn)
                    return False, {}
            except ldap.LDAPError as e:
                logger_ldap.error("Cannot bind with bind dn: %s. Because: %s", bind_dn, e)
                raise exc.RequestException(f"Cannot bind with bind dn: {bind_dn}" , error=err.ERROR_LDAP_CANNOT_BIND) from e
        raise exc.BugException("self.connection is still None, meaning self.connect() method didn't catch or raise correctly an error")



    def check_login(self, username: str, password: str, domain:str, known_dn: str = "") -> tuple[bool, dict, dict[str, list[str]]]:
        """
        Check the user credentials.

        With US_LDAP_BIND_FIELDS, the DN is searched with the admin account before the user bind.
        known_dn (the DN found at a previous check of the same session) skips this search;
        if the bind with it fails (entry moved or renamed, password changed), the DN is searched again.

        :return: (success, {"dn": DN used for the bind}, contact info)
        """
        #An empty password is an unauthenticated bind, refused by the server with an error instead of invalid credentials
        if not password:
            return False, {}, {}

        base_dn = ""
        #TODO ret is useless for now  but wIll be useful later when the password policy will be implemented
        if known_dn and self.bind_fields:
            success, ret = self._bind(known_dn, password, throw_error=False)
            if success:
                base_dn = known_dn

        if not base_dn:
            #Create the base dn
            base_dn = self._get_dn_for_user(username, domain)
            if not base_dn:
                #Can happen if SOGo first fetch the dn from the source instead of building it
                return False, {}, {}

            success, ret = self._bind(base_dn, password, throw_error=False)
            if not success:
                return False, {}, {}

        #Search contact info for this the user
        if not self.bind_as_user:
            self._bind(self.bind_dn, self.bind_pwd, use_admin=True)
        list_records = self._search_small(base_dn, self.filter)

        if not list_records:
            #Strange the bind works but no the search
            raise exc.BugException("During check_login, the bind of the user workds but not the search after. Something is wrong")

        if len(list_records) > 1:
            raise exc.AggravatedException("More than one user returns for the login", err.ERROR_US_NOT_UNIQUE_USER)

        contact = parse_python_ldap_record(list_records[0])

        return True, {cs.LOGIN_EXTRA_DN: base_dn}, contact



    def _search_dn(self, base_dn:str, l_filter:str) -> str:
        """
        Return the DN for a filter.

        Careful this query might return several entries. Only the first one is returned.

        :param filter: _description_
        :type filter: str
        :return: _description_
        :rtype: str
        """
        if self.ldap_conn is not None and self.connected:
            ret = self.ldap_conn.search_s(base_dn, self.scope, filterstr=l_filter, attrlist=["dn"])
            if ret:
                #Typical response: [('uid=sogo-tests1@example.org,ou=users,dc=example,dc=org', {})]
                return ret[0][0]
            logger_ldap.info("Cannot find the dn attributes for base_dn: '%s' and filter '%s'", base_dn, l_filter)
            return ""
        raise exc.BugException("self.connection is still None, meaning self.connect() method didn't catch or raise correctly an error")

    def _search_small(self, base_dn:str, l_filter:str|None = None, attributes: list|None = None) -> list[tuple[str, dict[str, list[bytes]]]]:
        """
        To use when the results is unique or is small
        Search inside the ldap server for a base_dn with filters and attributes to return.
        The return is a list of records that macth the search criteria

        each record is a tuple
        (
            "dn",
            {
                "field1", [b'value1', b'value2,...]
                "field2", [b'value1']
            }
        )

        :param base_dn: base_dn to search for
        :type base_dn: str
        :param l_filter: If any string of the filters (in ldap format), defaults to None
        :type l_filter: str | None, optional
        :param attributes: if any, list of attributes to look for, defaults to None
        :type attributes: list | None, optional
        :return: list of records that match the search
        :rtype: list[tuple[str, dict[str, list[bytes]]]]
        """
        if self.ldap_conn is not None and self.connected:
            try:
                #TODO search withouth attributes will fetch all (including password, that will be logged if not encrypted)
                ret: list[tuple[str, dict[str, list[bytes]]]] = self.ldap_conn.search_s(base_dn, self.scope, filterstr=l_filter, attrlist=attributes)
                _log_entries(ret)
                return ret
            except ldap.NO_SUCH_OBJECT:
                logger_ldap.info("Cannot find any entriees for (base_dn, filters): (%s, %s)", base_dn, l_filter)
                return []
            except ldap.LDAPError as e:
                logger_ldap.error("Error when searching with for (base_dn, filters, attributes): (%s, %s, %s) because %s", base_dn, l_filter, attributes, e)
                raise exc.RequestException(f"Error when searching with for (base_dn, filters, attributes): ({base_dn}, {l_filter}, {attributes})" , error=err.ERROR_LDAP_CANNOT_SEARCH) from e

        raise exc.BugException("self.connection is still None, meaning self.connect() method didn't catch or raise correctly an error")

    def _search_big(self, base_dn:str, l_filter:str|None = None, attributes: list|None = None, timeout:int = 10, limit:int = 100) -> list[tuple[str, dict[str, list[bytes]]]]:
        """
        To use when the results is big.
        Search inside the ldap server for a base_dn with filters and attributes to return.
        The return is a list of records that macth the search criteria

        each record is a tuple
        (
            "dn",
            {
                "field1", [b'value1', b'value2,...]
                "field2", [b'value1']
            }
        )

        :param base_dn: base_dn to search for
        :type base_dn: str
        :param l_filter: If any string of the filters (in ldap format), defaults to None
        :type l_filter: str | None, optional
        :param attributes: if any, list of attributes to look for, defaults to None
        :type attributes: list | None, optional
        :return: list of records that match the search
        :rtype: list[tuple[str, dict[str, list[bytes]]]]
        """
        if self.ldap_conn is not None and self.connected:
            try:
                #TODO search withouth attributes will fetch all (including password, that will be logged if not encrypted)
                ret: list[tuple[str, dict[str, list[bytes]]]] = self.ldap_conn.search_ext_s(base_dn, self.scope, filterstr=l_filter, attrlist=attributes, timeout=timeout, sizelimit=limit)
                _log_entries(ret)
                return ret
            except ldap.NO_SUCH_OBJECT:
                logger_ldap.info("Cannot find any entriees for (base_dn, filters): (%s, %s)", base_dn, l_filter)
                return []
            except ldap.LDAPError as e:
                logger_ldap.error("Error when searching with for (base_dn, filters, attributes): (%s, %s, %s) because %s", base_dn, l_filter, attributes, e)
                raise exc.RequestException(f"Error when searching with for (base_dn, filters, attributes): ({base_dn}, {l_filter}, {attributes})" , error=err.ERROR_LDAP_CANNOT_SEARCH) from e

        raise exc.BugException("self.connection is still None, meaning self.connect() method didn't catch or raise correctly an error")

    def search_user(self, search: str,
                    extra_condition: Condition.Condition,
                    limit:int,
                    offset:int,
                    sort:str,
                    order:str,
                    username:str,
                    domain:str,
                    password:str,
                    with_total: bool = True) -> Generator[dict[str, list[str]]]:
        """
        Search users for autocompletion, max 100 entries

        sort/order and with_total are not used yet: every match is fetched to compute the total
        and the offset (no paged search), so the total comes for free.

        :param search: String to search
        :type search: str
        :param extra_condition: extra conditions for autocompletion
        :type extra_condition: Condition
        :return: infos of the user
        :rtype: dict[str, list[str]]
        """

        search_filter = condition_to_filter(extra_condition)

        #Add the others filters
        if self.filter:
            search_filter = f"(&{search_filter}{self.filter})"

        #Bind
        if not self.bind_as_user:
            success, _ = self._bind(self.bind_dn, self.bind_pwd, use_admin=True)
        else:
            base_dn = self._get_dn_for_user(username, domain)
            if not base_dn:
                raise exc.RequestException("Cannot bind user to search", err.ERROR_LDAP_BIND_WRONG_CRED)
            success, _ = self._bind(base_dn, password)

        new_base_dn = self.base_dn
        ##If there is "%d" in base dn replace it with the domain of the user
        if r"%d" in new_base_dn:
            new_base_dn = new_base_dn.replace(r"%d", domain)

        #Ldap do not support pagniation, had to limit+offset and only retrun [offset; limit+offset]
        ldap_limit = limit + offset
        nb_record = 0
        if success:
            list_records = self._search_big(new_base_dn, search_filter, limit=0)
            yield {"total": len(list_records)}
            for record in list_records:
                nb_record += 1
                if nb_record <= offset:
                    continue
                if nb_record > ldap_limit:
                    break
                yield parse_python_ldap_record(record)
        else:
            yield {"total": 0}

    def get_user_info(self, uid:str, extra_condition:Condition.Condition, username:str, domain:str, password:str) -> dict[str, list[str]]:
        """
        Get info for a user or an empty dict if the user is not found/does not exist

        :param uid: _description_
        :type uid: str
        :param extra_condition: _description_
        :type extra_condition: Condition
        :param username: _description_
        :type username: str
        :param domain: _description_
        :type domain: str
        :param password: _description_
        :type password: str
        :return: _description_
        :rtype: dict[str, list[str]]
        """
        search_filter = condition_to_filter(extra_condition)

        #Add the others filters
        if self.filter:
            search_filter = f"(&{search_filter}{self.filter})"

        #Bind
        if not self.bind_as_user:
            success, _ = self._bind(self.bind_dn, self.bind_pwd, use_admin=True)
        else:
            base_dn = self._get_dn_for_user(username, domain)
            if not base_dn:
                raise exc.RequestException("Cannot bind user to search", err.ERROR_LDAP_BIND_WRONG_CRED)
            success, _ = self._bind(base_dn, password)

        new_base_dn = self.base_dn
        ##If there is "%d" in base dn replace it with the domain of the user
        if r"%d" in new_base_dn:
            new_base_dn = new_base_dn.replace(r"%d", domain)

        if success:
            list_records = self._search_big(new_base_dn, search_filter)
            if (n := len(list_records)) == 1:
                return parse_python_ldap_record(list_records[0])
            elif n > 1:
                raise exc.AggravatedException(f"More than one user returns for the uid '{uid}'", err.ERROR_US_NOT_UNIQUE_USER)
        return {}




    # ------------------------------------------------------------------ password change

    def change_password(self, username: str, old_password: str, new_password: str, domain: str, known_dn: str = "") -> None:
        """
        Change the password of a user, see ClientUserSource.

        Written as the user, never with the admin account: the server applies its password policy (OpenLDAP does not
        apply it to its root account). First case that matches:
        * Active Directory, Samba 4: unicodePwd
        * US_LDAP_PWD_POLICY, or no US_PWD_ALGO: Password Modify operation (RFC 3062), the server hashes the password
        * US_PWD_ALGO: userPassword, hashed by SOGo
        """
        # An empty password is an anonymous bind, that may "succeed"
        dn = known_dn or self._get_dn_for_user(username, domain) if old_password else ""
        if not dn:
            raise exc.PasswordChangeException(err.ERROR_PWD_WRONG_CURRENT)
        conn = self._get_connection()
        conn.timeout = PWD_CHANGE_TIMEOUT

        self._bind_for_password_change(dn, old_password)
        is_ad = self._is_active_directory()
        hashed_by_sogo = not is_ad and not self.pwd_policy and bool(self.pwd_algo)
        if is_ad:
            self._write_ad_password(dn, old_password, new_password)
        elif hashed_by_sogo:
            self._write_hashed_password(dn, new_password)
        else:
            self._write_password_modify(dn, old_password, new_password)

        if not self._is_password_accepted(dn, new_password):
            if hashed_by_sogo and self._restore_password(dn, old_password):
                logger_ldap.error("The ldap server does not read the passwords hashed with US_PWD_ALGO=%s (module missing?): "
                                  "the password of %s is set back. Empty US_PWD_ALGO to let the server hash", self.pwd_algo, dn)
                raise exc.PasswordChangeException(err.ERROR_PWD_CHANGE_FAILED)
            logger_ldap.error("Password of %s written, but the ldap server refuses the new one", dn)
            raise exc.PasswordChangeException(err.ERROR_PWD_CHANGE_UNCERTAIN)

        if self.pwd_update_samba and not is_ad:
            self._write_samba_password(dn, new_password)

    def _get_connection(self) -> LDAPObject:
        """
        The connection opened by connect()
        """
        if self.ldap_conn is None or not self.connected:
            raise exc.BugException("self.connection is still None, meaning self.connect() method didn't catch or raise correctly an error")
        return self.ldap_conn

    def _ppolicy_request_controls(self) -> list[ldap.controls.RequestControl] | None:
        return [ldap.controls.ppolicy.PasswordPolicyControl(criticality=False)] if self.pwd_policy else None

    def _bind_for_password_change(self, dn: str, password: str) -> None:
        """
        Bind as the user with its current password. Unlike _bind, tells a locked account from a wrong password.

        :raises PasswordChangeException: wrong password or locked account
        :raises RequestException: any other LDAP error
        """
        try:
            self._get_connection().simple_bind_s(dn, SecretString(password), serverctrls=self._ppolicy_request_controls())
            self.binded = True
        except ldap.INVALID_CREDENTIALS as e:
            # TODO Active Directory: "data 775" (locked account) comes from the Microsoft documentation. Checked with
            # Samba 4 only for a wrong password (data 52e): to test again on a Windows server
            if get_ppolicy_error(e) == PPOLICY_ACCOUNT_LOCKED or AD_BIND_ACCOUNT_LOCKED in get_error_info(e):
                raise exc.PasswordChangeException(err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": PPOLICY_ACCOUNT_LOCKED}) from None
            raise exc.PasswordChangeException(err.ERROR_PWD_WRONG_CURRENT) from None
        except ldap.LDAPError as e:
            logger_ldap.error("Cannot bind as %s to change its password: %s", dn, type(e).__name__)
            raise exc.RequestException(f"Cannot bind with bind dn: {dn}", error=err.ERROR_LDAP_CANNOT_BIND) from None

    def _is_active_directory(self) -> bool:
        """
        Tell if the server is an Active Directory (or Samba 4), from its rootDSE
        """
        try:
            root_dse = self._get_connection().search_s("", ldap.SCOPE_BASE, attrlist=["supportedCapabilities"])
        except ldap.LDAPError as e:
            logger_ldap.warning("Cannot read the rootDSE of %s (%s): not handled as an Active Directory", self.host, type(e).__name__)
            return False
        return any(AD_CAPABILITY_OID in values for _, attributes in root_dse
                   for name, values in attributes.items() if name.lower() == "supportedcapabilities")

    def _write_ad_password(self, dn: str, old_password: str, new_password: str) -> None:
        """
        Active Directory / Samba 4. Removing the old value and adding the new one in the same request is what makes it
        a change by the user (history and minimum age apply), and not a reset.

        AD accepts the previous password at the bind for a while after a change (one hour by default): only this
        request really checks the current one.
        """
        # TODO Active Directory: tested with Samba 4 (devenv, profile "ad"), to test again on a Windows server:
        # the change itself, and the codes of a refused password (52D) and of a wrong current password (56)
        if self.enc not in (cs.SOCKET_ENC_IMPLICIT_TLS, cs.SOCKET_ENC_EXPLICIT_TLS):
            logger_ldap.error("Active Directory only changes a password over TLS: set US_LDAP_ENCRYPTION for %s", self.host)
            raise exc.PasswordChangeException(err.ERROR_PWD_CHANGE_FAILED)
        changes = [(ldap.MOD_DELETE, "unicodePwd", [to_unicode_pwd(old_password)]),
                   (ldap.MOD_ADD, "unicodePwd", [to_unicode_pwd(new_password)])]
        try:
            self._get_connection().modify_s(dn, changes)
        except ldap.LDAPError as e:
            info = get_error_info(e)
            if info.startswith(AD_ERROR_WRONG_PASSWORD):
                raise exc.PasswordChangeException(err.ERROR_PWD_WRONG_CURRENT) from None
            if info.startswith(AD_ERROR_PASSWORD_RESTRICTION):
                # Complexity, length, history or minimum age: AD does not say which one in a reliable way
                raise exc.PasswordChangeException(err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": PPOLICY_DEFAULT}) from None
            raise self._get_write_exception(dn, e) from None

    def _write_password_modify(self, dn: str, old_password: str, new_password: str) -> None:
        """
        Password Modify extended operation (RFC 3062): the server checks its policy and hashes the password
        """
        conn = self._get_connection()
        try:
            msgid = conn.passwd(dn, SecretString(old_password), SecretString(new_password),
                                serverctrls=self._ppolicy_request_controls())
            conn.result3(msgid, all=1, timeout=PWD_CHANGE_TIMEOUT)
        except ldap.LDAPError as e:
            raise self._get_write_exception(dn, e) from None

    def _write_hashed_password(self, dn: str, new_password: str) -> None:
        """
        userPassword hashed by SOGo with US_PWD_ALGO, like SOGo 5
        """
        try:
            encoded = encode_password_for_ldap(new_password, self.pwd_algo)
        except PasswordTooLongError:
            raise exc.PasswordChangeException(err.ERROR_PWD_POLICY, {"violations": [VIOLATION_LEN_MAX_BYTES]}) from None
        except ValueError as e:
            logger_ldap.error("Password change impossible: %s. Empty US_PWD_ALGO to let the ldap server hash", e)
            raise exc.PasswordChangeException(err.ERROR_PWD_ALGO_NOT_WRITABLE) from None
        try:
            self._get_connection().modify_s(dn, [(ldap.MOD_REPLACE, "userPassword", [SecretBytes(encoded.encode())])])
        except ldap.LDAPError as e:
            raise self._get_write_exception(dn, e) from None

    def _get_write_exception(self, dn: str, error: ldap.LDAPError) -> exc.PasswordChangeException:
        """
        Exception for a password refused by the server. The LDAP error itself is not logged whole: it may quote values.

        :param dn: DN of the user
        :type dn: str
        :param error: Error of the write
        :type error: ldap.LDAPError
        :rtype: PasswordChangeException
        """
        reason = get_ppolicy_error(error)
        if reason is None and isinstance(error, ldap.CONSTRAINT_VIOLATION):
            reason = PPOLICY_DEFAULT
        if reason is not None:
            return exc.PasswordChangeException(err.ERROR_PWD_REFUSED_BY_LDAP, {"ppolicy": reason})
        if isinstance(error, (ldap.SERVER_DOWN, ldap.CONNECT_ERROR, ldap.TIMEOUT, ldap.UNAVAILABLE)):
            logger_ldap.error("No answer of the ldap server to the password change of %s: %s", dn, type(error).__name__)
            return exc.PasswordChangeException(err.ERROR_PWD_CHANGE_UNCERTAIN)
        if isinstance(error, ldap.INSUFFICIENT_ACCESS):
            logger_ldap.error("The ldap server does not let %s change its own password: its ACLs must allow a user "
                              "to write its own userPassword", dn)
        else:
            logger_ldap.error("Password change of %s failed: %s", dn, type(error).__name__)
        return exc.PasswordChangeException(err.ERROR_PWD_CHANGE_FAILED)

    def _is_password_accepted(self, dn: str, password: str) -> bool:
        """
        Bind with the new password on another connection: the current one stays bound as the user.

        :return: False only if the server refuses the password. Without answer, the success of the write is trusted
        """
        user_conn = self.ldap_conn
        try:
            self.connect()
            check_conn = self._get_connection()
            check_conn.timeout = PWD_CHANGE_TIMEOUT
            check_conn.simple_bind_s(dn, SecretString(password))
            check_conn.unbind_s()
        except ldap.INVALID_CREDENTIALS:
            return False
        except (ldap.LDAPError, exc.RequestException) as e:
            logger_ldap.warning("Cannot check the new password of %s after its change: %s", dn, type(e).__name__)
        finally:
            self.ldap_conn = user_conn
        return True

    def _restore_password(self, dn: str, old_password: str) -> bool:
        """
        Set the old password back, hashed by the server, when it cannot read the hash written by SOGo.
        Without it, the user could not log in anymore.
        """
        conn = self._get_connection()
        try:
            conn.result3(conn.passwd(dn, None, SecretString(old_password)), all=1, timeout=PWD_CHANGE_TIMEOUT)
        except ldap.LDAPError as e:
            logger_ldap.error("Cannot set the old password of %s back: %s", dn, type(e).__name__)
            return False
        return self._is_password_accepted(dn, old_password)

    def _write_samba_password(self, dn: str, password: str) -> None:
        """
        Samba 3 attributes (US_LDAP_PWD_UPDATE_SAMBA). The LM hash is removed, not written: it is cracked in seconds.
        A failure is only logged: the password itself is already changed.
        """
        changes = [(ldap.MOD_REPLACE, "sambaNTPassword", [SecretBytes(samba_nt_hash(password).encode())]),
                   (ldap.MOD_REPLACE, "sambaLMPassword", None),
                   (ldap.MOD_REPLACE, "sambaPwdLastSet", [str(int(time.time())).encode()])]
        try:
            self._get_connection().modify_s(dn, changes)
        except ldap.LDAPError as e:
            logger_ldap.warning("Password of %s changed, but not its Samba attributes: %s", dn, type(e).__name__)

    def close(self) -> None:
        """
        Unbind the connection if needed
        """
        if self.ldap_conn is not None and self.binded:
            self.ldap_conn.unbind_s()

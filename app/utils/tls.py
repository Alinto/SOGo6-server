"""
TLS helpers shared by the managers (IMAP, SMTP, Sieve...).

Certificate check policies (settings *_CHECK_CERT), see app.utils.constants:
* CERT_TRUSTED: verify the server certificate and its hostname, against CA_PATH if given,
  otherwise against the system CAs.
* CERT_NONE: encrypt but do not verify anything (self-signed certificates).
* CERT_LEGACY: behaviour before the setting existed. For the managers using this module
  it means no verification, like CERT_NONE.
"""
import ssl

from app.utils import constants as cs


def create_ssl_context(check_cert: str, ca_path: str = "") -> ssl.SSLContext:
    """
    Build the client SSL context matching a certificate check policy.

    :param check_cert: one of cs.CERT_OPTIONS
    :type check_cert: str
    :param ca_path: path of a PEM CA bundle. Only used with cs.CERT_TRUSTED: when set, only
                    this bundle is trusted (not the system CAs).
    :type ca_path: str
    :raises ValueError: if check_cert is not a known policy
    :return: the SSL context to give to the TLS library
    :rtype: ssl.SSLContext
    """
    if check_cert == cs.CERT_TRUSTED:
        return ssl.create_default_context(cafile=ca_path or None)

    if check_cert in (cs.CERT_NONE, cs.CERT_LEGACY):
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    raise ValueError(f"Unknown certificate check policy: {check_cert}")

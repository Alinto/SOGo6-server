"""
check_password.py

Verify a plaintext password against an encrypted/hashed password, given the
name of the algorithm used to produce the hash.

Requires: passlib
    pip install passlib

Supported algo values (case-insensitive):
    'crypt'         - libc crypt(3): the format comes from the hash ($1$, $5$, $6$, $2y$), DES without prefix.
                      Dovecot {CRYPT} is bcrypt by default. Not supported: $y$ (yescrypt), $7$ (scrypt)...
    'md5'           - unsalted MD5, base64 encoded (LDAP {MD5})
    'md5-crypt'     - Unix $1$ crypt-style MD5
    'smd5'          - salted MD5, base64(digest || salt) (LDAP {SMD5})
    'cram-md5'      - CRAM-MD5 storage scheme, hex HMAC-MD5
    'ldap-md5'      - same as 'md5' (LDAP {MD5} alias)
    'sha'           - unsalted SHA1, base64 encoded (LDAP {SHA})
    'ssha'          - salted SHA1, base64(digest || salt) (LDAP {SSHA})
    'sha256'        - unsalted SHA256, base64 encoded
    'sha256-crypt'  - Unix $5$ crypt-style SHA256
    'ssha256'       - salted SHA256, base64(digest || salt) (LDAP {SSHA256})
    'sha512'        - unsalted SHA512, base64 encoded
    'sha512-crypt'  - Unix $6$ crypt-style SHA512
    'ssha512'       - salted SHA512, base64(digest || salt) (LDAP {SSHA512})
    'blf-crypt'     - bcrypt (Blowfish) crypt-style
    'pbkdf2'        - legacy SOGo $1$<salt>$<rounds>$<hex> PBKDF2-HMAC-SHA1
    'argon2i', 'argon2id' - Argon2 ($argon2...$ strings)
    'plain', 'none' - clear text
    'sym-aes-128-cbc' - legacy SOGo $AES-128-CBC$ reversible encryption, needs a key (load_sym_key)
    'scram-sha-1', 'scram-sha-256' - Dovecot SCRAM secret: <iterations>,<salt>,<stored key>,<server key>

md5, ldap-md5, sha, sha256, sha512 and the salted smd5, ssha, ssha256, ssha512 also accept ".hex"
(hex digest instead of base64),
e.g. "sha256.hex"; ".b64" / ".base64" means the default base64 (SOGo 5 syntax).

encode_password_for_db and encode_password_for_ldap hash a new password (password change), see UNWRITABLE_PWD_ALGOS.

Note: some databases store the hash with a leading "{SCHEME}" prefix
(e.g. "{SSHA}xxxxx"). If present, that prefix wins over the configured algo,
and may also be an alias from SOGo 5 / Dovecot (PWD_ALGO_ALIASES, e.g. {PLAIN-MD5}, {SHA1}).
Dovecot {MD5} is MD5-CRYPT: a "$1$..." value under md5 is checked as md5-crypt.
Not supported: Dovecot {CRAM-MD5}/{HMAC-MD5} (stores MD5 internal states, not an HMAC).

Only SAFE_PWD_ALGOS should be used for new user sources: the others are kept to read legacy
databases, see UNSAFE_PWD_ALGOS.
"""

import base64
import os
import hashlib
import hmac
import secrets
from typing import Callable

from argon2 import PasswordHasher, Type
from passlib.hash import des_crypt, md5_crypt, nthash, sha256_crypt, sha512_crypt, bcrypt, argon2
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.utils.logger.logger import logger

PBKDF2_SALT_LEN = 16
PBKDF2_DEFAULT_ROUNDS = 5000  # hashes written by SOGo; the rounds of an existing hash are read in it
PBKDF2_KEY_SIZE_SHA1 = 20
BCRYPT_MAX_BYTES = 72  # bcrypt ignores what comes after

def _decode_b64(data: bytes) -> bytes:
    """Base64-decode, tolerating missing padding."""
    padding = (-len(data)) % 4
    return base64.b64decode(data + b"=" * padding)


def _check_plain_hash(password: str, encrypted_pwd: str, hash_func: Callable, is_hex: bool = False) -> bool:
    """Verify an unsalted {ALGO}-style digest: base64(digest)."""
    if is_hex:
        computed = hash_func(password.encode()).hexdigest()
        return hmac.compare_digest(encrypted_pwd, computed)
    else:
        digest = _decode_b64(encrypted_pwd.encode())
        computed = hash_func(password.encode()).digest()
        return hmac.compare_digest(digest, computed)


def _check_salted_hash(password: str, encrypted_pwd: str, hash_func: Callable, digest_size: int,
                       is_hex: bool = False) -> bool:
    """Verify a salted {SALGO}-style digest: base64(digest || salt), or hex with is_hex (Dovecot {SSHA.HEX})."""
    raw = bytes.fromhex(encrypted_pwd) if is_hex else _decode_b64(encrypted_pwd.encode())
    digest, salt = raw[:digest_size], raw[digest_size:]
    computed = hash_func(password.encode() + salt).digest()
    return hmac.compare_digest(digest, computed)


def _check_bcrypt(password: str, encrypted_pwd: str) -> bool:
    """
    bcrypt ($2a$, $2b$, $2y$). bcrypt only uses the first 72 bytes: SOGo 5 / Dovecot hashed longer
    passwords truncated, bcrypt >= 5 refuses them instead, so truncate like they did.
    """
    return bcrypt.verify(password.encode()[:BCRYPT_MAX_BYTES], encrypted_pwd)


# libc crypt() formats, chosen by the prefix of the stored hash, like SOGo 5 and Dovecot {CRYPT}
_CRYPT_FORMATS: dict[str, Callable[[str, str], bool]] = {
    "$1$": md5_crypt.verify,
    "$5$": sha256_crypt.verify,
    "$6$": sha512_crypt.verify,
    "$2a$": _check_bcrypt,
    "$2b$": _check_bcrypt,
    "$2y$": _check_bcrypt,
}


def _check_crypt(password: str, encrypted_pwd: str) -> bool:
    """
    Verify a libc crypt() hash: the format comes from the hash prefix ($1$, $5$, $6$, $2y$...),
    no prefix is traditional DES crypt. Dovecot writes {CRYPT} with bcrypt by default.
    Other formats ($y$ yescrypt, $7$ scrypt...) are not supported: logged, never match.
    """
    for prefix, verify in _CRYPT_FORMATS.items():
        if encrypted_pwd.startswith(prefix):
            return verify(password, encrypted_pwd)
    if encrypted_pwd.startswith("$"):
        logger.warning("Unsupported crypt() password format %s: the user cannot log in",
                       encrypted_pwd.split("$")[1][:10])
        return False
    return des_crypt.verify(password, encrypted_pwd)


def _check_scram(password: str, encrypted_pwd: str, hash_name: str) -> bool:
    """
    Verify a Dovecot SCRAM-SHA-1 / SCRAM-SHA-256 stored secret: "<iterations>,<salt>,<stored key>,<server key>"
    (base64), as RFC 5802: StoredKey = H(HMAC(PBKDF2(password, salt, iterations), "Client Key")).
    """
    iterations, salt, stored_key, _server_key = encrypted_pwd.split(",")
    salted = hashlib.pbkdf2_hmac(hash_name, password.encode(), _decode_b64(salt.encode()), int(iterations))
    client_key = hmac.new(salted, b"Client Key", hash_name).digest()
    return hmac.compare_digest(hashlib.new(hash_name, client_key).digest(), _decode_b64(stored_key.encode()))


def _check_cram_md5(password: str, encrypted_pwd: str) -> bool:
    """Verify CRAM-MD5 storage scheme: hex(HMAC-MD5(key=password, msg=b''))."""
    computed = hmac.new(password.encode(), b"", hashlib.md5).hexdigest()
    return hmac.compare_digest(computed, encrypted_pwd.strip().lower())

# def _check_sym_aes_128_cbc(password: str, encrypted_pwd: str, key_path: str) -> bool:
#     """Decrypt encrypted_pwd with the AES-128 key at key_path and compare."""
#     with open(key_path, "rb") as f:
#         key = f.read()  # expects a raw 16-byte key
#     raw = _decode_b64(encrypted_pwd.encode())
#     iv, ciphertext = raw[:16], raw[16:]  # assumes IV is prepended
#     decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
#     padded = decryptor.update(ciphertext) + decryptor.finalize()
#     unpadder = sym_padding.PKCS7(128).unpadder()
#     plaintext = unpadder.update(padded) + unpadder.finalize()
#     return hmac.compare_digest(plaintext.decode(), password)

def _check_sym_aes_128_cbc(password: str, encrypted_pwd: str, sym_key: bytes | None) -> bool:
    """
    Verify the legacy `$AES-128-CBC$<iv_b64>$<ciphertext_b64>` scheme.

    Only the first 16-byte block of the (NUL-padded) password is ever
    compared, matching the original implementation, which truncated the
    ciphertext to 16 bytes before storing it.
    sym_key is the AES key (see load_sym_key); only its first 16 bytes are used, like SOGo 5.
    """
    if not sym_key:
        raise ValueError("sym-aes-128-cbc needs a key: set US_SIM_KEY_TYPE and US_SIM_KEY_VALUE")
    parts = encrypted_pwd.split("$")
    if len(parts) != 4 or parts[1] != "AES-128-CBC":
        return False
    iv = _decode_b64(parts[2].encode())[:16]
    expected_ct = _decode_b64(parts[3].encode())

    key = sym_key[:16]

    pwd_bytes = password.encode()
    block_len = max(((len(pwd_bytes) + 15) // 16) * 16, 16)
    first_block = pwd_bytes.ljust(block_len, b"\x00")[:16]

    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ciphertext = encryptor.update(first_block) + encryptor.finalize()

    return hmac.compare_digest(ciphertext, expected_ct)

def _check_pbkdf2_sha1(password: str, encrypted_pwd: str) -> bool:
    """
    Verify the legacy `$1$<salt>$<rounds>$<hex_hash>` PBKDF2-HMAC-SHA1 scheme.
    Only the first PBKDF2_SALT_LEN bytes of the salt string are actually
    used as the PBKDF2 salt, matching the original implementation.
    """
    parts = encrypted_pwd.split("$")
    if len(parts) != 5 or parts[0] != "" or parts[1] != "1":  # "", "1", salt, rounds, hash
        return False
    _, _, salt_str, rounds_str, hex_hash = parts
    try:
        rounds = int(rounds_str)
    except ValueError:
        return False

    salt = salt_str.encode("utf-8")[:PBKDF2_SALT_LEN]
    derived = hashlib.pbkdf2_hmac("sha1", password.encode(), salt, rounds, dklen=PBKDF2_KEY_SIZE_SHA1)
    return hmac.compare_digest(derived.hex(), hex_hash.lower())

# Dispatch table: algo name -> callable(password, encrypted_pwd) -> bool
# Built with functools.partial so every entry shares the same (password,
# encrypted_pwd) call signature, regardless of which helper backs it.
_ALGOS: dict[str, Callable[..., bool]] = {
    "crypt":           lambda p, e, **_: _check_crypt(p, e),
    "md5":             lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.md5, is_hex),
    "ldap-md5":        lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.md5, is_hex),
    "md5-crypt":       lambda p, e, **_: md5_crypt.verify(p, e),
    "smd5":            lambda p, e, is_hex=False, **_: _check_salted_hash(p, e, hashlib.md5, 16, is_hex),
    "cram-md5":        lambda p, e, **_: _check_cram_md5(p, e),
    "sha":             lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.sha1, is_hex),
    "ssha":            lambda p, e, is_hex=False, **_: _check_salted_hash(p, e, hashlib.sha1, 20, is_hex),
    "sha256":          lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.sha256, is_hex),
    "sha256-crypt":    lambda p, e, **_: sha256_crypt.verify(p, e),
    "ssha256":         lambda p, e, is_hex=False, **_: _check_salted_hash(p, e, hashlib.sha256, 32, is_hex),
    "sha512":          lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.sha512, is_hex),
    "sha512-crypt":    lambda p, e, **_: sha512_crypt.verify(p, e),
    "ssha512":         lambda p, e, is_hex=False, **_: _check_salted_hash(p, e, hashlib.sha512, 64, is_hex),
    "blf-crypt":       lambda p, e, **_: _check_bcrypt(p, e),
    "plain":           lambda p, e, **_: hmac.compare_digest(p.encode(), e.encode()),
    "none":            lambda p, e, **_: hmac.compare_digest(p.encode(), e.encode()),
    "pbkdf2":          lambda p, e, **_: _check_pbkdf2_sha1(p, e),
    "argon2i":         lambda p, e, **_: argon2.verify(p, e),
    "argon2id":        lambda p, e, **_: argon2.verify(p, e),
    "scram-sha-1":     lambda p, e, **_: _check_scram(p, e, "sha1"),
    "scram-sha-256":   lambda p, e, **_: _check_scram(p, e, "sha256"),
    "sym-aes-128-cbc": lambda p, e, sym_key=None, **_: _check_sym_aes_128_cbc(p, e, sym_key),
}

# Algos whose digest can be stored hex encoded instead of base64: "<algo>.hex" (like SOGo 5).
HEX_ENCODABLE_ALGOS = frozenset({"md5", "ldap-md5", "sha", "sha256", "sha512", "smd5", "ssha", "ssha256", "ssha512"})

# Values accepted by US_PWD_ALGO (lower case; the setting is case-insensitive).
# Built from _ALGOS so the setting can never accept an algo that check_password does not know.
PWD_ALGO_CHOICES: tuple[str, ...] = tuple(sorted(
    list(_ALGOS) + [f"{algo}.hex" for algo in HEX_ENCODABLE_ALGOS]
))

# Recommended algorithms for new setups: slow, salted, made for passwords.
SAFE_PWD_ALGOS = frozenset({"argon2id", "argon2i", "blf-crypt", "sha512-crypt", "sha256-crypt", "pbkdf2"})

# Why every other algorithm is unsafe. They are kept to read the passwords of existing user sources
# (e.g. migrated from SOGo 5), not to be chosen for a new one.
UNSAFE_PWD_ALGOS: dict[str, str] = {
    "none": "passwords stored in clear text",
    "plain": "passwords stored in clear text",
    "sym-aes-128-cbc": "reversible encryption: anyone with the key reads every password",
    "crypt": "depends on each stored hash: without prefix it is DES (only 8 characters count), $1$ is MD5; set the real algorithm (blf-crypt, sha512-crypt) when all hashes use one",
    "md5": "unsalted fast hash, cracked in seconds",
    "ldap-md5": "unsalted fast hash, cracked in seconds",
    "sha": "unsalted fast hash, cracked in seconds",
    "sha256": "unsalted fast hash, cracked quickly",
    "sha512": "unsalted fast hash, cracked quickly",
    "cram-md5": "unsalted MD5 HMAC, cracked in seconds",
    "smd5": "salted but fast hash (MD5), weak against brute force",
    "ssha": "salted but fast hash (SHA-1), weak against brute force",
    "ssha256": "salted but fast hash, weak against brute force",
    "ssha512": "salted but fast hash, weak against brute force",
    "md5-crypt": "MD5 crypt, too fast for today's hardware",
    "scram-sha-1": "SCRAM secret: PBKDF2 with few iterations by default (Dovecot: 4096) and SHA-1",
    "scram-sha-256": "SCRAM secret: PBKDF2 with few iterations by default (Dovecot: 4096); keep it only if the IMAP server needs SCRAM",
}


# Other names of an algorithm, found in the "{SCHEME}" prefix of hashes stored by SOGo 5 or Dovecot:
# name -> (algo, default is_hex). Not accepted in US_PWD_ALGO (use the algo name there).
PWD_ALGO_ALIASES: dict[str, tuple[str, bool]] = {
    "cleartext": ("plain", False),
    "plain-md5": ("md5", True),   # hex MD5 (SOGo 5, Dovecot)
    "argon2": ("argon2i", False),
    "sha1": ("sha", False),       # Dovecot
    "des-crypt": ("crypt", False),  # Dovecot
}


def parse_pwd_algo(value: str) -> tuple[str, bool]:
    """
    Split a password algorithm (setting or "{SCHEME}" prefix) into (algo, is_hex).

    Like SOGo 5, the value is case-insensitive and may end with an encoding:
    ".hex" (hex digest) or ".b64" / ".base64" (base64, the default).
    E.g. "SHA256.HEX" -> ("sha256", True), "ssha.b64" -> ("ssha", False), "PLAIN-MD5" -> ("md5", True).

    :raises ValueError: unknown algorithm, unknown encoding, or hex asked for an algo without hex form
    """
    algo = value.strip().lower()
    encoding = ""
    if "." in algo:
        algo, encoding = algo.rsplit(".", 1)
        if encoding not in ("hex", "b64", "base64"):
            raise ValueError(f"Unsupported password encoding: {encoding!r} in {value!r}")
    algo, is_hex = PWD_ALGO_ALIASES.get(algo, (algo, False))
    if encoding:
        is_hex = encoding == "hex"
    if algo not in _ALGOS:
        raise ValueError(f"Unsupported algorithm: {algo!r}")
    if is_hex and algo not in HEX_ENCODABLE_ALGOS:
        raise ValueError(f"Algorithm {algo!r} has no hex encoding")
    return algo, is_hex


def get_pwd_algo_weakness(value: str) -> str | None:
    """
    Return why a password algorithm setting is unsafe, or None if it is recommended (or unknown).

    :param value: a US_PWD_ALGO value, e.g. "sha256.hex"
    """
    try:
        algo, _ = parse_pwd_algo(value)
    except ValueError:
        return None
    return UNSAFE_PWD_ALGOS.get(algo)


def load_sym_key(key_type: str, key_value: str) -> bytes:
    """
    Load the key of sym-aes-128-cbc from the user source settings (US_SIM_KEY_TYPE / US_SIM_KEY_VALUE).

    * path: key_value is a file, its raw bytes are the key (SOGo 5 keyPath)
    * env: key_value is the name of an environment variable holding the key
    * plain: key_value is the key itself

    :raises ValueError: unknown type, or empty key
    :raises OSError: the key file cannot be read
    """
    if key_type == "path":
        with open(key_value, "rb") as f:
            key = f.read()
    elif key_type == "env":
        key = os.environ.get(key_value, "").encode()
    elif key_type == "plain":
        key = key_value.encode()
    else:
        raise ValueError(f"Unsupported key type: {key_type!r}")
    if not key:
        raise ValueError(f"The sym-aes-128-cbc key ({key_type}) is empty")
    return key


def check_password(password: str, encrypted_pwd: str, default_algo: str, sym_key: bytes | None = None) -> bool:
    """
    Return True if `password` matches `encrypted_pwd`. If the encrypted password
    prepend the algo ("{SSHA}..."), we use it, else we use the default_algo.
    Both may carry an encoding suffix (".hex", ".b64"), see parse_pwd_algo.

    sym_key: the key of sym-aes-128-cbc (see load_sym_key), unused by the other algorithms.

    Raises ValueError if `algo` is not one of the supported schemes.
    Returns False (rather than raising) if the stored hash is malformed
    or otherwise can't be parsed/verified.

    An empty password, given or stored (NULL, "" or a bare "{SCHEME}"), never matches:
    an account without a password in the user source is one nobody may log in with.
    """
    if not password or not encrypted_pwd:
        return False
    #Get algo
    if encrypted_pwd.startswith("{") and "}" in encrypted_pwd:
        split = encrypted_pwd.split("}", 1)
        algo, is_hex = parse_pwd_algo(split[0][1:])
        encrypted_pwd = split[1]
    else:
        algo, is_hex = parse_pwd_algo(default_algo)
    if not encrypted_pwd:
        return False

    if algo == "md5" and encrypted_pwd.startswith("$1$"):
        # Dovecot's {MD5} is an alias of MD5-CRYPT ($1$...), the LDAP one a plain MD5 digest
        algo = "md5-crypt"

    verify_func = _ALGOS[algo]
    if algo == "sym-aes-128-cbc" and not sym_key:
        # A configuration error, not a wrong password: raise it before the try below swallows it
        raise ValueError("sym-aes-128-cbc needs a key: set US_SIM_KEY_TYPE and US_SIM_KEY_VALUE")

    try:
        return verify_func(password, encrypted_pwd, is_hex=is_hex, sym_key=sym_key)
    except Exception:
        # Malformed/unparseable stored hash -> treat as no match, don't crash.

        return False


# --------------------------------------------------------------------------- #
# Write a password (password change)
# --------------------------------------------------------------------------- #

# Verified for existing databases, never written: format unknown before reading a hash (crypt), only 16 bytes of
# the password count (sym-aes-128-cbc), or secrets made for the mail server (cram-md5, scram-*).
UNWRITABLE_PWD_ALGOS = frozenset({"crypt", "sym-aes-128-cbc", "cram-md5", "scram-sha-1", "scram-sha-256"})

# rounds of $5$ and $6$: the default of crypt(3), like SOGo 5 and Dovecot. The hash is checked again at each
# request, with a python implementation: the passlib default (over 500000) would take seconds.
SHA_CRYPT_ROUNDS = 5000

SALT_LEN = 8

_HASH_FUNCS: dict[str, Callable] = {
    "md5": hashlib.md5, "ldap-md5": hashlib.md5, "sha": hashlib.sha1, "sha256": hashlib.sha256, "sha512": hashlib.sha512,
    "smd5": hashlib.md5, "ssha": hashlib.sha1, "ssha256": hashlib.sha256, "ssha512": hashlib.sha512,
}
_SALTED_ALGOS = frozenset({"smd5", "ssha", "ssha256", "ssha512"})

# "{SCHEME}" of userPassword understood by LDAP servers (OpenLDAP names). {SHA256}, {SSHA256}, {SHA512}, {SSHA512}
# need the pw-sha2 module on OpenLDAP, {ARGON2} the argon2 one. No scheme: pbkdf2 (SOGo format) and hex digests.
LDAP_PWD_SCHEMES: dict[str, str] = {
    "plain": "CLEARTEXT", "none": "CLEARTEXT",
    "md5": "MD5", "ldap-md5": "MD5", "smd5": "SMD5", "sha": "SHA", "ssha": "SSHA",
    "sha256": "SHA256", "ssha256": "SSHA256", "sha512": "SHA512", "ssha512": "SSHA512",
    "md5-crypt": "CRYPT", "sha256-crypt": "CRYPT", "sha512-crypt": "CRYPT", "blf-crypt": "CRYPT",
    "argon2i": "ARGON2", "argon2id": "ARGON2",
}


class PasswordTooLongError(ValueError):
    """The algorithm ignores the end of this password (bcrypt: BCRYPT_MAX_BYTES bytes)"""


def _hash_pbkdf2_sha1(password: str) -> str:
    """Legacy SOGo `$1$<salt>$<rounds>$<hex_hash>`, see _check_pbkdf2_sha1"""
    salt = secrets.token_hex(PBKDF2_SALT_LEN // 2)
    derived = hashlib.pbkdf2_hmac("sha1", password.encode(), salt.encode(), PBKDF2_DEFAULT_ROUNDS,
                                  dklen=PBKDF2_KEY_SIZE_SHA1)
    return f"$1${salt}${PBKDF2_DEFAULT_ROUNDS}${derived.hex()}"


_CRYPT_HASHERS: dict[str, Callable[[str], str]] = {
    "md5-crypt":    md5_crypt.hash,
    "sha256-crypt": sha256_crypt.using(rounds=SHA_CRYPT_ROUNDS).hash,
    "sha512-crypt": sha512_crypt.using(rounds=SHA_CRYPT_ROUNDS).hash,
    # $2y$: the prefix known by every bcrypt reader (Dovecot, PHP, libxcrypt). 10 rounds: checked at each request
    "blf-crypt":    bcrypt.using(ident="2y", rounds=10).hash,
    "argon2i":      PasswordHasher(type=Type.I).hash,
    "argon2id":     PasswordHasher(type=Type.ID).hash,
    "pbkdf2":       _hash_pbkdf2_sha1,
}


def is_pwd_algo_writable(value: str, for_ldap: bool = False) -> bool:
    """
    Tell if SOGo can write a password with this US_PWD_ALGO value

    :param value: a US_PWD_ALGO value, e.g. "ssha256.hex"
    :type value: str
    :param for_ldap: True for the userPassword attribute, which needs a scheme known by the LDAP servers
    :type for_ldap: bool
    :rtype: bool
    """
    try:
        algo, is_hex = parse_pwd_algo(value)
    except ValueError:
        return False
    if for_ldap:
        return not is_hex and algo in LDAP_PWD_SCHEMES
    return algo not in UNWRITABLE_PWD_ALGOS


def _hash_password(password: str, algo: str, is_hex: bool) -> str:
    """
    Hash a password, without any "{SCHEME}" prefix

    :raises PasswordTooLongError: bcrypt and more than BCRYPT_MAX_BYTES bytes
    """
    if algo in ("plain", "none"):
        return password
    if algo in _CRYPT_HASHERS:
        if algo == "blf-crypt" and len(password.encode()) > BCRYPT_MAX_BYTES:
            raise PasswordTooLongError(f"bcrypt ignores what comes after {BCRYPT_MAX_BYTES} bytes")
        return _CRYPT_HASHERS[algo](password)
    salt = os.urandom(SALT_LEN) if algo in _SALTED_ALGOS else b""
    raw = _HASH_FUNCS[algo](password.encode() + salt).digest() + salt
    return raw.hex() if is_hex else base64.b64encode(raw).decode()


def encode_password_for_db(password: str, value: str, with_scheme: bool) -> str:
    """
    Password as stored in a SQL user source, read back by check_password

    :param password: the clear password
    :type password: str
    :param value: a US_PWD_ALGO value, e.g. "sha256.hex"
    :type value: str
    :param with_scheme: add the "{SCHEME}" prefix (US_DB_PREPEND_PWD_SCHEME)
    :type with_scheme: bool
    :raises PasswordTooLongError: the algorithm ignores the end of this password
    :raises ValueError: SOGo does not write this algorithm
    :rtype: str
    """
    if not is_pwd_algo_writable(value):
        raise ValueError(f"SOGo does not write passwords with {value!r}")
    algo, is_hex = parse_pwd_algo(value)
    encoded = _hash_password(password, algo, is_hex)
    # Clear text starting with "{": the prefix is needed, or the password would be read as a scheme
    if with_scheme or encoded.startswith("{"):
        # Names also read by Dovecot: its {MD5} is md5-crypt, and it has no {NONE}
        scheme = {"none": "plain", "md5": "ldap-md5"}.get(algo, algo).upper()
        encoded = f"{{{scheme}{'.HEX' if is_hex else ''}}}{encoded}"
    return encoded


def encode_password_for_ldap(password: str, value: str) -> str:
    """
    Password as stored in the userPassword attribute, with the scheme of LDAP_PWD_SCHEMES

    :param password: the clear password
    :type password: str
    :param value: a US_PWD_ALGO value
    :type value: str
    :raises PasswordTooLongError: the algorithm ignores the end of this password
    :raises ValueError: no LDAP scheme for this algorithm
    :rtype: str
    """
    if not is_pwd_algo_writable(value, for_ldap=True):
        raise ValueError(f"No LDAP password scheme for {value!r}")
    algo, _ = parse_pwd_algo(value)
    encoded = _hash_password(password, algo, False)
    if algo in ("plain", "none"):
        # Clear text is stored as is, unless it looks like it has a scheme
        return f"{{CLEARTEXT}}{encoded}" if encoded.startswith("{") else encoded
    return f"{{{LDAP_PWD_SCHEMES[algo]}}}{encoded}"


def samba_nt_hash(password: str) -> str:
    """
    Value of sambaNTPassword: MD4 of the password in UTF-16LE, upper case hex
    """
    nt_hash: str = nthash.hash(password)
    return nt_hash.upper()

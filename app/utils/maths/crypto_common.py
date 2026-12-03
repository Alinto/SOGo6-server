"""
check_password.py

Verify a plaintext password against an encrypted/hashed password, given the
name of the algorithm used to produce the hash.

Requires: passlib
    pip install passlib

Supported algo values (case-insensitive):
    'crypt'         - traditional Unix crypt(3) (DES)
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

md5, ldap-md5, sha, sha256 and sha512 also accept ".hex" (hex digest instead of base64),
e.g. "sha256.hex"; ".b64" / ".base64" means the default base64 (SOGo 5 syntax).

Note: some databases store the hash with a leading "{SCHEME}" prefix
(e.g. "{SSHA}xxxxx"). If present, that prefix wins over the configured algo,
and may also be an alias from SOGo 5 / Dovecot (PWD_ALGO_ALIASES, e.g. {PLAIN-MD5}).

Only SAFE_PWD_ALGOS should be used for new user sources: the others are kept to read legacy
databases, see UNSAFE_PWD_ALGOS.
"""

import base64
import os
import hashlib
import hmac
from typing import Callable

from passlib.hash import des_crypt, md5_crypt, sha256_crypt, sha512_crypt, bcrypt, argon2
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PBKDF2_SALT_LEN = 16
PBKDF2_DEFAULT_ROUNDS = 5000  # only relevant if you ever need to *generate* a hash, not to verify one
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


def _check_salted_hash(password: str, encrypted_pwd: str, hash_func: Callable, digest_size: int) -> bool:
    """Verify a salted {SALGO}-style digest: base64(digest || salt)."""
    raw = _decode_b64(encrypted_pwd.encode())
    digest, salt = raw[:digest_size], raw[digest_size:]
    computed = hash_func(password.encode() + salt).digest()
    return hmac.compare_digest(digest, computed)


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
    if len(parts) != 4 or parts[0] != "" or parts[1] != "1":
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
    "crypt":           lambda p, e, **_: des_crypt.verify(p, e),
    "md5":             lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.md5, is_hex),
    "ldap-md5":        lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.md5, is_hex),
    "md5-crypt":       lambda p, e, **_: md5_crypt.verify(p, e),
    "smd5":            lambda p, e, **_: _check_salted_hash(p, e, hashlib.md5, 16),
    "cram-md5":        lambda p, e, **_: _check_cram_md5(p, e),
    "sha":             lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.sha1, is_hex),
    "ssha":            lambda p, e, **_: _check_salted_hash(p, e, hashlib.sha1, 20),
    "sha256":          lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.sha256, is_hex),
    "sha256-crypt":    lambda p, e, **_: sha256_crypt.verify(p, e),
    "ssha256":         lambda p, e, **_: _check_salted_hash(p, e, hashlib.sha256, 32),
    "sha512":          lambda p, e, is_hex=False, **_: _check_plain_hash(p, e, hashlib.sha512, is_hex),
    "sha512-crypt":    lambda p, e, **_: sha512_crypt.verify(p, e),
    "ssha512":         lambda p, e, **_: _check_salted_hash(p, e, hashlib.sha512, 64),
    # bcrypt only uses the first 72 bytes: SOGo 5 / Dovecot hashed longer passwords truncated,
    # bcrypt >= 5 refuses them instead, so truncate like they did (BCRYPT_MAX_BYTES)
    "blf-crypt":       lambda p, e, **_: bcrypt.verify(p.encode()[:BCRYPT_MAX_BYTES], e),
    "plain":           lambda p, e, **_: hmac.compare_digest(p, e),
    "none":            lambda p, e, **_: hmac.compare_digest(p, e),
    "pbkdf2":          lambda p, e, **_: _check_pbkdf2_sha1(p, e),
    "argon2i":         lambda p, e, **_: argon2.verify(p, e),
    "argon2id":        lambda p, e, **_: argon2.verify(p, e),
    "sym-aes-128-cbc": lambda p, e, sym_key=None, **_: _check_sym_aes_128_cbc(p, e, sym_key),
}

# Algos whose digest can be stored hex encoded instead of base64: "<algo>.hex" (like SOGo 5).
HEX_ENCODABLE_ALGOS = frozenset({"md5", "ldap-md5", "sha", "sha256", "sha512"})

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
    "crypt": "DES crypt: only the first 8 characters count, broken",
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
}


# Other names of an algorithm, found in the "{SCHEME}" prefix of hashes stored by SOGo 5 or Dovecot:
# name -> (algo, default is_hex). Not accepted in US_PWD_ALGO (use the algo name there).
PWD_ALGO_ALIASES: dict[str, tuple[str, bool]] = {
    "cleartext": ("plain", False),
    "plain-md5": ("md5", True),   # hex MD5 (SOGo 5, Dovecot)
    "argon2": ("argon2i", False),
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
    """
    #Get algo
    if encrypted_pwd.startswith("{") and "}" in encrypted_pwd:
        split = encrypted_pwd.split("}", 1)
        algo, is_hex = parse_pwd_algo(split[0][1:])
        encrypted_pwd = split[1]
    else:
        algo, is_hex = parse_pwd_algo(default_algo)

    verify_func = _ALGOS[algo]
    if algo == "sym-aes-128-cbc" and not sym_key:
        # A configuration error, not a wrong password: raise it before the try below swallows it
        raise ValueError("sym-aes-128-cbc needs a key: set US_SIM_KEY_TYPE and US_SIM_KEY_VALUE")

    try:
        return verify_func(password, encrypted_pwd, is_hex=is_hex, sym_key=sym_key)
    except Exception:
        # Malformed/unparseable stored hash -> treat as no match, don't crash.

        return False

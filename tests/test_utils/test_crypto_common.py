"""
Tests for app.utils.maths.crypto_common (password check of the SQL user sources)
"""
import base64
import hashlib
import os

import pytest
import bcrypt as bcrypt_lib
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.utils.maths import crypto_common as cc
from app.utils.maths.crypto_common import (
    PWD_ALGO_CHOICES, SAFE_PWD_ALGOS, UNSAFE_PWD_ALGOS,
    check_password, get_pwd_algo_weakness, load_sym_key, parse_pwd_algo,
)

PWD = "S3cret!pass"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


# --------------------------------------------------------------------------- #
# parse_pwd_algo
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("value, expected", [
    ("sha256", ("sha256", False)),
    ("SHA256.HEX", ("sha256", True)),
    ("ssha.b64", ("ssha", False)),
    ("md5.Base64", ("md5", False)),
    ("PBKDF2", ("pbkdf2", False)),
    # SOGo 5 / Dovecot aliases, with their own default encoding
    ("PLAIN-MD5", ("md5", True)),
    ("plain-md5.b64", ("md5", False)),
    ("cleartext", ("plain", False)),
    ("argon2", ("argon2i", False)),
])
def test_parse_pwd_algo(value, expected):
    assert parse_pwd_algo(value) == expected


@pytest.mark.parametrize("value", ["md4", "whatever", "md5.rot13", "crypt.hex", "blf-crypt.hex"])
def test_parse_pwd_algo_rejects(value):
    with pytest.raises(ValueError):
        parse_pwd_algo(value)


# --------------------------------------------------------------------------- #
# Lists used by the settings
# --------------------------------------------------------------------------- #

def test_choices_match_implemented_algos():
    """The setting accepts exactly the implemented algos (+ .hex variants), never an alias or a typo"""
    for algo in PWD_ALGO_CHOICES:
        parse_pwd_algo(algo)  # does not raise
    assert {"sha.hex", "sha256", "pbkdf2", "ssha", "sym-aes-128-cbc", "md5.hex"} <= set(PWD_ALGO_CHOICES)
    assert "plain-md5" not in PWD_ALGO_CHOICES
    assert all(algo == algo.lower() for algo in PWD_ALGO_CHOICES)


def test_every_algo_is_classified():
    """A new algo must be declared safe or unsafe (with a reason)"""
    assert set(cc._ALGOS) == SAFE_PWD_ALGOS | set(UNSAFE_PWD_ALGOS)
    assert not SAFE_PWD_ALGOS & set(UNSAFE_PWD_ALGOS)


@pytest.mark.parametrize("value, unsafe", [
    ("argon2id", False), ("blf-crypt", False), ("SHA512-CRYPT", False),
    ("plain", True), ("sha256.hex", True), ("SSHA", True), ("whatever", False),
])
def test_get_pwd_algo_weakness(value, unsafe):
    assert (get_pwd_algo_weakness(value) is not None) is unsafe


# --------------------------------------------------------------------------- #
# check_password
# --------------------------------------------------------------------------- #

def _ssha(password: str, salt: bytes, hash_func=hashlib.sha1) -> str:
    return _b64(hash_func(password.encode() + salt).digest() + salt)


@pytest.mark.parametrize("algo, stored", [
    # SOGo 5 "md5" / "sha" are hex: migrated to "md5.hex" / "sha.hex" (was rejected before)
    ("md5.hex", hashlib.md5(PWD.encode()).hexdigest()),
    ("SHA.HEX", hashlib.sha1(PWD.encode()).hexdigest()),
    ("sha256.hex", hashlib.sha256(PWD.encode()).hexdigest()),
    ("sha256", _b64(hashlib.sha256(PWD.encode()).digest())),
    ("ssha", _ssha(PWD, b"saltsalt")),
    ("ssha512", _ssha(PWD, b"0123456789", hashlib.sha512)),
    ("plain", PWD),
    # The "{SCHEME}" prefix wins over the configured algo, aliases included
    ("argon2id", "{PLAIN-MD5}" + hashlib.md5(PWD.encode()).hexdigest()),
    ("argon2id", "{SSHA}" + _ssha(PWD, b"abcd")),
    ("argon2id", "{SHA256.HEX}" + hashlib.sha256(PWD.encode()).hexdigest()),
    ("argon2id", "{CLEARTEXT}" + PWD),
])
def test_check_password(algo, stored):
    assert check_password(PWD, stored, algo) is True
    assert check_password(PWD + "x", stored, algo) is False


def test_check_password_unknown_algo_raises():
    with pytest.raises(ValueError):
        check_password(PWD, "x", "md4")


def _sym_aes(password: str, key: bytes, iv: bytes) -> str:
    """Like SOGo 5: first 16 bytes of the NUL-padded password, AES-128-CBC, $AES-128-CBC$iv$ct"""
    block = password.encode().ljust(16, b"\x00")[:16]
    encryptor = Cipher(algorithms.AES(key[:16]), modes.CBC(iv)).encryptor()
    return f"$AES-128-CBC${_b64(iv)}${_b64(encryptor.update(block) + encryptor.finalize())}"


def test_check_password_sym_aes():
    """Was always False: the check function took an argument that was never passed"""
    key, iv = b"0123456789abcdef", b"fedcba9876543210"
    stored = _sym_aes(PWD, key, iv)
    assert check_password(PWD, stored, "sym-aes-128-cbc", sym_key=key) is True
    assert check_password("other", stored, "sym-aes-128-cbc", sym_key=key) is False
    assert check_password(PWD, stored, "sym-aes-128-cbc", sym_key=b"another_key_1234") is False


def test_check_password_sym_aes_without_key_raises():
    """A missing key is a configuration error, not a wrong password"""
    with pytest.raises(ValueError, match="needs a key"):
        check_password(PWD, "$AES-128-CBC$a$b", "sym-aes-128-cbc")


# --------------------------------------------------------------------------- #
# load_sym_key
# --------------------------------------------------------------------------- #

def test_load_sym_key_path(tmp_path):
    key_file = tmp_path / "key"
    key_file.write_bytes(b"0123456789abcdef\n")
    assert load_sym_key("path", str(key_file)) == b"0123456789abcdef\n"


def test_load_sym_key_env(monkeypatch):
    monkeypatch.setenv("SOGO_TEST_SYM_KEY", "0123456789abcdef")
    assert load_sym_key("env", "SOGO_TEST_SYM_KEY") == b"0123456789abcdef"


def test_load_sym_key_plain():
    assert load_sym_key("plain", "0123456789abcdef") == b"0123456789abcdef"


@pytest.mark.parametrize("key_type, key_value", [("env", "SOGO_TEST_UNSET_KEY"), ("plain", ""), ("vault", "x")])
def test_load_sym_key_errors(key_type, key_value):
    os.environ.pop("SOGO_TEST_UNSET_KEY", None)
    with pytest.raises(ValueError):
        load_sym_key(key_type, key_value)


# --------------------------------------------------------------------------- #
# blf-crypt (bcrypt, needs passlib[bcrypt])
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("ident", ["2a", "2b", "2y"])
def test_check_password_bcrypt(ident):
    """$2y$ is written by SOGo 5 and Dovecot, $2b$ by current libraries"""
    stored = bcrypt_lib.hashpw(PWD.encode(), bcrypt_lib.gensalt(4)).decode().replace("$2b$", f"${ident}$", 1)
    assert check_password(PWD, stored, "blf-crypt") is True
    assert check_password(PWD + "x", stored, "blf-crypt") is False
    assert check_password(PWD, "{BLF-CRYPT}" + stored, "plain") is True


def test_check_password_bcrypt_long_password():
    """bcrypt only uses 72 bytes: a long password hashed truncated (SOGo 5, Dovecot) must still match"""
    long_pwd = "é" * 40 + "rest ignored by bcrypt"   # 80+ bytes in UTF-8
    stored = bcrypt_lib.hashpw(long_pwd.encode()[:72], bcrypt_lib.gensalt(4)).decode()
    assert check_password(long_pwd, stored, "blf-crypt") is True
    assert check_password("é" * 35, stored, "blf-crypt") is False

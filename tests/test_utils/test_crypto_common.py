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


@pytest.mark.parametrize("given, stored, algo", [
    ("", "", "plain"),                       # empty stored password, plain algo: the old hole
    ("", None, "plain"),                     # NULL column
    ("", "{PLAIN}", "argon2id"),             # bare scheme prefix
    ("", "{CLEARTEXT}", "plain"),
    ("", hashlib.md5(b"").hexdigest(), "md5"),  # hash of the empty string
    (PWD, "", "plain"),                      # a typed password against an empty one
])
def test_check_password_empty_never_matches(given, stored, algo):
    assert check_password(given, stored, algo) is False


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


# --------------------------------------------------------------------------- #
# Dovecot formats: real "doveadm pw -s <scheme> -p 'S3cret!pass'" output, Dovecot 2.4.1
# --------------------------------------------------------------------------- #

DOVECOT_HASHES = {
    "CRYPT (bcrypt, the doveadm default)": "{CRYPT}$2y$05$LsiPvsRsP8ovvQifI3kmU.0KXOpAIxYAki9cptlzAQXuLjHnnoLoa",
    "SHA512-CRYPT": "{SHA512-CRYPT}$6$Hc6SVfApQEBZVdxp$WogeQhMtNZNJsk9n5HZ3x6t1EjEESWS1SqRSlgvU89bhi4nsoGm9eJW4eanP7vLoJJiYUQVWSKVpL69fekCHJ/",
    "SHA256-CRYPT": "{SHA256-CRYPT}$5$oXizJEoKjmFTread$eybbbAxlbFiwfSo1xm4PF6T8l6PM6E4.Bgw5TKQR42B",
    "BLF-CRYPT": "{BLF-CRYPT}$2y$05$zrvimpCQ0tfaTKx9r.nJOO3hcZK4tQeDqqjLuxvPu1b4Kp8ecDPYy",
    "MD5-CRYPT": "{MD5-CRYPT}$1$p9GCocPK$4r/GpqprAfYqSHhZHJcm6/",
    "MD5 (= MD5-CRYPT for Dovecot)": "{MD5}$1$Yi.l70jk$5wSDCIbTBjqlbTZYhl3Mz/",
    "DES-CRYPT": "{DES-CRYPT}hvcbLPLWqwx.k",
    "SCRAM-SHA-1": "{SCRAM-SHA-1}4096,ZInCr/6BME1sFprie2CBUg==,uzgy4iLb5NARAd7aYrSOm8SgabE=,4fHT08TUQbQEu/rmag+UEIA2DJU=",
    "SCRAM-SHA-256": "{SCRAM-SHA-256}4096,Ux3flScD5SneHdQMS+0zlw==,/zZ57RQDqcvu7jE5HemHBxDKTlWFErd/pY9G78Mwtio=,"
                     "wHDwhVkHuZsBbFEpFjY1iPHEeLkQBQ6KFdOOW94r96w=",
    "PBKDF2": "{PBKDF2}$1$ZylJTIPzEB8da8q7$5000$343ee576f44a04b69ddc31df10e52a8c61fcaba3",
    "SSHA": "{SSHA}xuJH8YFHGcWnf8L00cLSpPN/BTtQe6oP",
    "SSHA.HEX": "{SSHA.HEX}8d666a971148d6b8a432d4e8933562b8edada555e53e7381",
    "SSHA256.HEX": "{SSHA256.HEX}e139ff3dba8afc7cb290cce5d520f1be02a9f32e7aeb3b8e1d63bfbeee3f1e32d0187862",
    "SHA1": "{SHA1}r5d6QT1E43R0kFy6l3TG5pZhzv8=",
    "ARGON2ID": "{ARGON2ID}$argon2id$v=19$m=65536,t=3,p=1$Qu5vqQs5WlmKCbes6L8G5Q$VtYFab2jN8M2lWKoQj9VeYW9lGNsZSfYKOK5r7d5uTI",
}


@pytest.mark.parametrize("stored", DOVECOT_HASHES.values(), ids=DOVECOT_HASHES.keys())
def test_check_password_dovecot_formats(stored):
    """A SQL table shared with Dovecot: the {SCHEME} prefix decides, whatever US_PWD_ALGO says"""
    assert check_password(PWD, stored, "argon2id") is True
    assert check_password("x" + PWD, stored, "argon2id") is False  # differs in the first 8 chars (DES only uses 8)


@pytest.mark.parametrize("stored", [
    "$2y$05$LsiPvsRsP8ovvQifI3kmU.0KXOpAIxYAki9cptlzAQXuLjHnnoLoa",
    "$6$Hc6SVfApQEBZVdxp$WogeQhMtNZNJsk9n5HZ3x6t1EjEESWS1SqRSlgvU89bhi4nsoGm9eJW4eanP7vLoJJiYUQVWSKVpL69fekCHJ/",
    "$1$p9GCocPK$4r/GpqprAfYqSHhZHJcm6/",
    "hvcbLPLWqwx.k",
])
def test_crypt_picks_the_format_from_the_hash(stored):
    """US_PWD_ALGO = crypt without prefix: like libc crypt() in SOGo 5, the hash prefix gives the format"""
    assert check_password(PWD, stored, "crypt") is True
    assert check_password("x" + PWD, stored, "crypt") is False  # differs in the first 8 chars (DES only uses 8)


def test_crypt_unsupported_format_logs_and_refuses(caplog):
    """yescrypt ($y$) is not supported: never matches, and says why in the logs"""
    with caplog.at_level("WARNING"):
        assert check_password(PWD, "$y$j9T$abcdefgh$0123456789", "crypt") is False
    assert "Unsupported crypt() password format y" in caplog.text


def test_dovecot_cram_md5_is_refused_clearly():
    """Dovecot {HMAC-MD5} stores MD5 internal states, not supported: an error, not a silent 'wrong password'"""
    with pytest.raises(ValueError, match="Unsupported algorithm"):
        check_password(PWD, "{HMAC-MD5}49148f4aecee3c89e3f652489ef88a2ddcddb8511d2280d15ac6b65e179db552", "plain")


@pytest.mark.parametrize("value, expected", [
    ("SHA1", ("sha", False)), ("DES-CRYPT", ("crypt", False)),
    ("ssha.hex", ("ssha", True)), ("SSHA512.HEX", ("ssha512", True)),
    ("SCRAM-SHA-256", ("scram-sha-256", False)),
])
def test_parse_pwd_algo_dovecot_names(value, expected):
    assert parse_pwd_algo(value) == expected


def test_pbkdf2_sogo_dovecot_format():
    """$1$<salt>$<rounds>$<hex sha1>: was always refused (wrong part count in the parser)"""
    stored = "$1$ZylJTIPzEB8da8q7$5000$343ee576f44a04b69ddc31df10e52a8c61fcaba3"
    assert check_password(PWD, stored, "pbkdf2") is True
    assert check_password("x" + PWD, stored, "pbkdf2") is False
    assert check_password(PWD, "$1$ZylJTIPzEB8da8q7$notanumber$00", "pbkdf2") is False


# --------------------------------------------------------------------------- #
# Write a password (password change)
# --------------------------------------------------------------------------- #

WRITABLE = [algo for algo in PWD_ALGO_CHOICES if cc.is_pwd_algo_writable(algo)]


def test_writable_algos():
    refused = {"crypt", "sym-aes-128-cbc", "cram-md5", "scram-sha-1", "scram-sha-256"}
    assert set(PWD_ALGO_CHOICES) - set(WRITABLE) == refused
    assert not cc.is_pwd_algo_writable("whatever")


@pytest.mark.parametrize("with_scheme", [True, False])
@pytest.mark.parametrize("algo", WRITABLE)
def test_encode_for_db_read_back(algo, with_scheme):
    for password in ("Été 1!", "{abc}x"):
        encoded = cc.encode_password_for_db(password, algo, with_scheme)
        assert check_password(password, encoded, algo)
        assert not check_password(password + "x", encoded, algo)
        assert encoded.startswith("{") or not with_scheme


def test_encode_for_db_scheme_names():
    """Names read by Dovecot too"""
    assert cc.encode_password_for_db("x", "none", True) == "{PLAIN}x"
    assert cc.encode_password_for_db("x", "md5", True).startswith("{LDAP-MD5}")
    assert cc.encode_password_for_db("x", "ssha256.hex", True).startswith("{SSHA256.HEX}")
    assert cc.encode_password_for_db("x", "blf-crypt", False).startswith("$2y$")


@pytest.mark.parametrize("algo", sorted(cc.UNWRITABLE_PWD_ALGOS))
def test_encode_refuses_unwritable(algo):
    with pytest.raises(ValueError):
        cc.encode_password_for_db("x", algo, False)


@pytest.mark.parametrize("encode", [lambda p: cc.encode_password_for_db(p, "blf-crypt", False),
                                    lambda p: cc.encode_password_for_ldap(p, "blf-crypt")])
def test_bcrypt_refuses_more_than_72_bytes(encode):
    encode("é" * 36)
    with pytest.raises(cc.PasswordTooLongError):
        encode("é" * 37)


@pytest.mark.parametrize("algo, prefix", [
    ("ssha", "{SSHA}"), ("sha512-crypt", "{CRYPT}$6$"), ("blf-crypt", "{CRYPT}$2y$"), ("argon2id", "{ARGON2}$argon2id$"),
])
def test_encode_for_ldap(algo, prefix):
    encoded = cc.encode_password_for_ldap("secret", algo)
    assert encoded.startswith(prefix)
    assert check_password("secret", encoded.split("}", 1)[1], algo)


def test_encode_for_ldap_clear_text():
    assert cc.encode_password_for_ldap("secret", "plain") == "secret"
    assert cc.encode_password_for_ldap("{a}b", "plain") == "{CLEARTEXT}{a}b"


@pytest.mark.parametrize("algo", ["pbkdf2", "ssha.hex", "crypt"])
def test_encode_for_ldap_without_scheme(algo):
    with pytest.raises(ValueError):
        cc.encode_password_for_ldap("secret", algo)


def test_samba_nt_hash():
    # Well known value of "password"
    assert cc.samba_nt_hash("password") == "8846F7EAEE8FB117AD06BDD830B7586C"

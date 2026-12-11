"""
Unit tests for ProviderTotp: RFC 6238 vectors, accepted previous / next codes, replay protection.
"""
import hashlib
from urllib.parse import urlparse, parse_qs

import pyotp
import pytest

from app.module.auth.mfa import ProviderTotp as totp_module
from app.module.auth.mfa.MfaCrypto import MfaCrypto
from app.module.auth.mfa.MfaProvider import MfaContext
from app.module.auth.mfa.ProviderTotp import ProviderTotp, TOTP_PERIOD
from app.utils.exceptions import BugException
from app.utils import errors as err

from tests._mfa_fakes import FakeCache, FakeProcess, auth_settings, totp_code

#RFC 6238 appendix B, SHA-1 seed "12345678901234567890"
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
RFC_VECTORS = [
    (59, "94287082"),
    (1111111109, "07081804"),
    (1111111111, "14050471"),
    (1234567890, "89005924"),
    (2000000000, "69279037"),
    (20000000000, "65353130"),
]


@pytest.fixture
def cache():
    return FakeCache()


@pytest.fixture
def crypto():
    return MfaCrypto(FakeProcess())


@pytest.fixture
def provider(cache, crypto):
    ctx = MfaContext(uid="alice@example.com", mail="alice@example.com", auth_settings=auth_settings(issuer="My SOGo"))
    return ProviderTotp(ctx, cache, crypto)


#Defaults of SOGO_D_LOGIN_MFA_TOTP_PREVIOUS_CODES / SOGO_D_LOGIN_MFA_TOTP_NEXT_CODES
PREVIOUS = 1
NEXT = 1
#Start of a step: STEP_START % TOTP_PERIOD == 0
STEP_START = 1_700_000_010


def make_provider(cache, crypto, previous=PREVIOUS, next_=NEXT):
    ctx = MfaContext(uid="alice@example.com", mail="alice@example.com",
                     auth_settings=auth_settings(SOGO_D_LOGIN_MFA_TOTP_PREVIOUS_CODES=previous,
                                                 SOGO_D_LOGIN_MFA_TOTP_NEXT_CODES=next_))
    return ProviderTotp(ctx, cache, crypto)


def freeze_time(monkeypatch, at: float):
    monkeypatch.setattr(totp_module.time, "time", lambda: at)


@pytest.mark.parametrize("at,expected", RFC_VECTORS)
def test_rfc6238_vectors_8_digits(at, expected):
    """pyotp with SHA-1 gives the RFC 6238 vectors."""
    assert pyotp.TOTP(RFC_SECRET, digits=8).at(at) == expected


@pytest.mark.parametrize("at,expected", RFC_VECTORS)
def test_verify_rfc6238_vectors_6_digits(monkeypatch, provider, crypto, at, expected):
    """The provider accepts the last 6 digits of the RFC vectors."""
    freeze_time(monkeypatch, at)
    method = {"provider": "totp", "secret": crypto.encrypt(RFC_SECRET)}
    assert provider.verify(method, {}, expected[-6:]) is True


@pytest.mark.parametrize("previous, next_, offset, accepted", [
    #Defaults: current, previous and next code
    (PREVIOUS, NEXT, 0, True),
    (PREVIOUS, NEXT, -1, True),
    (PREVIOUS, NEXT, 1, True),
    (PREVIOUS, NEXT, -2, False),
    (PREVIOUS, NEXT, 2, False),
    #Previous code only
    (1, 0, -1, True),
    (1, 0, 1, False),
    #0 / 0: only the current code
    (0, 0, 0, True),
    (0, 0, -1, False),
    (0, 0, 1, False),
    #Two previous codes
    (2, 0, -2, True),
    (2, 0, -3, False),
    #Next codes
    (0, 1, 1, True),
    (0, 1, 2, False),
    (0, 1, -1, False),
    (2, 2, 2, True),
    (2, 2, -2, True),
    (2, 2, 3, False),
    (2, 2, -3, False),
])
@pytest.mark.parametrize("seconds_in_step", [0, 29])
def test_verify_accepted_codes(monkeypatch, cache, crypto, previous, next_, offset, accepted, seconds_in_step):
    """Accepted: the current code, `previous` codes before it and `next_` codes after it, anywhere in the step."""
    provider = make_provider(cache, crypto, previous, next_)
    freeze_time(monkeypatch, STEP_START + seconds_in_step)
    method = {"provider": "totp", "secret": crypto.encrypt(RFC_SECRET)}
    code = totp_code(RFC_SECRET, STEP_START + offset * TOTP_PERIOD)
    assert provider.verify(method, {}, code) is accepted


def test_verify_without_auth_settings_uses_defaults(monkeypatch, cache, crypto):
    provider = ProviderTotp(MfaContext(uid="alice@example.com", mail="alice@example.com", auth_settings=None),
                            cache, crypto)
    method = {"provider": "totp", "secret": crypto.encrypt(RFC_SECRET)}
    freeze_time(monkeypatch, STEP_START)
    assert provider.verify(method, {}, totp_code(RFC_SECRET, STEP_START - TOTP_PERIOD)) is True
    assert provider.verify(method, {}, totp_code(RFC_SECRET, STEP_START + TOTP_PERIOD)) is True
    assert provider.verify(method, {}, totp_code(RFC_SECRET, STEP_START - 2 * TOTP_PERIOD)) is False
    assert provider.verify(method, {}, totp_code(RFC_SECRET, STEP_START + 2 * TOTP_PERIOD)) is False


def test_verify_refuses_replay(monkeypatch, provider, crypto):
    now = 1_700_000_015
    freeze_time(monkeypatch, now)
    method = {"provider": "totp", "secret": crypto.encrypt(RFC_SECRET)}
    code = totp_code(RFC_SECRET, now)
    assert provider.verify(method, {}, code) is True
    assert provider.verify(method, {}, code) is False


@pytest.mark.parametrize("previous, next_", [(0, 0), (PREVIOUS, NEXT), (2, 0), (0, 2), (2, 2)])
def test_replay_marker_ttl_covers_window(monkeypatch, cache, crypto, previous, next_):
    """The marker lives as long as the code can be accepted: one step plus the previous and next ones."""
    provider = make_provider(cache, crypto, previous, next_)
    now = 1_700_000_015
    freeze_time(monkeypatch, now)
    method = {"provider": "totp", "secret": crypto.encrypt(RFC_SECRET)}
    provider.verify(method, {}, totp_code(RFC_SECRET, now))
    assert list(cache.ttls.values()) == [TOTP_PERIOD * (previous + next_ + 1)]


def test_next_code_replay_refused(monkeypatch, cache, crypto):
    """A next code accepted early can't be used again once its step has come."""
    provider = make_provider(cache, crypto, PREVIOUS, 1)
    method = {"provider": "totp", "secret": crypto.encrypt(RFC_SECRET)}
    code = totp_code(RFC_SECRET, STEP_START + TOTP_PERIOD)
    freeze_time(monkeypatch, STEP_START + 29)
    assert provider.verify(method, {}, code) is True
    freeze_time(monkeypatch, STEP_START + TOTP_PERIOD)
    assert provider.verify(method, {}, code) is False


def test_previous_code_replay_refused(monkeypatch, provider, crypto):
    """The previous code accepted once can't be used again."""
    freeze_time(monkeypatch, STEP_START + 5)
    method = {"provider": "totp", "secret": crypto.encrypt(RFC_SECRET)}
    previous = totp_code(RFC_SECRET, STEP_START - TOTP_PERIOD)
    assert provider.verify(method, {}, previous) is True
    assert provider.verify(method, {}, previous) is False


def test_same_step_for_another_secret_is_not_a_replay(monkeypatch, provider, crypto):
    """A code of the current method then a code of the new method at the same step are both accepted."""
    now = 1_700_000_015
    freeze_time(monkeypatch, now)
    other_secret = pyotp.random_base32(32)
    current = {"provider": "totp", "secret": crypto.encrypt(RFC_SECRET)}
    new = {"provider": "totp", "secret": crypto.encrypt(other_secret)}
    assert provider.verify(current, {}, totp_code(RFC_SECRET, now)) is True
    assert provider.verify(new, {}, totp_code(other_secret, now)) is True


@pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "12 456", None, 123456])
def test_verify_refuses_bad_format(monkeypatch, provider, crypto, code):
    freeze_time(monkeypatch, 59)
    method = {"provider": "totp", "secret": crypto.encrypt(RFC_SECRET)}
    assert provider.verify(method, {}, code) is False


def test_verify_unreadable_secret_raises(provider):
    method = {"provider": "totp", "secret": "not-a-fernet-token"}
    with pytest.raises(BugException) as exc:
        provider.verify(method, {}, "123456")
    assert exc.value.error == err.ERROR_MFA_SECRET_UNREADABLE


def test_begin_enrollment_returns_uri_and_encrypted_pending(provider, crypto):
    public, pending = provider.begin_enrollment()

    secret = public["secret"]
    assert len(secret) == 32
    assert public["provider"] == "totp"
    assert pending["provider"] == "totp"
    assert pending["secret"] != secret
    assert crypto.decrypt(pending["secret"]) == secret

    uri = urlparse(public["otpauth_uri"])
    assert uri.scheme == "otpauth"
    assert uri.netloc == "totp"
    assert "alice%40example.com" in uri.path or "alice@example.com" in uri.path
    query = parse_qs(uri.query)
    assert query["secret"] == [secret]
    assert query["issuer"] == ["My SOGo"]


def test_begin_enrollment_generates_a_new_secret_each_time(provider):
    first, _ = provider.begin_enrollment()
    second, _ = provider.begin_enrollment()
    assert first["secret"] != second["secret"]


def test_confirm_enrollment_good_code_then_same_code_refused_at_login(monkeypatch, provider):
    now = 1_700_000_015
    freeze_time(monkeypatch, now)
    public, pending = provider.begin_enrollment()
    code = totp_code(public["secret"], now)

    method = provider.confirm_enrollment(pending, code)
    assert method == {"provider": "totp", "secret": pending["secret"], "period": 30, "digits": 6, "algorithm": "SHA1"}
    #The confirmation code can't be reused to log in
    assert provider.verify(method, {}, code) is False


def test_confirm_enrollment_wrong_code(monkeypatch, provider):
    freeze_time(monkeypatch, 1_700_000_015)
    #A code computed for a time far away is always wrong
    public, pending = provider.begin_enrollment()
    assert provider.confirm_enrollment(pending, totp_code(public["secret"], 1_000_000_000)) is None


def test_start_challenge_is_noop(provider):
    assert provider.start_challenge({"provider": "totp"}) == {}


def test_crypto_key_differs_from_session_key(crypto):
    """The MFA key is derived: a token of the session Fernet key can't be read."""
    from base64 import urlsafe_b64encode
    from cryptography.fernet import Fernet
    session_fernet = Fernet(urlsafe_b64encode(FakeProcess.SOGO_P_VOUCHER_SECRET.encode()))
    token = session_fernet.encrypt(b"secret").decode()
    with pytest.raises(BugException):
        crypto.decrypt(token)


# ---------- parameters stored in the method ----------

def test_enrollment_stores_parameters(provider):
    public, pending = provider.begin_enrollment()
    assert (pending["period"], pending["digits"], pending["algorithm"]) == (30, 6, "SHA1")
    query = parse_qs(urlparse(public["otpauth_uri"]).query)
    assert query.get("period", ["30"]) == ["30"]


def test_verify_uses_stored_parameters(monkeypatch, provider, crypto, cache):
    """A method enrolled with other parameters keeps working if the defaults change."""
    now = 1_700_000_015
    freeze_time(monkeypatch, now)
    secret = pyotp.random_base32(32)
    method = {"provider": "totp", "secret": crypto.encrypt(secret), "period": 60, "digits": 8, "algorithm": "SHA256"}
    code = pyotp.TOTP(secret, digits=8, interval=60, digest=hashlib.sha256).at(now)
    assert provider.verify(method, {}, code) is True
    #The replay mark lives as long as the code can be accepted with this period
    assert list(cache.ttls.values()) == [60 * (PREVIOUS + NEXT + 1)]
    #A 6 digit code of the default parameters is refused for this method
    assert provider.verify(method, {}, totp_code(secret, now)) is False


def test_method_without_parameters_uses_defaults(monkeypatch, provider, crypto):
    now = 1_700_000_015
    freeze_time(monkeypatch, now)
    secret = pyotp.random_base32(32)
    method = {"provider": "totp", "secret": crypto.encrypt(secret)}
    assert provider.verify(method, {}, totp_code(secret, now)) is True


# ---------- dedicated MFA key ----------

class KeyProcess(FakeProcess):
    def __init__(self, key="", previous="", voucher=None):
        self.SOGO_P_MFA_KEY = key
        self.SOGO_P_MFA_KEY_PREVIOUS = previous
        if voucher is not None:
            self.SOGO_P_VOUCHER_SECRET = voucher


def test_mfa_key_independent_from_voucher_secret():
    token = MfaCrypto(KeyProcess(key="k" * 32, voucher="a" * 32)).encrypt("SECRET")
    #The voucher secret is rotated: the MFA secrets stay readable
    assert MfaCrypto(KeyProcess(key="k" * 32, voucher="b" * 32)).decrypt(token) == "SECRET"


def test_mfa_key_rotation():
    old_token = MfaCrypto(KeyProcess(key="o" * 32)).encrypt("OLD")
    rotated = MfaCrypto(KeyProcess(key="n" * 32, previous="x" * 32 + ", " + "o" * 32))
    assert rotated.decrypt(old_token) == "OLD"
    #New secrets are encrypted with the new key only
    new_token = rotated.encrypt("NEW")
    assert MfaCrypto(KeyProcess(key="n" * 32)).decrypt(new_token) == "NEW"
    with pytest.raises(BugException):
        MfaCrypto(KeyProcess(key="o" * 32)).decrypt(new_token)


def test_mfa_key_lost_secret_unreadable():
    token = MfaCrypto(KeyProcess(key="o" * 32)).encrypt("OLD")
    with pytest.raises(BugException) as exc:
        MfaCrypto(KeyProcess(key="n" * 32)).decrypt(token)
    assert exc.value.error == err.ERROR_MFA_SECRET_UNREADABLE

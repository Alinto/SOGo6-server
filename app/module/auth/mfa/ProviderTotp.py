from __future__ import annotations
import hashlib
import hmac
import time

import pyotp

from app.config.settings.DomainSettings import AuthSettingsObj
from app.module.auth.mfa.MfaProvider import MfaProvider
from app.utils import constants as cs


#Constants on purpose (not settings): changing them after enrollments breaks every code,
#and Google/Microsoft Authenticator handle non standard values badly.
#The values used at enrollment are stored in the method, so changing them later only affects new enrollments.
TOTP_PERIOD = 30          #RFC 6238 time step, in seconds
TOTP_DIGITS = 6
TOTP_ALGORITHM = "SHA1"
TOTP_SECRET_LENGTH = 32   #base32 chars = 160 bits (RFC 4226)

_DIGESTS = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256, "SHA512": hashlib.sha512}


def ttl_totp_used(period: int, previous_codes: int, next_codes: int) -> int:
    """
    A used step must stay marked as long as it can be accepted: the code of step s is accepted
    from the start of step s - next_codes to the end of step s + previous_codes
    """
    return period * (previous_codes + next_codes + 1)

class ProviderTotp(MfaProvider):
    """
    TOTP (RFC 6238): SHA-1, 6 digits, 30 s period.
    Accepted: the code of the current step, the SOGO_D_LOGIN_MFA_TOTP_PREVIOUS_CODES previous ones
    and the SOGO_D_LOGIN_MFA_TOTP_NEXT_CODES next ones.

    Stored method: {"provider": "totp", "secret": <Fernet token of the base32 secret>,
                    "period": 30, "digits": 6, "algorithm": "SHA1", ...}
    A method without period/digits/algorithm uses the defaults.
    """
    id = "totp"
    requires_enrollment = True

    def begin_enrollment(self) -> tuple[dict, dict]:
        """
        Generate a new secret and the otpauth:// URI the frontend turns into a QR code.
        The secret is returned in clear only here, for manual entry.
        """
        secret = pyotp.random_base32(TOTP_SECRET_LENGTH)
        issuer: str = getattr(self.ctx.auth_settings, "SOGO_D_LOGIN_MFA_TOTP_ISSUER", "SOGo") or "SOGo"
        params = {"period": TOTP_PERIOD, "digits": TOTP_DIGITS, "algorithm": TOTP_ALGORITHM}
        uri = self._totp(secret, params).provisioning_uri(name=self.ctx.mail or self.ctx.uid, issuer_name=issuer)
        pending = {"provider": self.id, "secret": self.crypto.encrypt(secret), **params}
        public = {"provider": self.id, "otpauth_uri": uri, "secret": secret}
        return public, pending

    def confirm_enrollment(self, pending: dict, code: str) -> dict | None:
        """
        One valid code confirms the secret. The step is marked as used, so the same code
        can't be used to log in.
        """
        if not self._verify_encrypted_secret(pending, code):
            return None
        return {"provider": self.id, "secret": pending["secret"], **self._params(pending)}

    def start_challenge(self, method: dict) -> dict:
        """
        Nothing to send for TOTP
        """
        return {}

    def verify(self, method: dict, challenge: dict, code: str) -> bool:
        """
        Check the code against the stored secret, with replay protection
        """
        return self._verify_encrypted_secret(method, code)

    def _accepted_codes(self) -> tuple[int, int]:
        """
        Number of previous and next codes accepted (domain settings), defaults without auth settings
        """
        settings = self.ctx.auth_settings
        previous_codes = getattr(settings, "SOGO_D_LOGIN_MFA_TOTP_PREVIOUS_CODES",
                                 AuthSettingsObj.SOGO_D_LOGIN_MFA_TOTP_PREVIOUS_CODES)
        next_codes = getattr(settings, "SOGO_D_LOGIN_MFA_TOTP_NEXT_CODES",
                             AuthSettingsObj.SOGO_D_LOGIN_MFA_TOTP_NEXT_CODES)
        return max(0, int(previous_codes)), max(0, int(next_codes))

    @staticmethod
    def _params(method: dict) -> dict:
        """
        TOTP parameters of a stored (or pending) method, defaults if absent
        """
        algorithm = str(method.get("algorithm") or TOTP_ALGORITHM).upper()
        if algorithm not in _DIGESTS:
            algorithm = TOTP_ALGORITHM
        return {"period": int(method.get("period") or TOTP_PERIOD),
                "digits": int(method.get("digits") or TOTP_DIGITS),
                "algorithm": algorithm}

    @staticmethod
    def _totp(secret: str, params: dict) -> pyotp.TOTP:
        return pyotp.TOTP(secret, digits=params["digits"], interval=params["period"],
                          digest=_DIGESTS[params["algorithm"]])

    def _verify_encrypted_secret(self, method: dict, code: str) -> bool:
        """
        Accepted steps: the current one, then the previous_codes previous ones, then the next_codes next ones.
        pyotp's verify() / verify_and_get_timecode() can't do it: their valid_window is symmetric
        (as many next codes as previous ones).
        So loop over the accepted steps and use pyotp only to compute each code.

        The used step is marked in the cache with SET NX: if two requests send the same code
        at the same time, only one is accepted.
        The key includes a fingerprint of the encrypted secret so that a code of the current method
        and a code of a new method (being enrolled) at the same step don't collide.

        :param method: stored or pending method: Fernet token of the base32 secret and TOTP parameters
        :type method: dict
        :param code: code given by the user
        :type code: str
        :return: True if the code is valid and was never used
        :rtype: bool
        """
        params = self._params(method)
        period: int = params["period"]
        if not isinstance(code, str) or len(code) != params["digits"] or not code.isdigit():
            return False

        encrypted_secret: str = method["secret"]
        totp = self._totp(self.crypto.decrypt(encrypted_secret), params)
        previous_codes, next_codes = self._accepted_codes()
        current_step = int(time.time()) // period
        steps = [current_step,
                 *range(current_step - 1, current_step - previous_codes - 1, -1),
                 *range(current_step + 1, current_step + next_codes + 1)]
        for step in steps:
            if hmac.compare_digest(totp.at(step * period), code):
                used_key = f"{cs.MFA_TOTP_USED_PREFIX}{self.ctx.uid}:{self.crypto.fingerprint(encrypted_secret)}:{step}"
                return self.cache.set(used_key, "1", ttl_totp_used(period, previous_codes, next_codes), nx=True)
        return False

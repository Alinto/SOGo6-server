
from typing import Any, Type
from cryptography.fernet import Fernet, InvalidToken
from base64 import urlsafe_b64decode, urlsafe_b64encode
from json import loads as js_loads, dumps as js_dumps, JSONDecodeError
from uuid import uuid4
import time

from app.auth.User import User, UserAnonymous
from app.auth.voucher.Voucher import Voucher
from app.config.settings.ProcessSetting import ProcessSetting
from app.config.settings.DomainSettings import AuthSettingsObj
from app.service import sogo_cache
from app.utils.dynamic_import import import_and_get_class
from app.utils.exceptions import RequestException, AggravatedException, BugException
from app.utils import constants as cs
from app.utils import redis_keys as rk
from app.utils.logger.logger import logger, logger_auth
from app.utils.maths.sogo_hash import get_unique_token
from app.utils.strings import string_to_sort_score


class VoucherUserService:
    """
    Class that can generate a user session and the associated user, ot get the user session from
    a voucher
    """

    def __init__(self, process_settings:ProcessSetting):
        self.process_settings = process_settings

        secret = self.process_settings.SOGO_P_VOUCHER_SECRET
        if len(secret) != 32:
            raise AggravatedException("SOGO_P_VOUCHER_SECRET is not 32 char long")
        key = urlsafe_b64encode(secret.encode("utf-8"))
        self.fernet_session = Fernet(key)

    def generate_voucher_from_user(self, user:User) -> Any:
        """
        Generate the user session and the voucher from a user

        :param user: _description_
        :type user: User
        :raises BugException: _description_
        :raises BugException: _description_
        :return: _description_
        :rtype: Any
        """

        #Generate, encrypt and store user_session in redis
        user_session_sensitive_data = js_dumps(user.get_user_session())
        user_session_id = str(uuid4())
        user_session_key = get_unique_token(32)
        try:
            session_fernet = Fernet(urlsafe_b64encode(user_session_key.encode("utf-8")))
            sensitive_data = session_fernet.encrypt(user_session_sensitive_data.encode("utf-8"))
        except (ValueError,InvalidToken) as e:
            raise BugException("Cannot encrypt user session") from e

        user_session = {
            cs.USER_UID: user.uid,
            cs.USER_DOMAIN: user.domain,
            cs.SESSION_SENSITIVE: sensitive_data,
            cs.SESSION_LAST_SEEN: int(time.time())
        }
        cache = sogo_cache()
        cache.hashset(f"{rk.USER_SESSION}{user_session_id}", user_session, cs.TTL_1D)
        # Index the session in the sorted set so that we can paginate / sort
        # active sessions by last-activity without scanning all keys.
        cache.zset_add(
            cs.ZSET_USER_SESSIONS_ACTIVITY,
            f"{rk.USER_SESSION}{user_session_id}",
            int(time.time()),
        )
        # Index the session by uid score so that sessions can be sorted / filtered by uid.
        cache.zset_add(
            cs.ZSET_USER_SESSIONS_UID,
            f"{rk.USER_SESSION}{user_session_id}",
            string_to_sort_score(user.uid),
        )
        # Index the session by domain score so that sessions can be sorted / filtered by domain.
        cache.zset_add(
            cs.ZSET_USER_SESSIONS_DOMAIN,
            f"{rk.USER_SESSION}{user_session_id}",
            string_to_sort_score(user.domain),
        )
        cache.close()

        #Generate the voucher
        voucher_payload = user.get_voucher_payload()
        voucher_session_token_raw = f"{user_session_id}:{user_session_key}"
        try:
            voucher_session_token = self.fernet_session.encrypt(voucher_session_token_raw.encode("utf-8"))
        except (ValueError,InvalidToken) as e:
            raise BugException("Cannot encrypt vouhcer_session_token") from e 
        voucher_payload[cs.SESSION_KEY] = voucher_session_token.decode("utf-8")

        #If we were allowing different voucher type, here will be the settings
        voucher_type = "JWTVoucher"
        voucher_class: Type[Voucher] = import_and_get_class("app.auth.voucher", voucher_type)

        #Instantiate the voucher
        needed_data = voucher_class.get_needed_parameters_to_instantiate()
        kargs = {}
        for kind, (param_name, arg_name) in needed_data.items():
            if kind == "process_settings":
                kargs[arg_name] = self.process_settings[param_name]
        voucher = voucher_class(**kargs)
        voucher_data = voucher.create_voucher(voucher_payload, cs.TTL_1D)

        return voucher_data

    def get_redis_session_key_from_voucher(self, voucher_data: Any) -> str:
        """
        Extract the Redis session key from a voucher without loading the full user session.

        :param voucher_data: The raw voucher data (e.g. JWT token string)
        :type voucher_data: Any
        :raises RequestException: If the voucher is invalid, expired, or cannot be decrypted
        :return: Redis key for the session (``user_session:<session_id>``)
        :rtype: str
        """
        voucher_type = "JWTVoucher"
        voucher_class: Type[Voucher] = import_and_get_class("app.auth.voucher", voucher_type)

        needed_data = voucher_class.get_needed_parameters_to_instantiate()
        kargs = {}
        for kind, (param_name, arg_name) in needed_data.items():
            if kind == "process_settings":
                kargs[arg_name] = self.process_settings[param_name]
        voucher = voucher_class(**kargs)

        if not voucher.check_voucher_data_type(voucher_data):
            raise RequestException("Wrong data type for voucher")

        payload = voucher.read_voucher(voucher_data)
        if not payload:
            raise RequestException("Voucher has expired or cannot be read")

        session_key_crypted: str = payload[cs.SESSION_KEY]
        try:
            session_key = self.fernet_session.decrypt(session_key_crypted.encode("utf-8")).decode("utf-8")
        except (ValueError, InvalidToken) as e:
            raise RequestException("Cannot decrypt session key from voucher") from e

        try:
            session_id, _ = session_key.split(":")
        except ValueError as e:
            raise RequestException("Session key from voucher is not valid") from e

        return f"{rk.USER_SESSION}{session_id}"

    def generate_user_from_voucher(self,  data: Any) -> User:
        """
        Get a voucher instance and the expected data for it 

        :param user: _description_
        :type user: User
        """
        #If we were allowing different voucher type, here will be the settings
        voucher_type = "JWTVoucher"
        voucher_class: Type[Voucher] = import_and_get_class("app.auth.voucher", voucher_type)

        #Instantiate the voucher
        needed_data = voucher_class.get_needed_parameters_to_instantiate()
        kargs = {}
        for kind, (param_name, arg_name) in needed_data.items():
            if kind == "process_settings":
                kargs[arg_name] = self.process_settings[param_name]
        voucher = voucher_class(**kargs)

        #Check if the sessiondata is ok, then get the user session
        if voucher.check_voucher_data_type(data):
            payload = voucher.read_voucher(data)
            if not payload:
                raise RequestException("Voucher has expired or cannot be read")
            return self._get_user_session_from_payload(payload)

        raise RequestException("Wrong data type for voucher")


    def _get_user_session_from_payload(self, payload:dict) -> User:
        """
        The payload has the session_key encrypted to get the userSession
        and info about the user.
        
        :param payload: 
        :type payload: dict
        """

        # the plaintext is converted to ciphertext
        # token = self.fernet_session.encrypt(js_dumps(payload).encode("utf-8"))

        if payload.get(cs.MFA_KIND_CLAIM) == cs.MFA_KIND:
            #An MFA voucher is never a user session
            logger_auth.warning("MFA voucher used as a user voucher for %s", payload.get(cs.USER_UID))
            return UserAnonymous()

        session_key_crypted: str = payload[cs.SESSION_KEY]
        voucher_user_uid: str = payload[cs.USER_UID]

        # decrypting the ciphertext
        session_key = self.fernet_session.decrypt(session_key_crypted.encode("utf-8")).decode("utf-8")

        try:
            #session_id to get the data from cache, session_secret to decrypt the encrypted part
            session_id, session_token = session_key.split(":")
        except ValueError as e:
            raise RequestException("Session key from Voucher is not valid") from e

        cache = sogo_cache()
        user_session_data = cache.hashget(f"{rk.USER_SESSION}{session_id}")
        if not user_session_data:
            # The hash has expired but sorted-set entries may linger – clean them up.
            cache.zset_remove(
                cs.ZSET_USER_SESSIONS_ACTIVITY, f"{rk.USER_SESSION}{session_id}"
            )
            cache.zset_remove(
                cs.ZSET_USER_SESSIONS_UID, f"{rk.USER_SESSION}{session_id}"
            )
            cache.zset_remove(
                cs.ZSET_USER_SESSIONS_DOMAIN, f"{rk.USER_SESSION}{session_id}"
            )
            logger_auth.info("User session for %s is expired or does not exist", voucher_user_uid)
            return UserAnonymous()

        if not voucher_user_uid == user_session_data[cs.USER_UID]:
            logger_auth.warning("Voucher user uid %s does not match the user session uid", voucher_user_uid)
            return UserAnonymous()

        #Get the sensitive data and try to decrypt it with session_token
        user_data = self._decrypt_sensitive_data(user_session_data[cs.SESSION_SENSITIVE], session_token)

        user = User.init_from_user_session(user_data)
        user.session_id = session_id
        user.session_key = session_token
        # Update the last activity timestamp in both the hash and the sorted set
        new_last_seen = int(time.time())
        logger.debug("Updating last_activity for session %s: %s -> %s", session_id, user_session_data.get(cs.SESSION_LAST_SEEN), new_last_seen)
        cache.hashset(
            f"{rk.USER_SESSION}{session_id}",
            {cs.SESSION_LAST_SEEN: new_last_seen},
            ttl=0
        )
        cache.zset_add(
            cs.ZSET_USER_SESSIONS_ACTIVITY,
            f"{rk.USER_SESSION}{session_id}",
            new_last_seen,
        )
        # Keep the uid score index in sync.
        cache.zset_add(
            cs.ZSET_USER_SESSIONS_UID,
            f"{rk.USER_SESSION}{session_id}",
            string_to_sort_score(user.uid),
        )
        # Keep the domain score index in sync.
        cache.zset_add(
            cs.ZSET_USER_SESSIONS_DOMAIN,
            f"{rk.USER_SESSION}{session_id}",
            string_to_sort_score(user.domain),
        )
        logger.info("From voucher get user: %s", user)
        cache.close()

        return user

    @staticmethod
    def _decrypt_sensitive_data(sensitive_data_encrypted: Any, session_token: str) -> dict:
        """
        Decrypt the sensitive part of a user session with the session token given in the voucher

        :param sensitive_data_encrypted: Encrypted sensitive data, as stored in redis
        :type sensitive_data_encrypted: Any
        :param session_token: Session token from the voucher
        :type session_token: str
        :raises RequestException: If the data cannot be decrypted with this token
        :raises BugException: If the decrypted data is not a json
        :return: The sensitive data (see User.get_user_session)
        :rtype: dict
        """
        try:
            session_fernet = Fernet(urlsafe_b64encode(session_token.encode("utf-8")))
            sensitive_data = session_fernet.decrypt(sensitive_data_encrypted)
        except (ValueError,InvalidToken) as e:
            raise RequestException("Cannot decrypt usser session with session token given in Voucher") from e

        try:
            #sensitive data is supposed to be a json. At least check that
            return js_loads(sensitive_data)
        except JSONDecodeError as e:
            raise BugException("sensitive data for user session is not a json") from e

    def read_user_session(self, session_id: str, session_key: str) -> dict|None:
        """
        Read again the sensitive data of a user session, without touching its activity.
        Used to see the changes made by a concurrent request of the same session (refreshed access token).

        :param session_id: User.session_id
        :type session_id: str
        :param session_key: User.session_key
        :type session_key: str
        :raises RequestException: If the data cannot be decrypted with this key
        :return: The sensitive data (see User.get_user_session), None if the session does not exist anymore
        :rtype: dict|None
        """
        cache = sogo_cache()
        try:
            user_session_data = cache.hashget(f"{rk.USER_SESSION}{session_id}")
        finally:
            cache.close()
        if not user_session_data:
            return None
        return self._decrypt_sensitive_data(user_session_data[cs.SESSION_SENSITIVE], session_key)

    def save_user_session(self, user: User) -> bool:
        """
        Save again the sensitive data of the user session of this user (e.g. after a refresh of the SSO access token).
        The voucher is unchanged: it only references the session, and the session keeps its TTL.

        :param user: User read from a voucher (session_id and session_key are set)
        :type user: User
        :raises BugException: If the session cannot be encrypted
        :return: False if the user has no session or the session does not exist anymore
        :rtype: bool
        """
        if not user.session_id or not user.session_key:
            return False
        key = f"{rk.USER_SESSION}{user.session_id}"
        try:
            session_fernet = Fernet(urlsafe_b64encode(user.session_key.encode("utf-8")))
            sensitive_data = session_fernet.encrypt(js_dumps(user.get_user_session()).encode("utf-8"))
        except (ValueError,InvalidToken) as e:
            raise BugException("Cannot encrypt user session") from e

        cache = sogo_cache()
        try:
            #hset would create again an expired (or revoked) session, without TTL
            if not cache.hashget(key):
                logger_auth.info("User session for %s is expired or revoked, cannot save it", user.uid)
                return False
            cache.hashset(key, {cs.SESSION_SENSITIVE: sensitive_data}, ttl=0)
        finally:
            cache.close()
        return True

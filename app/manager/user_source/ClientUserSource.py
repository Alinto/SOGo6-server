from abc import ABCMeta, abstractmethod
from typing import Generator

from app.utils.db.Condition import Condition
from app.utils.logger.logger import logger

class ClientUserSource(metaclass=ABCMeta):
    """
    Abstract class for user source.
    All user source clients (ldap, sql, ...) should inherit from this class and implement its methods.
    """
    def __init__(self) -> None:
        """
        Just set a param to tell if the client needs to authenticate or not
        """
        self.connected = False
        self.authenticated = False

    @abstractmethod
    def connect(self) -> None:
        """
        Connect to the user source server.
        """
        logger.error("Method 'connect' of ClientUserSource must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError


    @abstractmethod
    def check_login(self, username: str, password: str, domain:str, known_dn: str = "") -> tuple[bool, dict, dict[str, list[str]]]:
        """
        Check the credentials of a usermary

        Returns a tuple:
        * bool, True if the login has been successful
        * dict, Extra info for the login/passwword policy
        * dict, contact Info

        :param username: username, uid or mail
        :type username: str
        :param password: password, token
        :type password: str
        :param domain: mail's domain of the user
        :type domain: str
        :param known_dn: LDAP only: DN found at a previous check of the same user, saves the DN search (US_LDAP_BIND_FIELDS)
        :type known_dn: str
        :return: A tuple, the boolean True is the login is successful, the dict has extra info for the login/passwword policy 
        :rtype: tuple[bool, dict, dict]
        """
        logger.error("Method 'check_user_creds' of ClientUserSource must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError




    @abstractmethod
    def change_password(self, username: str, old_password: str, new_password: str, domain: str, known_dn: str = "") -> None:
        """
        Change the password of a user, who gives its current one. Returns only if the password is changed.

        :param username: username, uid or mail, as typed at login
        :type username: str
        :param old_password: current password, checked again by the source
        :type old_password: str
        :param new_password: new password, already checked against US_DB_PWD_* for a SQL source
        :type new_password: str
        :param domain: mail's domain of the user
        :type domain: str
        :param known_dn: LDAP only: DN of the user, found when its session was checked
        :type known_dn: str
        :raises PasswordChangeException: refused or failed, see its error and data. Any other SogoException is raised
            before the password is sent: it is unchanged.
        """
        logger.error("Method 'change_password' of ClientUserSource must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError


    def get_user_info(self, uid:str, extra_condition:Condition, username:str, domain:str, password:str) -> dict[str, list[str]]:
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
        logger.error("Method 'get_user_info' of ClientUserSource must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    def search_user(self, search:str, extra_condition:Condition, limit:int, offset:int, sort:str, order:str, username:str, domain:str, password:str,
                    with_total: bool = True) -> Generator[dict[str, list[str]]]:
        """
        First yield the total number of records: {"total": n}, or {"total": None} when with_total is False
        Then yield user dict by user dict
        Search a user for autcompletion

        :param sort: Field to sort by ("" for no sort); a source may not support sorting
        :param order: "asc" or "desc"
        :param with_total: Count every matching record for the first yield. Pass False when the total
            is not used (autocompletion): counting is the costly part of the search on a large source.

        :param search: String to search
        :type search: str
        :param extra_condition: extra conditions for autocompletion
        :type extra_condition: Condition
        :return: infos of the user
        :rtype: dict[str, list[str]]
        """
        logger.error("Method 'search_user' of ClientUserSource must be implemented by the children %s", type(self).__name__)
        raise NotImplementedError

    # get_all_users: get all users from this user source


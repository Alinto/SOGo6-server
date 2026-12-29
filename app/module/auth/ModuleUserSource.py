from __future__ import annotations
from typing import TYPE_CHECKING

from app.config.settings.DomainSettings import UserSourceSettingsObj, UserSourceSettings
from app.factory.share.anyone_scope import VisibilityRule
from app.module.auth.model.CardGABContact import CardGABContact
from app.module.auth.model.UserSourceResource import UserSourceResource
from app.utils import exceptions as exc
from app.utils.db import Condition
from app.utils import errors as err
from app.utils import constants as cs
from app.utils.module.importManager import import_and_instantiate_manager
from app.utils.logger.logger import logger
from app.utils.password_policy import PasswordPolicy
from app.utils.strings import get_domain_from_mail, like_match

if TYPE_CHECKING:
    from app.auth.User import User
    from app.manager.user_source.ClientUserSource import ClientUserSource

#Most resources listed per user source by list_all_resources (administration)
MAX_RESOURCES_LISTED = 10000
#: Addresses or uids looked up in one query (an OR of them) when finding the resources among the attendees
RESOURCE_LOOKUP_CHUNK = 50

MAP_KEY_CLASS = {
    "ldap": "ClientLdap",
    "db": "ClientSQLUserSource"
}

MAP_KEY_PATH = {
    "ldap": "app.manager.ldap",
    "db": "app.manager.db"

}

class ModuleUserSource:
    """
    Module to handle UserSources. Plural because they may be several users sources.
    There are rules between the differents users sources about visibility.

    """

    @staticmethod
    def init_from_domain_settings(domain_settings:dict) -> ModuleUserSource:
        """
        Init the Module User Source from the domain settings

        :param domain_settings: Domain settings
        :type domain_settings: dict
        :return: self
        :rtype: ModuleUserSource
        """
        all_user_sources: dict = {}
        domain_user_sources: dict = domain_settings[UserSourceSettings.subparent]
        for user_source_id, user_source in domain_user_sources.items():
            all_user_sources[user_source_id] = UserSourceSettingsObj(user_source)
        return ModuleUserSource(all_user_sources)

    def __init__(self, all_user_sources: dict[str, UserSourceSettingsObj]):
        """
        list_user_source is a dict where the keys are the soruce uid
        """
        self.all_user_sources = all_user_sources

    def _get_manager_for_user_source(self, source_settings: UserSourceSettingsObj) -> ClientUserSource:
        """
        Instantiate and connect the user source manager

        :param source_settings: _description_
        :type source_settings: UserSourceSettingsObj
        :return: _description_
        :rtype: ClientUserSource
        """
        us_config = source_settings.get_user_source_settings(source_settings.US_TYPE)
        
        if source_settings.US_TYPE == "db" and not source_settings.US_PWD_ALGO:
            raise exc.AggravatedException("US_PWD_ALGO not given for db user source")

        client_us: ClientUserSource = import_and_instantiate_manager(
            module_path=MAP_KEY_PATH[source_settings.US_TYPE],
            module_and_class_name=MAP_KEY_CLASS[source_settings.US_TYPE],
            module_args=us_config
        )
        client_us.connect()
        return client_us

    def list_user_sources(self) -> list[dict]:
        """
        Return a dict with all the user sources bisible for the user
        """
        books: list[dict] = []
        for us_uid, us_settings in self.all_user_sources.items():
            if us_settings.US_IS_ADDRESSBOOK:
                books.append({
                        "key": us_uid,
                        "name": us_settings.US_DISPLAY_NAME or us_settings.US_NAME,
                        "description": us_settings.US_DESCRIPTION,
                        "is_default": False,
                        "source_type": "ldap",
                        "ctag": 0,
                        "owner": "",
                    })
        return books

    def get_user_source_by_uid(self, uid:str|None) -> dict:
        """
        Return a dict with all the user sources bisible for the user
        """
        if uid is None:
            return {}
        us_settings = self.all_user_sources.get(uid, None)
        if us_settings is not None and us_settings.US_IS_ADDRESSBOOK:
            return {
                        "key": us_settings.US_UID,
                        "name": us_settings.US_DISPLAY_NAME or us_settings.US_NAME,
                        "description": us_settings.US_DESCRIPTION,
                        "is_default": False,
                        "source_type": "ldap",
                        "ctag": 0,
                        "owner": "",
                    }
        return {}


    def _make_us_check_login(self, source_settings: UserSourceSettingsObj, user: User,
                             known_dn: str = "") -> tuple[bool, dict, dict[str, list[str]]]:
        """
        Check the login and password of the user in one user source

        :param source_settings: The user source
        :type source_settings: UserSourceSettingsObj
        :param user: The user, its typed login (user.login) is checked
        :type user: User
        :param known_dn: LDAP DN of the user in this source, found at a previous check (saves the DN search)
        :type known_dn: str
        :return: _description_
        :rtype: tuple[bool, dict, dict]
        """
        client_us = self._get_manager_for_user_source(source_settings)

        return client_us.check_login(user.login, user.password, user.domain, known_dn=known_dn)

    def check_login(self, user:User) -> bool:
        """
        Check the login in the user source

        :param user: User object containing authentication information
        :type user: User
        :return: True if the user is correctly authenticated
        :rtype: bool
        """
        auth = False
        raw_policy: dict = {}
        raw_contact: dict[str, list[str]] = {}

        #If we check for a user already authenticated (jwt token) directly get the proper user source
        if user.source_id and user.source_id in self.all_user_sources:
            source_settings = self.all_user_sources[user.source_id]
            if not source_settings.US_CAN_AUTH:
                logger.warning("Registered user source %s for user %s forbid authentication." \
                "Might happend if the user source US_CAN_AUTH has changed", user.source_id, user.uid)
                return False
            else:
                auth, raw_policy, raw_contact = self._make_us_check_login(source_settings, user, known_dn=user.ldap_dn)
                if not auth:
                    return False
                user.authenticated = True

        #If first login chekc in all user sources until first match
        if not user.authenticated:
            for source_uid, source_settings in self.all_user_sources.items():
                if source_settings.US_CAN_AUTH:
                    auth, raw_policy, raw_contact = self._make_us_check_login(source_settings, user)
                    if not auth:
                        #User not found in this user source, check the next one
                        continue
                    user.source_id = source_uid
                    user.authenticated = True
                    break

        if not user.authenticated:
            # Creds false or user missing from user source
            return False

        #The identity is the US_FIELD_UID value of the record, whatever login was typed (uid, mail, other bind field, case):
        #several logins leading to the same record must give the same user
        user.uid = self._first_value(raw_contact, self.all_user_sources[user.source_id].US_FIELD_UID, user.uid)
        user.ldap_dn = raw_policy.get(cs.LOGIN_EXTRA_DN, "")

        #Get user info
        self.fill_user_with_contact_info(user, raw_contact)
        self.fill_user_with_source_info(user, raw_contact)
        return auth

    def change_password(self, user: User, old_password: str, new_password: str) -> None:
        """
        Change the password of a logged in user in its user source. Returns only if the password is changed.
        The session of the user is not updated here.

        :param user: The user, checked for this request: its source and LDAP DN are up to date
        :type user: User
        :param old_password: Its current password
        :type old_password: str
        :param new_password: The new password
        :type new_password: str
        :raises PasswordChangeException: If the change is refused or failed
        :raises SogoException: Any other error (source unreachable...), raised before anything is written
        """
        source_settings = self.all_user_sources.get(user.source_id)
        if source_settings is None or not source_settings.US_CAN_AUTH:
            raise exc.PasswordChangeException(err.ERROR_PWD_CHANGE_DISABLED)
        if new_password == old_password:
            raise exc.PasswordChangeException(err.ERROR_PWD_SAME)
        policy = PasswordPolicy.from_user_source(source_settings)
        if policy is not None and (violations := policy.get_violations(new_password)):
            raise exc.PasswordChangeException(err.ERROR_PWD_POLICY, {"violations": violations})
        client_us = self._get_manager_for_user_source(source_settings)
        client_us.change_password(user.login, old_password, new_password, user.domain, known_dn=user.ldap_dn)

    def check_user_without_password(self, user:User) -> bool:
        """
        Find a user already authenticated by an identity provider (SSO), no password is checked.
        If user.source_id is set, only this user source is checked and the user is matched on its uid.
        Otherwise all user sources that can authenticate are checked and the user is matched on its mail (user.mail).

        :param user: User authenticated by the identity provider
        :type user: User
        :return: True if the user is found, user is then filled with the user source info
        :rtype: bool
        """
        if user.source_id:
            if user.source_id not in self.all_user_sources:
                logger.warning("User source %s of user %s does not exist anymore", user.source_id, user.uid)
                return False
            sources = {user.source_id: self.all_user_sources[user.source_id]}
        else:
            sources = self.all_user_sources

        for source_uid, source_settings in sources.items():
            if not source_settings.US_CAN_AUTH:
                continue
            if source_settings.US_TYPE == "ldap" and source_settings.US_LDAP_BIND_AS_USER:
                #Cannot search without the user password
                logger.warning("User source %s has US_LDAP_BIND_AS_USER, it cannot be used with SSO", source_uid)
                continue

            search_cond: Condition.Condition
            if user.source_id:
                search_cond = Condition.EqualCondition(source_settings.US_FIELD_UID, user.uid)
            else:
                mail_conds: list[Condition.Condition] = [Condition.EqualCondition(field, user.mail) for field in source_settings.US_MAIL]
                search_cond = mail_conds[0] if len(mail_conds) == 1 else Condition.OrCondition(*mail_conds)

            client_us = self._get_manager_for_user_source(source_settings)
            record = client_us.get_user_info(user.uid, search_cond, user.uid, user.domain, "")
            if not record:
                continue

            user.uid = record[source_settings.US_FIELD_UID][0]
            user.source_id = source_uid
            user.authenticated = True
            self.fill_user_with_contact_info(user, record)
            self.fill_user_with_source_info(user, record)
            return True

        return False


    def _build_condition_for_search(self, search:str, user:User, us:UserSourceSettingsObj) -> Condition.Condition|None:
        """
        _summary_

        :param user: _description_
        :type user: User
        :param us: _description_
        :type us: UserSourceSettingsObj
        :return: _description_
        :rtype: Condition
        """
        wildcard = '*'
        if us.US_TYPE == "db":
            wildcard = "%"

        search_cond: Condition.Condition
        if search == "":
            #Means we're looking for everyone
            search_cond = Condition.LikeCondition(us.US_FIELD_CN,wildcard)
        else:
            #Build condition, US_FILTER is already given to the user source
            list_cond: list[Condition.Condition] = []

            #Add default condition
            criteria = f"{wildcard}{search}{wildcard}"
            list_cond.append(Condition.LikeCondition(us.US_FIELD_UID, criteria))
            list_cond.append(Condition.LikeCondition(us.US_FIELD_CN, criteria))
            list_cond.append(Condition.LikeCondition(us.US_MAIL[0], criteria))

            #Add admin condition
            for field in us.US_SEARCH_FIELD:
                list_cond.append(Condition.LikeCondition(field, criteria))

            search_cond = Condition.OrCondition(*list_cond)

        #Add hidden users: none of them (AND, an OR of "!=" would always be true)
        list_hidden = [Condition.NotEqualCondition(us.US_FIELD_UID, hidden) for hidden in us.US_HIDDEN_USER]
        if list_hidden:
            search_cond = Condition.AndCondition(search_cond, *list_hidden)

        visible_cond = self._add_visibility_condition(search_cond, user, us)
        logger.debug("Conditions for autocomplete: %s", visible_cond)
        return visible_cond

    @staticmethod
    def visibility_rule(user: User, us: UserSourceSettingsObj) -> VisibilityRule | None:
        """
        Which users of this user source user can see: same unit (US_UNIT_FIELD), or the domain partition
        rules (US_DOMAIN_PARTITION, US_DOMAIN_VISIBLE, US_DOMAIN_NOT_VISIBLE), plus US_HIDDEN_USER.
        The single source of these rules: the address book search (_add_visibility_condition) and the
        visibility of the "anyone" shares (find_visible_user) both use it.

        :param user: The user looking for others
        :type user: User
        :param us: The user source settings
        :type us: UserSourceSettingsObj
        :return: The rule, or None when user can see nobody in this user source
        :rtype: VisibilityRule | None
        """
        hidden: tuple[str, ...] = tuple(us.US_HIDDEN_USER)
        if us.US_UNIT_FIELD:
            if not user.unit:
                return None
            return VisibilityRule(source_id=us.US_UID, unit_field=us.US_UNIT_FIELD, unit=user.unit, hidden_uids=hidden)
        if us.US_DOMAIN_PARTITION == 1:
            #User can only see user with the same mail domain, plus US_DOMAIN_VISIBLE
            return VisibilityRule(source_id=us.US_UID, domains_in=(user.domain, *us.US_DOMAIN_VISIBLE), hidden_uids=hidden)
        if us.US_DOMAIN_PARTITION == -1:
            #User can't see anybody except the one set in US_DOMAIN_VISIBLE
            if not us.US_DOMAIN_VISIBLE:
                return None
            return VisibilityRule(source_id=us.US_UID, domains_in=tuple(us.US_DOMAIN_VISIBLE), hidden_uids=hidden)
        #US_DOMAIN_PARTITION == 0: everyone see everyone except US_DOMAIN_NOT_VISIBLE
        return VisibilityRule(source_id=us.US_UID, domains_not_in=tuple(us.US_DOMAIN_NOT_VISIBLE), hidden_uids=hidden)

    @staticmethod
    def _add_visibility_condition(search_cond: Condition.Condition, user: User,
                                  us: UserSourceSettingsObj) -> Condition.Condition|None:
        """
        Restrict search_cond to the users that user can see in this user source (visibility_rule, rendered
        on the user source fields). US_HIDDEN_USER is applied by the callers.

        :param search_cond: Condition selecting the wanted users
        :type search_cond: Condition.Condition
        :param user: The user looking for others
        :type user: User
        :param us: The user source settings
        :type us: UserSourceSettingsObj
        :return: The restricted condition, or None when user can see nobody in this user source
        :rtype: Condition.Condition|None
        """
        rule: VisibilityRule | None = ModuleUserSource.visibility_rule(user, us)
        if rule is None:
            return None
        wildcard = "%" if us.US_TYPE == "db" else "*"
        if rule.unit_field:
            return Condition.AndCondition(search_cond, Condition.EqualCondition(rule.unit_field, rule.unit))
        conds: list[Condition.Condition] = [search_cond]
        if rule.domains_in is not None:
            in_conds: list[Condition.Condition] = [Condition.LikeCondition(us.US_MAIL[0], f"{wildcard}{domain}")
                                                   for domain in rule.domains_in]
            conds.append(in_conds[0] if len(in_conds) == 1 else Condition.OrCondition(*in_conds))
        #AND: an OR of "not like" would always be true
        conds.extend(Condition.NotLikeCondition(us.US_MAIL[0], f"{wildcard}{domain}") for domain in rule.domains_not_in)
        return conds[0] if len(conds) == 1 else Condition.AndCondition(*conds)

    def find_visible_user(self, viewer: User, uid: str) -> tuple[dict, UserSourceSettingsObj] | None:
        """
        Find the user (or resource) uid among the users viewer can see in the address book: the user sources with
        US_IS_ADDRESSBOOK, US_HIDDEN_USER and the visibility rules (unit, domain partition). Used for the "anyone"
        shares: they reach the users who can see their owner.

        :param viewer: The user looking
        :type viewer: User
        :param uid: The uid (US_FIELD_UID) to find
        :type uid: str
        :return: The record found and its user source, None when viewer cannot see uid
        :rtype: tuple[dict, UserSourceSettingsObj] | None
        """
        for us_settings in self.all_user_sources.values():
            if not us_settings.US_IS_ADDRESSBOOK:
                continue
            search_cond = self._build_condition_for_match(uid, viewer, us_settings)
            if search_cond is None:
                continue
            client_us = self._get_manager_for_user_source(us_settings)
            try:
                record = client_us.get_user_info(uid, search_cond, viewer.uid, viewer.domain, viewer.password)
            except exc.AggravatedException as ex:
                if ex.error == err.ERROR_US_NOT_UNIQUE_USER:
                    logger.warning("find_visible_user: several entries for uid %s in user source %s", uid, us_settings.US_UID)
                    continue
                raise
            if record:
                return record, us_settings
        return None

    def find_user_for_admin(self, user_auth: User, uid: str) -> tuple[dict, UserSourceSettingsObj] | None:
        """
        Find the user (or resource) uid in the user sources of the domain, for the administration: every user source,
        no visibility rule (the administrator is nobody of the domain).

        :param user_auth: The user the user sources are queried as (bind DN of the user source)
        :type user_auth: User
        :param uid: The uid (US_FIELD_UID) to find
        :type uid: str
        :return: The record found and its user source, None when no user source of the domain knows uid
        :rtype: tuple[dict, UserSourceSettingsObj] | None
        """
        for us_settings in self.all_user_sources.values():
            client_us = self._get_manager_for_user_source(us_settings)
            try:
                record = client_us.get_user_info(uid, Condition.EqualCondition(us_settings.US_FIELD_UID, uid),
                                                 user_auth.uid, user_auth.domain, user_auth.password)
            except exc.AggravatedException as ex:
                if ex.error == err.ERROR_US_NOT_UNIQUE_USER:
                    logger.warning("find_user_for_admin: several entries for uid %s in user source %s", uid, us_settings.US_UID)
                    continue
                raise
            if record:
                return record, us_settings
        return None

    def _build_condition_for_match(self, uid_to_find:str, user:User, us:UserSourceSettingsObj) -> Condition.Condition|None:
        """
        Condition to find the user uid_to_find in this user source, among the users user can see.

        :param uid_to_find: Uid of the user to find
        :type uid_to_find: str
        :param user: The user looking for uid_to_find
        :type user: User
        :param us: The user source settings
        :type us: UserSourceSettingsObj
        :return: The condition, or None when uid_to_find cannot be seen by user in this user source
        :rtype: Condition.Condition|None
        """

        #Check if uid_to_find is hidden
        if uid_to_find in us.US_HIDDEN_USER:
            return None

        #US_FILTER is already given to the user source
        search_cond = self._add_visibility_condition(Condition.EqualCondition(us.US_FIELD_UID, uid_to_find), user, us)
        logger.debug("Conditions for match: %s", search_cond)
        return search_cond

    def is_email_known(self, user_auth: User, email: str, visible_only: bool) -> bool:
        """
        Tell if email is the address (any US_MAIL field) of a user of the user sources.
        Used to restrict forward / notify addresses (SOGO_D_FORWARD_SCOPE, SOGO_D_NOTIFY_SCOPE).

        :param user_auth: The user asking
        :type user_auth: User
        :param email: Address to look for
        :type email: str
        :param visible_only: True: only the users user_auth can see (address book sources, hidden
            users, unit and domain partition rules). False: any user of any user source of the domain.
        :type visible_only: bool
        :return: True if a user has this address
        :rtype: bool
        """
        for us_settings in self.all_user_sources.values():
            if visible_only and not us_settings.US_IS_ADDRESSBOOK:
                continue

            mail_conds: list[Condition.Condition] = [Condition.EqualCondition(field, email) for field in us_settings.US_MAIL]
            search_cond: Condition.Condition = (mail_conds[0] if len(mail_conds) == 1
                                                else Condition.OrCondition(*mail_conds))
            if visible_only:
                hidden = [Condition.NotEqualCondition(us_settings.US_FIELD_UID, uid) for uid in us_settings.US_HIDDEN_USER]
                if hidden:
                    search_cond = Condition.AndCondition(search_cond, *hidden)
                visible_cond = self._add_visibility_condition(search_cond, user_auth, us_settings)
                if visible_cond is None:
                    continue
                search_cond = visible_cond

            client_us = self._get_manager_for_user_source(us_settings)
            try:
                if client_us.get_user_info(email, search_cond, user_auth.uid, user_auth.domain, user_auth.password):
                    return True
            except exc.AggravatedException as ex:
                #Several users share this address: it is known
                if ex.error == err.ERROR_US_NOT_UNIQUE_USER:
                    return True
                raise
        return False


    def fill_user_with_contact_info(self, user:User, user_info:dict) -> None:
        """
        Fill user with the contact info

        :param uid: The user unique ID
        :type uid: str
        :return: Dictionary containing user contact information (uid, cn, email)
        :rtype: dict
        """

        #At this stage, the user must have a source_id as it already has been logged in.
        if not user.source_id or user.source_id not in self.all_user_sources:
            raise exc.AggravatedException("User with no source_id")

        user_source_settings = self.all_user_sources[user.source_id]
        user.cn =   user_info[user_source_settings.US_FIELD_CN][0]
        user.mail = user_info[user_source_settings.US_MAIL[0]][0]
        user.domain = get_domain_from_mail(user.mail) or ""
        if user_source_settings.US_UNIT_FIELD:
            try:
                user.unit = user_info[user_source_settings.US_UNIT_FIELD][0]
            except KeyError as e:
                logger.error("US_UNIT_FIELD is set (%s) but there is no value for user %s", user_source_settings.US_UNIT_FIELD, user.uid)
                raise exc.RequestException(error=err.ERROR_US_USER_UNIT_MISSING) from e

        #Check for others mails address
        for key_mail in user_source_settings.US_MAIL:
            for new_mail in user_info.get(key_mail, []):
                if new_mail != user.mail:
                    user.extra_mail.append(new_mail)

        #Check if we have extra info in the user_info
        if user_source_settings.US_MAPPING:
            for key_sogo, key_user_source in user_source_settings.US_MAPPING.items():
                if info := user_info.get(key_user_source):
                    #TODO parse into contactCard, beware that each user_info is a list and may need to be a single value
                    user.extra_info[key_sogo] = info


    def fill_user_with_source_info(self, user:User, user_info:dict) -> None:
        """
        WIll fecth the user source for extra info required by user source config.
        Mainly there is the US_MAPPING wich are contact info.
        Secondly there is some mails parameters, and module access.

        :param user: _description_
        :type user: User
        """
        #At this stage, the user mus have a source_id as it already has been logged in.
        if not user.source_id or user.source_id not in self.all_user_sources:
            raise exc.AggravatedException("User with no source_id")

        user_source_settings = self.all_user_sources[user.source_id]

        # Get, if needed, the proper login for mail
        user.login_mail_server = user.mail
        user.login_mail_outgoing = user.mail
        user.login_mail_filtering = user.mail
        # Record values are lists (several LDAP values), the first one is used
        if user_source_settings.US_MAIL_SERVER_LOGIN:
            user.login_mail_server = self._first_value(user_info, user_source_settings.US_MAIL_SERVER_LOGIN, user.mail)
        if user_source_settings.US_MAIL_OUTGOING_LOGIN:
            user.login_mail_outgoing = self._first_value(user_info, user_source_settings.US_MAIL_OUTGOING_LOGIN, user.mail)
        if user_source_settings.US_MAIL_FILTERING_LOGIN:
            user.login_mail_filtering = self._first_value(user_info, user_source_settings.US_MAIL_FILTERING_LOGIN, user.mail)

        # Get, if needed, the proper imap DEPRECATED
        if user_source_settings.US_IMAP_HOST_FIELDNAME:
            user.imap_host = self._first_value(user_info, user_source_settings.US_IMAP_HOST_FIELDNAME, "")
        if user_source_settings.US_SIEVE_HOST_FIELDNAME:
            user.sieve_host = self._first_value(user_info, user_source_settings.US_SIEVE_HOST_FIELDNAME, "")

        # Allow logic (SOGo 5 ModulesConstraints): a listed module needs every constraint to match
        for module_name, constraints in user_source_settings.US_MODULE_ACCESS.items():
            setattr(user.access, module_name.lower(), self._match_constraints(user_info, constraints))

        if self.is_resource_record(user_info, user_source_settings):
            user.user_class = cs.USER_CLASS_RES

    #
    # Resources
    #
    @staticmethod
    def _field_values(record: dict, field: str) -> list:
        """
        Values of a record field, the field name compared without case
        (LDAP attribute names are case insensitive: objectClass, objectclass...).

        :param record: User record, each field is a list of values
        :type record: dict
        :param field: Field name
        :type field: str
        :return: The values, empty if the field is missing
        :rtype: list
        """
        if field in record:
            return record[field] or []
        field_lower = field.lower()
        for key, values in record.items():
            if key.lower() == field_lower:
                return values or []
        return []

    @classmethod
    def is_resource_record(cls, record: dict, us: UserSourceSettingsObj) -> bool:
        """
        True if the record is a resource: the source has US_HAS_RESOURCE and either
        - LDAP only: objectClass contains calendarResource (case insensitive), or
        - US_FIELD_KIND is set and one of its values is in US_RESOURCE_KINDS (case insensitive).
        Missing or empty kind: a normal user. Nothing is checked when US_HAS_RESOURCE is false.

        :param record: User record, each field is a list of values
        :type record: dict
        :param us: Settings of the user source holding the record
        :type us: UserSourceSettingsObj
        :return: True if the record is a resource
        :rtype: bool
        """
        if not us.US_HAS_RESOURCE:
            return False
        if us.US_TYPE == "ldap":
            object_classes = cls._field_values(record, "objectClass")
            if any(str(value).lower() == cs.LDAP_CALENDAR_RESOURCE_CLASS for value in object_classes if value is not None):
                return True
        if not us.US_FIELD_KIND:
            return False
        kinds = {kind.lower() for kind in us.US_RESOURCE_KINDS}
        return any(str(value).strip().lower() in kinds
                   for value in cls._field_values(record, us.US_FIELD_KIND) if value is not None)

    @classmethod
    def get_max_bookings(cls, record: dict, us: UserSourceSettingsObj) -> int:
        """
        Maximum number of simultaneous bookings of a resource, read in US_RESOURCE_MULTIBOOKING.
        0 (also when missing or not a number): no limit. N > 0: at most N. Negative: -1, busy at the first booking
        (a conflict the organizer can force).

        :param record: Resource record, each field is a list of values
        :type record: dict
        :param us: Settings of the user source holding the record
        :type us: UserSourceSettingsObj
        :return: 0, a positive limit or -1
        :rtype: int
        """
        if not us.US_RESOURCE_MULTIBOOKING:
            return 0
        values = cls._field_values(record, us.US_RESOURCE_MULTIBOOKING)
        if not values or values[0] is None:
            return 0
        try:
            max_bookings = int(str(values[0]).strip())
        except ValueError:
            logger.warning("US_RESOURCE_MULTIBOOKING value '%s' is not a number, no limit used", values[0])
            return 0
        return -1 if max_bookings < 0 else max_bookings

    def has_resource_source(self) -> bool:
        """
        True if at least one user source of the domain has resources (US_HAS_RESOURCE).
        When False, nothing about resources must be checked (no cost for domains without resources).

        :return: True if a user source has resources
        :rtype: bool
        """
        return any(us.US_HAS_RESOURCE for us in self.all_user_sources.values())

    def find_resources_by_email(self, user_auth: User, emails: list[str],
                                apply_visibility: bool = True) -> dict[str, UserSourceResource]:
        """
        Find which of the given addresses are resources of the user sources of the domain.
        Only the user sources with US_HAS_RESOURCE are queried, so nothing is done for a domain without resources.
        A resource user_auth cannot see in the address book (US_HIDDEN_USER, US_UNIT_FIELD, US_DOMAIN_PARTITION...)
        is not returned: for this user it is an ordinary attendee (no auto-accept, no booking).

        :param user_auth: The user asking (used to bind on the user sources, and for the visibility rules)
        :type user_auth: User
        :param emails: Addresses to check (attendees of an event)
        :type emails: list[str]
        :param apply_visibility: False for the administration, which sees every resource
        :type apply_visibility: bool
        :return: The resources found, by lowercased address
        :rtype: dict[str, UserSourceResource]
        """
        resources: dict[str, UserSourceResource] = {}
        sources = [us for us in self.all_user_sources.values() if us.US_HAS_RESOURCE]
        if not sources:
            return resources
        remaining: list[str] = sorted({email.lower() for email in emails if email})
        for us_settings in sources:  # The first user source knowing an address wins, as for the users
            if not remaining:
                break
            resources.update(self._find_resources_in_one_us(user_auth, remaining, us_settings, by_uid=False,
                                                            apply_visibility=apply_visibility))
            remaining = [email for email in remaining if email not in resources]
        return resources

    def find_resources_by_uid(self, user_auth: User, uids: list[str],
                              apply_visibility: bool = True) -> dict[str, UserSourceResource]:
        """
        Find which of the given uids (US_FIELD_UID) are resources of the user sources of the domain.
        Only the user sources with US_HAS_RESOURCE are queried. Visibility as find_resources_by_email.

        :param user_auth: The user asking (used to bind on the user sources, and for the visibility rules)
        :type user_auth: User
        :param uids: Uids to check (e.g. free/busy targets)
        :type uids: list[str]
        :param apply_visibility: False for the administration, which sees every resource
        :type apply_visibility: bool
        :return: The resources found, by uid as given
        :rtype: dict[str, UserSourceResource]
        """
        resources: dict[str, UserSourceResource] = {}
        sources = [us for us in self.all_user_sources.values() if us.US_HAS_RESOURCE]
        remaining: list[str] = sorted({uid for uid in uids if uid}) if sources else []
        for us_settings in sources:
            if not remaining:
                break
            resources.update(self._find_resources_in_one_us(user_auth, remaining, us_settings, by_uid=True,
                                                            apply_visibility=apply_visibility))
            remaining = [uid for uid in remaining if uid not in resources]
        return resources

    def list_all_resources(self, user_auth: User) -> list[UserSourceResource]:
        """
        Every resource of the user sources of the domain with US_HAS_RESOURCE, sorted by name.
        For the administration: the visibility rules of the address book do not apply.

        :param user_auth: The user asking (used to bind on the user sources)
        :type user_auth: User
        :return: The resources
        :rtype: list[UserSourceResource]
        """
        resources: list[UserSourceResource] = []
        for us_settings in self.all_user_sources.values():
            if not us_settings.US_HAS_RESOURCE:
                continue
            search_cond: Condition.Condition | None = self._resource_condition(us_settings)
            if search_cond is None:
                continue
            client_us = self._get_manager_for_user_source(us_settings)
            search_iter = client_us.search_user("", search_cond,
                                                MAX_RESOURCES_LISTED, offset=0, sort=us_settings.US_FIELD_CN, order="asc",
                                                username=user_auth.uid, domain=user_auth.domain,
                                                password=user_auth.password, with_total=False)
            next(search_iter)  # total placeholder, not computed
            for record in search_iter:
                resource = self._resource_from_record(record, us_settings, "")
                if resource is not None:
                    resources.append(resource)
        resources.sort(key=lambda resource: resource.cn.lower())
        return resources

    @staticmethod
    def _resource_condition(us: UserSourceSettingsObj) -> Condition.Condition | None:
        """
        Condition narrowing a search to the entries that may be resources (is_resource_record has the last word):
        a US_FIELD_KIND value in US_RESOURCE_KINDS, or for LDAP the calendarResource objectClass.

        :param us: User source settings
        :type us: UserSourceSettingsObj
        :return: The condition, or None if this user source cannot tell its resources
        :rtype: Condition.Condition | None
        """
        conds: list[Condition.Condition] = []
        if us.US_FIELD_KIND:
            conds.extend(Condition.EqualCondition(us.US_FIELD_KIND, kind) for kind in us.US_RESOURCE_KINDS)
        if us.US_TYPE == "ldap":
            conds.append(Condition.EqualCondition("objectClass", "calendarResource"))
        if not conds:
            return None
        return conds[0] if len(conds) == 1 else Condition.OrCondition(*conds)

    def search_resources(self, search: str, user: User, limit: int = 100) -> list[dict]:
        """
        Search the resources that can be booked, for the resource field of the event form.
        Unlike search_for_all_us, it returns resources only. It searches the same fields (uid, name, first address
        and US_SEARCH_FIELD), with US_RESOURCE_SEARCH in place of US_SEARCH_FIELD when set.
        The visibility rules of the address book apply (US_HIDDEN_USER, US_UNIT_FIELD, US_DOMAIN_PARTITION...).

        Each result: us_uid, us_name, uid, name, email, description (US_RESOURCE_EXTRA_INFO, "" if not set),
        kind (US_FIELD_KIND, "" if not set) and max_bookings (0: no limit, -1: one booking at a time
        but it can be forced, N: at most N simultaneous bookings).

        :param search: Text to look for, "" for every resource
        :type search: str
        :param user: The user searching
        :type user: User
        :param limit: Maximum number of results, all user sources together
        :type limit: int
        :return: The resources found, sorted by name within each user source
        :rtype: list[dict]
        """
        results: list[dict] = []
        for us_settings in self.all_user_sources.values():
            if len(results) >= limit:
                break
            if not us_settings.US_HAS_RESOURCE:
                continue
            resource_cond: Condition.Condition | None = self._resource_condition(us_settings)
            if resource_cond is None:
                continue
            wildcard = "%" if us_settings.US_TYPE == "db" else "*"
            search_cond: Condition.Condition = resource_cond
            if search:
                criteria = f"{wildcard}{search}{wildcard}"
                # As the address book search (uid, name, first address), US_RESOURCE_SEARCH replacing US_SEARCH_FIELD
                extra_fields = us_settings.US_RESOURCE_SEARCH or us_settings.US_SEARCH_FIELD
                fields_searched = list(dict.fromkeys([us_settings.US_FIELD_UID, us_settings.US_FIELD_CN,
                                                      us_settings.US_MAIL[0], *extra_fields]))
                like_conds: list[Condition.Condition] = [Condition.LikeCondition(field, criteria) for field in fields_searched]
                text_cond = like_conds[0] if len(like_conds) == 1 else Condition.OrCondition(*like_conds)
                search_cond = Condition.AndCondition(resource_cond, text_cond)
            hidden = [Condition.NotEqualCondition(us_settings.US_FIELD_UID, uid) for uid in us_settings.US_HIDDEN_USER]
            if hidden:
                search_cond = Condition.AndCondition(search_cond, *hidden)
            visible_cond = self._add_visibility_condition(search_cond, user, us_settings)
            if visible_cond is None:
                continue
            client_us = self._get_manager_for_user_source(us_settings)
            search_iter = client_us.search_user(search, visible_cond, limit - len(results), offset=0,
                                                sort=us_settings.US_FIELD_CN, order="asc",
                                                username=user.uid, domain=user.domain, password=user.password,
                                                with_total=False)
            next(search_iter)  # total placeholder, not computed
            for record in search_iter:
                resource = self._resource_from_record(record, us_settings, "")
                if resource is None or len(results) >= limit:
                    continue
                results.append({
                    "us_uid": us_settings.US_UID,
                    "us_name": us_settings.US_DISPLAY_NAME or us_settings.US_NAME,
                    "uid": resource.uid,
                    "name": resource.cn,
                    "email": resource.email,
                    "description": (self._first_value_ci(record, us_settings.US_RESOURCE_EXTRA_INFO)
                                    if us_settings.US_RESOURCE_EXTRA_INFO else ""),
                    "kind": self._first_value_ci(record, us_settings.US_FIELD_KIND) if us_settings.US_FIELD_KIND else "",
                    "max_bookings": resource.max_bookings,
                })
        return results

    @classmethod
    def _first_value_ci(cls, record: dict, field: str) -> str:
        """
        First value of a record field looked up case-insensitively, "" if none.

        :param record: User record, each field is a list of values
        :type record: dict
        :param field: Field name, any case
        :type field: str
        :return: The first value as a string
        :rtype: str
        """
        values = cls._field_values(record, field)
        return str(values[0]) if values and values[0] is not None else ""

    def _find_resources_in_one_us(self, user_auth: User, values: list[str], us: UserSourceSettingsObj,
                                  by_uid: bool, apply_visibility: bool = True) -> dict[str, UserSourceResource]:
        """
        Look for resources in one user source, by address (any US_MAIL field) or by uid (US_FIELD_UID).
        One query per RESOURCE_LOOKUP_CHUNK values (an OR of them), narrowed to the entries that may be resources:
        an event with many attendees costs one query per user source, not one per attendee.
        With apply_visibility, the address book rules of the search apply (hidden users, unit, domain partition),
        in the same query: a resource the user cannot find in the search is not a resource for this user.
        A value matching several resources is skipped (logged), as an ambiguous address.

        :param user_auth: The user asking
        :type user_auth: User
        :param values: Addresses (lowercased) or uids to look for
        :type values: list[str]
        :param us: User source to search
        :type us: UserSourceSettingsObj
        :param by_uid: True to match the values on US_FIELD_UID, False on the US_MAIL fields
        :type by_uid: bool
        :param apply_visibility: False for the administration, which sees every resource
        :type apply_visibility: bool
        :return: The resources found, by value as given
        :rtype: dict[str, UserSourceResource]
        """
        resource_cond: Condition.Condition | None = self._resource_condition(us)
        if resource_cond is None:
            return {}  # This user source cannot tell its resources: none of its entries is one
        fields: list[str] = [us.US_FIELD_UID] if by_uid else list(us.US_MAIL)
        client_us = self._get_manager_for_user_source(us)
        found: dict[str, UserSourceResource] = {}
        for start in range(0, len(values), RESOURCE_LOOKUP_CHUNK):
            chunk: list[str] = values[start:start + RESOURCE_LOOKUP_CHUNK]
            value_conds: list[Condition.Condition] = [Condition.EqualCondition(field, value)
                                                      for value in chunk for field in fields]
            value_cond = value_conds[0] if len(value_conds) == 1 else Condition.OrCondition(*value_conds)
            search_cond: Condition.Condition = Condition.AndCondition(resource_cond, value_cond)
            if apply_visibility:
                hidden = [Condition.NotEqualCondition(us.US_FIELD_UID, uid) for uid in us.US_HIDDEN_USER]
                if hidden:
                    search_cond = Condition.AndCondition(search_cond, *hidden)
                visible_cond: Condition.Condition | None = self._add_visibility_condition(search_cond, user_auth, us)
                if visible_cond is None:
                    return {}
                search_cond = visible_cond
            search_iter = client_us.search_user("", search_cond, MAX_RESOURCES_LISTED, offset=0,
                                                sort=us.US_FIELD_CN, order="asc",
                                                username=user_auth.uid, domain=user_auth.domain,
                                                password=user_auth.password, with_total=False)
            next(search_iter)  # total placeholder, not computed
            by_value: dict[str, list[dict]] = {}
            wanted: dict[str, str] = {value.casefold(): value for value in chunk}
            for record in search_iter:
                record_values = {str(v).casefold() for field in fields for v in self._field_values(record, field)
                                 if v is not None}
                for key in record_values & wanted.keys():
                    by_value.setdefault(wanted[key], []).append(record)
            for value, records in by_value.items():
                if len(records) > 1:
                    logger.warning("Several entries of user source %s match %s, not used as a resource", us.US_UID, value)
                    continue
                resource = self._resource_from_record(records[0], us, "" if by_uid else value)
                if resource is not None:
                    found[value] = resource
        return found

    def _resource_from_record(self, record: dict, us: UserSourceSettingsObj, email: str) -> UserSourceResource | None:
        """
        Build the resource of a user source record, or None if the record is not a resource.

        :param record: User record, each field is a list of values (may be empty)
        :type record: dict
        :param us: Settings of the user source holding the record
        :type us: UserSourceSettingsObj
        :param email: Address used when the record has none
        :type email: str
        :return: The resource, or None
        :rtype: UserSourceResource | None
        """
        if not record or not self.is_resource_record(record, us):
            return None
        uid_values = self._field_values(record, us.US_FIELD_UID)
        if not uid_values:
            return None
        resource_email: str = self._first_value(record, us.US_MAIL[0], email)
        return UserSourceResource(
            uid=str(uid_values[0]),
            email=resource_email,
            cn=self._first_value(record, us.US_FIELD_CN, email or str(uid_values[0])),
            source_id=us.US_UID,
            max_bookings=self.get_max_bookings(record, us),
            default_acl=us.US_RESOURCE_DEFAULT_ACL,
        )

    @staticmethod
    def _first_value(user_info: dict, field: str, default: str) -> str:
        """
        First value of a record field, as a string.

        :param user_info: User record, each field is a list of values
        :type user_info: dict
        :param field: Field name
        :type field: str
        :param default: Returned when the field has no value
        :type default: str
        :return: The first value, or default
        :rtype: str
        """
        values = user_info.get(field) or []
        return str(values[0]) if values and values[0] is not None else default

    @staticmethod
    def _match_constraints(user_info: dict, constraints: dict[str, str]) -> bool:
        """
        True if, for every constraint, one of the field values matches the pattern
        (case insensitive, ``*`` and ``?`` wildcards), as SOGo 5 ModulesConstraints.

        :param user_info: User record, each field is a list of values
        :type user_info: dict
        :param constraints: Field name -> pattern
        :type constraints: dict[str, str]
        :return: True if the user matches all the constraints
        :rtype: bool
        """
        return all(any(value is not None and like_match(str(value), pattern) for value in user_info.get(field) or [])
                   for field, pattern in constraints.items())


    def get_contact_info_for_user(self, user_auth:User, user_to_find:User) -> None:
        """
        Try to find the user_to_dinf amonf user_auth user source configuration
        Doesn't return anything but change user_to_find instance

        :param user: _description_
        :type user: _type_
        :return: _description_
        :rtype: dict
        """
        for us_uid, us_settings in self.all_user_sources.items():

            if not us_settings.US_IS_ADDRESSBOOK:
                continue

            search_cond = self._build_condition_for_match(user_to_find.uid, user_auth, us_settings)
            if search_cond is None:
                #It happends if the conf for domains visibility says the user can't see anything.
                continue

            #Get client
            client_us = self._get_manager_for_user_source(us_settings)
            record =  client_us.get_user_info(user_to_find.uid, search_cond, user_auth.uid, user_auth.domain, user_auth.password)
            if not record:
                continue
            else:
                user_to_find.source_id = us_uid
                self.fill_user_with_contact_info(user_to_find, record)
                self.fill_user_with_source_info(user_to_find, record)


    def get_contact_info_for_mail_server_login(self, user_auth:User, user_to_find:User, login:str) -> None:
        """
        Find, among the users user_auth can see, the user whose mail server login (US_MAIL_SERVER_LOGIN, else its
        mail fields US_MAIL) is login, e.g. an identifier read from an IMAP ACL. Fills user_to_find (uid from
        US_FIELD_UID, source_id, contact and source info) like get_contact_info_for_user. Not found, hidden or
        not unique: user_to_find is left untouched (no source_id).

        :param user_auth: The user doing the search
        :type user_auth: User
        :param user_to_find: The user to fill
        :type user_to_find: User
        :param login: The mail server login to find
        :type login: str
        """
        for us_uid, us_settings in self.all_user_sources.items():
            if not us_settings.US_IS_ADDRESSBOOK:
                continue
            fields = [us_settings.US_MAIL_SERVER_LOGIN] if us_settings.US_MAIL_SERVER_LOGIN else us_settings.US_MAIL
            conds: list[Condition.Condition] = [Condition.EqualCondition(field, login) for field in fields]
            search_cond = self._add_visibility_condition(conds[0] if len(conds) == 1 else Condition.OrCondition(*conds),
                                                         user_auth, us_settings)
            if search_cond is None:
                continue
            client_us = self._get_manager_for_user_source(us_settings)
            try:
                record = client_us.get_user_info(login, search_cond, user_auth.uid, user_auth.domain, user_auth.password)
            except exc.AggravatedException as ex:
                if ex.error == err.ERROR_US_NOT_UNIQUE_USER:
                    logger.warning("Mail server login %s is shared by several users of %s: not resolved", login, us_uid)
                    continue
                raise
            if not record:
                continue
            uid = self._first_value(record, us_settings.US_FIELD_UID, "")
            if not uid or uid in us_settings.US_HIDDEN_USER:
                continue
            user_to_find.uid = uid
            user_to_find.source_id = us_uid
            self.fill_user_with_contact_info(user_to_find, record)
            self.fill_user_with_source_info(user_to_find, record)
            return

    def search_for_all_us(self, search: str, user: User, limit:int = 100, exclude_resources: bool = False) -> list[dict]:
        """
        Search the address book user sources (US_IS_ADDRESSBOOK) for the entries the user can see, for autocompletion.

        Each result: us_uid, us_name, uid, emails, name.

        :param search: Text to look for, "" for everyone
        :type search: str
        :param user: The user searching
        :type user: User
        :param limit: Maximum number of results, all user sources together
        :type limit: int
        :param exclude_resources: True to leave out the resources (is_resource_record). They are dropped after the
            query, so fewer than limit results may come back while more users match
        :type exclude_resources: bool
        :return: The entries found
        :rtype: list[dict]
        """
        tmp_limit = limit
        results: list[dict] = []
        for _, us_settings in self.all_user_sources.items():
            if tmp_limit <= 0:
                break

            if not us_settings.US_IS_ADDRESSBOOK:
                continue

            search_cond = self._build_condition_for_search(search, user, us_settings)
            if search_cond is None:
                #It happends if the conf for domains visibility says the user can't see anything.
                continue

            #Get client. Ask each source only for what is left of the overall limit, without the total
            #count: autocompletion does not use it and counting every match is the costly part.
            client_us = self._get_manager_for_user_source(us_settings)
            search_iter = client_us.search_user(search, search_cond,
                                                        tmp_limit, offset=0, sort=us_settings.US_FIELD_CN, order="asc",
                                                        username=user.uid, domain=user.domain, password=user.password,
                                                        with_total=False)
            next(search_iter)  # total placeholder, not computed
            for record in search_iter:
                if exclude_resources and self.is_resource_record(record, us_settings):
                    continue
                #TODO it's the interface that should do this not the module
                tmp_user: dict = {}
                tmp_user["us_uid"] = us_settings.US_UID
                tmp_user["us_name"] = us_settings.US_DISPLAY_NAME or us_settings.US_NAME
                tmp_user["uid"] = record[us_settings.US_FIELD_UID][0]
                tmp_user["emails"] = []
                for email_field in us_settings.US_MAIL:
                    tmp_user["emails"].extend(record[email_field])
                #TODO: add config for admin to syntax the name returned, here it was SOGo 5 behavior getting display name, if not fall back on cn
                if "displayname" in record:
                    tmp_user["name"] =  record["displayname"][0]
                else:
                    tmp_user["name"] =  record[us_settings.US_FIELD_CN][0]
                results.append(tmp_user)
                tmp_limit -= 1

        return results

    def search_for_one_us(self, us_uid: str, search: str, user: User, limit:int = 100, offset:int=0) -> tuple[int, list[dict]]:
        """
        _summary_

        :param search: _description_
        :type search: str
        :param user: _description_
        :type user: User
        :return: _description_
        :rtype: dict
        """
        results: list[dict] = []

        us_settings = self.all_user_sources.get(us_uid)
        if not us_settings:
            return 0, []

        if not us_settings.US_IS_ADDRESSBOOK:
            return 0, []

        search_cond = self._build_condition_for_search(search, user, us_settings)
        if search_cond is None:
            #It happends if the conf for domains visibility says the user can't see anything.
            return 0, []

        #Get client
        client_us = self._get_manager_for_user_source(us_settings)
        search_iter = client_us.search_user(search, search_cond,
                                            limit, offset=offset, sort=us_settings.US_FIELD_CN, order="asc",
                                            username=user.uid, domain=user.domain, password=user.password)
        total = next(search_iter)
        for record in search_iter:
            results.append(CardGABContact.serializer(record, us_settings))

        return total["total"], results

    def search_for_one_user_in_one_us(self, user:User, us_uid:str, user_uid:str) -> dict:
        """
        _summary_

        :param us_uid: _description_
        :type us_uid: str
        :param user_uid: _description_
        :type user_uid: str
        """
        result: dict = {}
        
        us_settings = self.all_user_sources.get(us_uid)
        if not us_settings:
            return result

        if not us_settings.US_IS_ADDRESSBOOK:
            return result

        search_cond = self._build_condition_for_match(user_uid, user, us_settings)
        if search_cond is None:
            #It happends if the conf for domains visibility says the user can't see anything.
            return result

        #Get client
        client_us = self._get_manager_for_user_source(us_settings)
        user_found = client_us.get_user_info(user_uid, search_cond, user.uid, user.domain, user.password)
        if user_found:
            result =  CardGABContact.serializer(user_found, us_settings)

        return result
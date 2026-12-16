# -*- coding: utf-8 -*-

"""
Defines all system settings.
Settings that defines the whole application behaviour but are not needed to start the webserver
"""
from typing import Type
from marshmallow import fields

from app.config.settings.SogoSchema import SogoSchema
from app.utils.config.generateObjFromSchema import SettingsObj
from app.utils.strings import get_domain_from_mail

def get_all_system_schemas() -> list[Type[SogoSchema]]:
    """
    Return a list with all Sogo Domain Schema classes

    :return: List with all domain schem classes
    :rtype: list[Type[SogoSchema]]
    """
    all_schemas: list[Type[SogoSchema]] = [SystemSettings]
    return all_schemas

class SystemSettings(SogoSchema):
    """
    Schema for system settings
    """
    subparent = "SYSTEM_SETTINGS"

    is_needed_by_ui = {"SOGO_S_DIRECT_LOGIN", "SOGO_S_LOGIN_DOMAINS"}

    #Admin
    SOGO_S_DO_DOMAIN    = fields.Boolean(load_default=False, dump_default=False) #Allowed to have different rules according to domains
    SOGO_S_KNOWN_DOMAIN = fields.List(fields.String()) #List of domains that sogo should known. To use if they are restriction rule like SOGO_S_REJECT_UNKNOWN_DOMAIN
                                                       #and the domains are not list or set in domains rules.

    #Login
    SOGO_S_REJECT_UNKNOWN_DOMAIN = fields.Boolean(load_default=False, dump_default=False) #Only allow login requets with mail domain known by sogo (SOGO_S_DOMAINS)
                                                                                          #or list in SOGO_S_KNOWN_DOMAIN
    SOGO_S_DOMAINLESS_LOGIN = fields.Boolean(load_default=False, dump_default=False) #Allow login with only the username/uid and not the full email.
    SOGO_S_LOGIN_DOMAINS = fields.List(fields.String(), load_default=list, dump_default=list) #Domains the user can pick on the login page (SOGo 5 SOGoLoginDomains).
                                                                                              #The login is then checked as typed (e.g. "john") in the user sources of the picked domain
    SOGO_S_DIRECT_LOGIN = fields.Boolean(load_default=False, dump_default=False) #Tell the UI to directly do the login mech configured (only one for all users/domains)

    #Binary
    SOGO_S_SENDMAIL = fields.String(load_default="/usr/lib/sendmail", dump_default="/usr/lib/sendmail") #Admin can decide to use sendmail instead of smtp.




class SystemSettingsObj(SettingsObj):
    """
    Obj with the fields of schema SystemSettings as attributes with the proper type
    """

    SOGO_S_DO_DOMAIN: bool = False
    SOGO_S_KNOWN_DOMAIN: list[str] = []
    SOGO_S_REJECT_UNKNOWN_DOMAIN: bool = False
    SOGO_S_DOMAINLESS_LOGIN: bool = False
    SOGO_S_LOGIN_DOMAINS: list[str] = []
    SOGO_S_DIRECT_LOGIN: bool = False
    SOGO_S_SENDMAIL: str = "/usr/lib/sendmail"

    def is_login_domain_allowed(self, login: str) -> bool:
        """Return whether the domain rules of the logins accept the domain of a login: any login when domainless logins
        are on, else a login with a domain, known when unknown domains are rejected (SOGO_S_KNOWN_DOMAIN, case
        insensitive)."""
        if self.SOGO_S_DOMAINLESS_LOGIN:
            return True
        domain: str | None = get_domain_from_mail(login)
        if not domain:
            return False
        known_domains: set[str] = {known_domain.lower() for known_domain in self.SOGO_S_KNOWN_DOMAIN}
        return not self.SOGO_S_REJECT_UNKNOWN_DOMAIN or domain in known_domains


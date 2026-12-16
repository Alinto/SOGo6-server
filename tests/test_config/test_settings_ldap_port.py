"""
US_LDAP_PORT defaults to the standard LDAP port.
"""
from app.config.settings.DomainSettings import UserSourceSettings, UserSourceSettingsObj


def test_default_is_standard_ldap_port():
    field = UserSourceSettings().fields["US_LDAP_PORT"]

    assert field.load_default == 389
    assert field.dump_default == 389
    assert UserSourceSettingsObj({}).US_LDAP_PORT == 389

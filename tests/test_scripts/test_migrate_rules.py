"""
Stage 3 of the SOGo 5 configuration migration: the rules of paramsEquivalence.py (spec 6.4, 6.5, review C / D / F).
"""

import pytest

import paramsEquivalence as pe
import sogo5_config_migrate as mig
from tests.test_scripts.helpers import FIXTURES, migrate


def test_every_target_exists_in_the_sogo6_schema():
    schema = mig.Schema.load(mig.HERE / "sogo6_schema.json")
    for _, table in mig.TABLES:
        for key, value in table.items():
            targets = (value,) if isinstance(value, str) else value.targets
            for target in targets:
                assert target == "USER_SOURCE" or schema.spec(target), f"{key} -> {target}"
    for key, value in pe.user_source_256.items():
        if isinstance(value, str):
            assert schema.spec(value), f"{key} -> {value}"


def test_legacy_names_point_to_known_keys():
    table = mig.RuleTable()
    for old, new in pe.LEGACY_NAMES.items():
        assert table.known(new), f"{old} -> {new}"


# ---------------------------------------------------------------------------------------------- servers (C5)


@pytest.mark.parametrize(
    "value, expected",
    [
        (
            "imap.example.com",
            {"SOGO_D_IMAP_SERVER": "imap.example.com", "SOGO_D_IMAP_PORT": 143, "SOGO_D_IMAP_ENCRYPTION": "None"},
        ),
        (
            "imaps://imap.example.com",
            {"SOGO_D_IMAP_PORT": 993, "SOGO_D_IMAP_ENCRYPTION": "SSL/TLS", "SOGO_D_IMAP_CHECK_CERT": "trusted"},
        ),
        ("imaps://imap.example.com/?tls=YES", {"SOGO_D_IMAP_PORT": 143, "SOGO_D_IMAP_ENCRYPTION": "StartTLS"}),
        ("imap://imap.example.com:1143/?tls=yes", {"SOGO_D_IMAP_PORT": 1143, "SOGO_D_IMAP_ENCRYPTION": "StartTLS"}),
        ("imaps://imap.example.com/?tlsVerifyMode=none", {"SOGO_D_IMAP_CHECK_CERT": "none"}),
        ("imaps://localhost/?tlsVerifyMode=allowInsecureLocalhost", {"SOGO_D_IMAP_CHECK_CERT": "none"}),
        ("imaps://imap.example.com/?tlsVerifyMode=allowInsecureLocalhost", {"SOGO_D_IMAP_CHECK_CERT": "trusted"}),
    ],
)
def test_imap_server(tmp_path, value, expected):
    result = migrate(tmp_path, f'{{ SOGoIMAPServer = "{value}"; }}')
    for key, wanted in expected.items():
        assert result.setting(key) == wanted
    if expected.get("SOGO_D_IMAP_ENCRYPTION") == "None":
        assert result.setting("SOGO_D_IMAP_CHECK_CERT") == "<absent>"


def test_sieve_server_absent_uses_the_imap_host(tmp_path):
    result = migrate(tmp_path, '{ SOGoIMAPServer = "imaps://imap.example.com"; }')
    assert result.setting("SOGO_D_SIEVE_SERVER") == "imap.example.com"
    # port 4190 and no encryption: same defaults in SOGo 5 and SOGo 6, not written
    assert result.setting("SOGO_D_SIEVE_PORT") == "<absent>"
    assert result.setting("SOGO_D_SIEVE_ENCRYPTION") == "<absent>"
    assert result.entries("SOGoSieveServer", "DEFAULT_PRESERVED")


def test_sieve_server_forms(tmp_path):
    result = migrate(tmp_path, '{ SOGoSieveServer = "sieve://s.example.com:2000/?tls=YES"; }')
    assert (
        result.setting("SOGO_D_SIEVE_SERVER"),
        result.setting("SOGO_D_SIEVE_PORT"),
        result.setting("SOGO_D_SIEVE_ENCRYPTION"),
    ) == ("s.example.com", 2000, "StartTLS")
    result = migrate(tmp_path, '{ SOGoSieveServer = "s.example.com"; }')
    assert result.setting("SOGO_D_SIEVE_PORT") == 4190
    result = migrate(tmp_path, '{ SOGoSieveServer = "s.example.com:4190"; }')
    assert result.setting("SOGO_D_SIEVE_SERVER") == "<absent>"
    assert result.entries("SOGoSieveServer", "ERROR")


@pytest.mark.parametrize(
    "value, port, encryption",
    [
        ("smtp.example.com", 25, "None"),
        ("smtp.example.com:587", 587, "None"),
        ("smtps://smtp.example.com", 465, "SSL/TLS"),
        ("smtp://smtp.example.com:587/?tls=YES", 587, "StartTLS"),
        ("smtp://smtp.example.com/?tls=YES", 25, "StartTLS"),
    ],
)
def test_smtp_server(tmp_path, value, port, encryption):
    result = migrate(tmp_path, f'{{ SOGoSMTPServer = "{value}"; }}')
    assert result.setting("SOGO_D_SMTP_PORT") == port
    assert result.setting("SOGO_D_SMTP_ENCRYPTION") == encryption


def test_smtp_lowercase_tls_was_ignored_by_sogo5(tmp_path):
    result = migrate(tmp_path, '{ SOGoSMTPServer = "smtp://smtp.example.com/?tls=yes"; }')
    assert result.setting("SOGO_D_SMTP_ENCRYPTION") == "None"
    assert "case-sensitively" in result.notes("SOGoSMTPServer")


def test_mail_servers_absent_are_not_written(tmp_path):
    result = migrate(tmp_path, "{ SOGoLanguage = French; }")
    assert result.setting("SOGO_D_IMAP_SERVER") == "<absent>"
    assert result.setting("SOGO_D_SMTP_SERVER") == "<absent>"


@pytest.mark.parametrize(
    "value, imap, sieve",
    [
        (None, "login", "plain"),
        ("PLAIN", "plain", "plain"),
        ("xoauth2", "xoauth2", "xoauth2"),
        ("XOAUTH2", "xoauth2", "xoauth2"),
        ("SAML", "login", "plain"),
    ],
)
def test_imap_auth_mechanism(tmp_path, value, imap, sieve):
    conf = "{ SOGoLanguage = French; }" if value is None else f"{{ NGImap4AuthMechanism = {value}; }}"
    result = migrate(tmp_path, conf)
    assert result.setting("SOGO_D_IMAP_AUTH_MECH") in (imap, "<absent>")
    if imap != "login":
        assert result.setting("SOGO_D_IMAP_AUTH_MECH") == imap
    assert result.setting("SOGO_D_SIEVE_AUTH_MECH") == sieve


@pytest.mark.parametrize("value, expected", [("PLAIN", "plain"), ("xoauth2", "xoauth2"), ("CRAM-MD5", "<absent>")])
def test_smtp_auth(tmp_path, value, expected):
    assert (
        migrate(tmp_path, f"{{ SOGoSMTPAuthenticationType = {value}; }}").setting("SOGO_D_SMTP_AUTH_MECH") == expected
    )


def test_timeouts_are_clamped(tmp_path):
    result = migrate(tmp_path, "{ NGImap4ConnectionTimeout = 0; NGSmtpConnectionTimeout = 45; }")
    assert result.setting("SOGO_D_IMAP_TIMEOUT") == 1
    assert result.setting("SOGO_D_SMTP_TIMEOUT") == 45
    assert "outside 1..300" in result.notes("NGImap4ConnectionTimeout")


# ---------------------------------------------------------------------------------------------- authentication (C7)


def test_cas_is_not_migrated(tmp_path):
    result = migrate(tmp_path, '{ SOGoAuthenticationType = CAS; SOGoCASServiceURL = "https://cas"; }')
    assert result.setting("SOGO_D_AUTH_TYPE") == "<absent>"
    assert result.entries("SOGoAuthenticationType", "MANUAL")


def test_openid_needs_a_redirect(tmp_path):
    conf = """{ SOGoAuthenticationType = openid; SOGoOpenIdConfigUrl = "https://sso/.well-known/openid-configuration";
                SOGoOpenIdClient = sogo; SOGoOpenIdClientSecret = s; SOGoOpenIdTokenCheckInterval = 30; }"""
    result = migrate(tmp_path, conf)
    assert result.setting("SOGO_D_AUTH_TYPE") == "openid"
    assert result.setting("SOGO_D_OPENID_CLIENT_ID") == "sogo"
    assert result.setting("SOGO_D_OPENID_TOKEN_CHECK_INTERVAL") == 30
    assert any("SOGO_D_OPENID_ALLOW_REDIRECT is required" in m["text"] for m in result.report["messages"])
    result = migrate(tmp_path, conf, "--openid-redirect", "https://mail.example.com/")
    assert result.setting("SOGO_D_OPENID_ALLOW_REDIRECT") == ["https://mail.example.com/"]
    assert not result.entries(category="ERROR")


def test_login_type_by_domain_is_case_sensitive(tmp_path):
    result = migrate(tmp_path, "{ SOGoLoginTypeByDomain = { login_default = { type = OpenID; }; }; }")
    assert result.entries("SOGoLoginTypeByDomain type", "ERROR")


def test_openid_keys_ignored_without_openid(tmp_path):
    result = migrate(tmp_path, "{ SOGoOpenIdClient = sogo; }")
    assert result.setting("SOGO_D_OPENID_CLIENT_ID") == "<absent>"
    assert "ignored: authentication is not openid" in result.notes("SOGoOpenIdClient")


# ---------------------------------------------------------------------------------------------- mail rules


def test_module_lists(tmp_path):
    result = migrate(tmp_path, "{ SOGoDisableSharing = (Mail, contacts); SOGoDisableExport = Calendar; }")
    assert result.setting("SOGO_D_FOLDER_DISABLE_SHARING") == ["mail"]
    assert result.setting("SOGO_D_FOLDER_DISABLE_EXPORT") == ["calendar"]
    assert result.setting("SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH") == []
    assert "'contacts' ignored" in result.notes("SOGoDisableSharing")


@pytest.mark.parametrize("ratio, expected", [("0.9", 9000), ("1", 10000), ("0.00001", 1)])
def test_soft_quota(tmp_path, ratio, expected):
    assert migrate(tmp_path, f"{{ SOGoSoftQuotaRatio = {ratio}; }}").setting("SOGO_D_SOFT_EMAIL_QUOTA") == expected


@pytest.mark.parametrize("ratio", ["0", "1.5", "abc"])
def test_soft_quota_out_of_range(tmp_path, ratio):
    result = migrate(tmp_path, f"{{ SOGoSoftQuotaRatio = {ratio}; }}")
    assert result.setting("SOGO_D_SOFT_EMAIL_QUOTA") == "<absent>"
    assert result.entries("SOGoSoftQuotaRatio", "ERROR")


@pytest.mark.parametrize("value, expected", [("0", 2), ("1", 2), ("2", 3), ("4", 5)])
def test_autocompletion_min_length(tmp_path, value, expected):
    # an explicit SOGo 5 value is written even when it equals the SOGo 6 default
    result = migrate(tmp_path, f"{{ SOGoSearchMinimumWordLength = {value}; }}")
    assert result.setting("SOGO_D_AUTOCOMPLETION_MIN_LEN") == expected


@pytest.mark.parametrize(
    "level, scope, whitelist",
    [
        ("0", "all", "<absent>"),
        ("1", "domain", "<absent>"),
        ("2", "domain", ["p.com"]),
        ("3", "domain", ["p.com"]),
    ],
)
def test_forward_constraints(tmp_path, level, scope, whitelist):
    result = migrate(tmp_path, f"{{ SOGoForwardConstraints = {level}; SOGoForwardConstraintsDomains = (p.com); }}")
    assert result.setting("SOGO_D_FORWARD_SCOPE") in (scope, "<absent>")
    if scope != "all":
        assert result.setting("SOGO_D_FORWARD_SCOPE") == scope
        assert result.setting("SOGO_D_NOTIFY_SCOPE") == scope
    assert result.setting("SOGO_D_FORWARD_WHITELIST") == whitelist
    assert result.setting("SOGO_D_NOTIFY_WHITELIST") == whitelist


def test_filtering_follows_vacation_forward_notify(tmp_path):
    result = migrate(tmp_path, "{ SOGoVacationEnabled = YES; }")
    assert result.setting("SOGO_D_MAIL_FILTERING_ENABLED") is True
    assert result.setting("SOGO_D_VACATION_ENABLED") is True
    assert result.setting("SOGO_D_FORWARD_ENABLED") is False
    assert "custom filter editor" in result.notes("SOGoVacationEnabled")
    result = migrate(tmp_path, "{ SOGoLanguage = French; }")
    assert result.setting("SOGO_D_MAIL_FILTERING_ENABLED") is False


def test_junk_settings(tmp_path):
    result = migrate(tmp_path, '{ SOGoMailJunkSettings = { vendor = generic; junkEmailAddress = "spam@x.com"; }; }')
    assert result.setting("SOGO_D_MAIL_JUNK_SETTINGS") == "mail"
    assert result.setting("SOGO_D_MAIL_JUNK_MAIL_SPAM") == "spam@x.com"
    assert "notJunkEmailAddress is missing" in result.notes("SOGoMailJunkSettings")
    result = migrate(tmp_path, "{ SOGoMailJunkSettings = { vendor = spamassassin; }; }")
    assert result.setting("SOGO_D_MAIL_JUNK_SETTINGS") == "<absent>"


def test_failed_login_interval_defaults_to_10s(tmp_path):
    result = migrate(tmp_path, "{ SOGoMaximumFailedLoginCount = 5; }")
    assert result.setting("SOGO_D_LOGIN_CHECK_MAX_ATTEMPT") == 5
    assert result.setting("SOGO_D_LOGIN_CHECK_TIME_SPAN") == 10
    assert "window this short" in result.notes("SOGoMaximumFailedLoginCount")


def test_sieve_header_file(tmp_path):
    conf = '{ SOGoSieveScriptHeaderTemplateFile = "/etc/sogo/header.sieve"; }'
    result = migrate(tmp_path, conf, "--files-root", str(FIXTURES / "files"))
    assert result.setting("SOGO_D_SIEVE_HEADER").startswith('require ["fileinto"];')
    result = migrate(tmp_path, conf)  # not on this host
    assert result.entries("SOGoSieveScriptHeaderTemplateFile", "ERROR")


def test_vacation_template(tmp_path):
    (tmp_path / "header.txt").write_text("Hello %{username},\r\n", encoding="utf-8")
    (tmp_path / "footer.txt").write_text("Back in %{daysBetweenResponse} days\n", encoding="utf-8")
    conf = (
        f'{{ SOGoVacationHeaderTemplateFile = "{tmp_path}/header.txt"; '
        f'SOGoVacationFooterTemplateFile = "{tmp_path}/footer.txt"; }}'
    )
    result = migrate(tmp_path, conf)
    assert (
        result.setting("SOGO_D_VACATION_TEMPLATE_TEXT")
        == "Hello %{username},\n\n\n\nBack in %{daysBetweenResponse} days"
    )
    assert "daysBetweenResponse} is not replaced" in result.notes("SOGoVacationHeaderTemplateFile")


@pytest.mark.parametrize(
    "conf, expected",
    [
        ('SOGoCalendarJitsiBaseUrl = "https://meet.example.com";', "https://meet.example.com"),
        (
            'SOGoCalendarJitsiBaseUrl = "https://meet.example.com/"; SOGoCalendarJitsiRoomPrefix = "rooms/";',
            "https://meet.example.com/rooms/",
        ),
        ('SOGoCalendarJitsiRoomPrefix = "rooms/";', "https://meet.jit.si/rooms/"),
        ('SOGoCalendarJitsiRoomPrefix = "SOGo";', "<absent>"),
    ],
)
def test_jitsi(tmp_path, conf, expected):
    assert migrate(tmp_path, "{ " + conf + " }").setting("SOGO_D_JITSI_BASE_URL") == expected


def test_inverted_and_double_targets(tmp_path):
    result = migrate(
        tmp_path,
        "{ SOGoCreateIdentitiesDisabled = YES; SOGoEnablePublicAccess = YES; "
        "SOGoFoldersSendEMailNotifications = YES; }",
    )
    assert result.setting("SOGO_D_IDENTITIES_ENABLED") is False
    assert result.setting("SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE") is True
    assert result.setting("SOGO_D_CARDAV_PUBLIC_ACCESS_ENABLE") is True
    assert result.setting("SOGO_U_CALENDAR_CREATION_NOTIF") is True
    assert result.setting("SOGO_U_ADDRESSBOOK_CREATION_NOTIF") is True


# ---------------------------------------------------------------------------------------------- user defaults


@pytest.mark.parametrize(
    "conf, key, expected",
    [
        ("SOGoDayStartTime = 8;", "SOGO_U_WORKDAY_START_TIME", "08:00"),
        ('SOGoDayEndTime = "17:30";', "SOGO_U_WORKDAY_END_TIME", "17:30"),
        ("SOGoRefreshViewCheck = every_minute;", "SOGO_U_REFRESH_MAIL_VIEW", 1),
        ("SOGoRefreshViewCheck = once_per_hour;", "SOGO_U_REFRESH_MAIL_VIEW", 60),
        ("SOGoRefreshViewCheck = every_10_minutes;", "SOGO_U_REFRESH_MAIL_VIEW", 10),
        ("SOGoCalendarWeekdays = (SU, SA);", "SOGO_U_CALENDAR_DAYS_SHOWED", [0, 6]),
        ("SOGoFirstWeekOfYear = FirstFullWeek;", "SOGO_U_CALENDAR_FIRST_WEEK_CONTAINS_DATE", 7),
        ('SOGoCalendarDefaultReminder = "-P1D";', "SOGO_U_EVENT_DEFAULT_REMINDER", 1440),
        ('SOGoCalendarDefaultReminder = "-PT15M";', "SOGO_U_EVENT_DEFAULT_REMINDER", 15),
        ("SOGoCalendarDefaultReminder = NONE;", "SOGO_U_EVENT_DEFAULT_REMINDER", None),
        ("SOGoLoginModule = Mail;", "SOGO_U_FIRST_MODULE", "mail"),
        ("SOGoLoginModule = Contacts;", "SOGO_U_FIRST_MODULE", "contact"),
        ("SOGoLoginModule = calendar;", "SOGO_U_FIRST_MODULE", "contact"),
        ("SOGoMailDisplayAttachmentAbove = YES;", "SOGO_U_ATTACHMENT_POSITION", "above"),
        ("SOGoMailMessageForwarding = attached;", "SOGO_U_MAIL_FORWARDING_FORMAT", "attachment"),
        ("SOGoMailAutoMarkAsReadDelay = -1;", "SOGO_U_MARK_READ_DELAY", "<absent>"),
        ("SOGoMailUseSignatureOnNew = NO;", "SOGO_U_USE_SIGNATURE", ["reply", "forward"]),
        ("SOGoCalendarEventsDefaultClassification = confidential;", "SOGO_U_EVENT_DEFAULT_CLASS", "CONFIDENTIAL"),
        ("SOGoTimeZone = Mars/Base;", "SOGO_U_TIMEZONE", "<absent>"),
        (
            'PreventInvitationsWhitelist = { john = "John"; jane = "Jane"; };',
            "SOGO_U_NO_INVITATION_WHITELIST",
            ["john", "jane"],
        ),
        ("SOGoDisableOrganizerEventCheck = YES;", "SOGO_U_DAV_FORCE_SYNC_FROM_CLIENT", True),
        ("SOGoTrashFolderName = Corbeille;", "SOGO_D_MAIL_TRASH", "Corbeille"),
    ],
)
def test_user_default_rules(tmp_path, conf, key, expected):
    assert migrate(tmp_path, "{ " + conf + " }").setting(key) == expected


def test_default_reminder_absent_keeps_sogo5_none(tmp_path):
    assert migrate(tmp_path, "{ SOGoLanguage = French; }").setting("SOGO_U_EVENT_DEFAULT_REMINDER") is None


def test_calendar_categories(tmp_path):
    result = migrate(
        tmp_path,
        '{ SOGoCalendarCategories = (Customer, "Public Holiday", Golf); '
        'SOGoCalendarCategoriesColors = { Customer = "#ABC"; Golf = blue; }; }',
    )
    assert result.setting("SOGO_U_CALENDAR_CATEGORIES") == [
        {"name": "CAL_CUSTOMER", "color": "#aabbcc", "is_default": True},
        {"name": "CAL_PUBLIC_HOLIDAY", "color": "#e80505", "is_default": True},
        {"name": "Golf", "color": "#6b7280", "is_default": False},
    ]


def test_mail_labels(tmp_path):
    result = migrate(
        tmp_path,
        '{ SOGoMailLabelsColors = { $label1 = (Important, "#FF0000"); '
        '$mdnsent = (Sent, "#006600"); $todo = ("To check", "#123"); }; }',
    )
    assert result.setting("SOGO_U_MAIL_CATEGORIES") == [
        {"name": "$label1", "color": "#ff0000", "is_default": True, "label": ""},
        {"name": "$todo", "color": "#112233", "is_default": False, "label": "To check"},
    ]


def test_contact_categories(tmp_path):
    result = migrate(tmp_path, '{ SOGoContactsCategories = ("Business Partner", Golf); }')
    categories = result.setting("SOGO_U_CONTACT_CATEGORIES")
    assert categories[0]["name"] == "CONTACT_BUSINESS_PARTNER" and categories[0]["is_default"] is True
    assert categories[1] == {"name": "Golf", "color": "#6b7280", "is_default": False}


def test_sieve_filters_are_manual(tmp_path):
    result = migrate(tmp_path, "{ SOGoSieveFilters = ({ name = spam; active = YES; }); }")
    assert "spam (active)" in result.notes("SOGoSieveFilters")
    assert result.entries("SOGoSieveFilters", "MANUAL")


# ---------------------------------------------------------------------------------------------- user sources (6.5)

LDAP = """{ SOGoUserSources = ({ type = ldap; id = dir; hostname = "%s"; baseDN = "dc=x"; bindDN = "cn=a";
            bindPassword = p; canAuthenticate = YES; isAddressBook = YES; %s }); }"""


def source(result, uid="dir"):
    return result.domain["USER_SOURCE"][uid]


def test_ldap_source_defaults(tmp_path):
    src = source(migrate(tmp_path, LDAP % ("ldap.example.com", "")))
    assert src["US_LDAP_HOSTNAME"] == "ldap.example.com"
    assert (src["US_LDAP_PORT"], src["US_LDAP_ENCRYPTION"]) == (389, "None")
    assert (src["US_FIELD_CN"], src["US_FIELD_UID"], src["US_LDAP_ID"]) == ("cn", "uid", "cn")
    assert src["US_NAME"] == "dir" and src["US_HAS_RESOURCE"] is False
    assert src["US_MAIL"] == ["mail"]
    assert src["US_EXTRA_CONTACT_INFO"] == "description"
    assert src["US_MAIL_SERVER_LOGIN"] == "uid"  # D17: SOGo 5 used the uid


@pytest.mark.parametrize(
    "hostname, extra, expected",
    [
        (
            "ldaps://ldap.example.com",
            "",
            {"US_LDAP_PORT": 636, "US_LDAP_ENCRYPTION": "SSL/TLS", "US_LDAP_CHECK_CERT": "trusted"},
        ),
        ("ldaps://ldap.example.com/??tlsVerifyMode=None", "", {"US_LDAP_CHECK_CERT": "trusted"}),
        ("ldap.example.com", "encryption = SSL;", {"US_LDAP_PORT": 636, "US_LDAP_CHECK_CERT": "legacy"}),
        (
            "ldap://ldap.example.com",
            "encryption = STARTTLS; port = 10389;",
            {"US_LDAP_PORT": 10389, "US_LDAP_ENCRYPTION": "StartTLS"},
        ),
        ("ldap://a.example.com ldap://b.example.com", "", {"US_LDAP_HOSTNAME": "a.example.com b.example.com"}),
    ],
)
def test_ldap_hostname(tmp_path, hostname, extra, expected):
    src = source(migrate(tmp_path, LDAP % (hostname, extra)))
    for key, value in expected.items():
        assert src[key] == value


@pytest.mark.parametrize("hostname", ["ldap://a.example.com ldaps://b.example.com", "ldapi://%2Fvar%2Frun"])
def test_ldap_hostname_not_migrated(tmp_path, hostname):
    result = migrate(tmp_path, LDAP % (hostname, ""))
    assert "USER_SOURCE" not in result.domain


def test_source_keys(tmp_path):
    extra = """listRequiresDot = NO; userPasswordAlgorithm = SHA256.HEX; keyPath = "/etc/key";
               KindFieldName = kind; IMAPLoginFieldName = imapLogin; ModulesConstraints = { Calendar = { ou = staff; };
               ActiveSync = { ou = x; }; }; SOGoLDAPGroupExpansionEnabled = YES; PasswordPolicy = YES;"""
    result = migrate(tmp_path, LDAP % ("ldap.example.com", extra))
    src = source(result)
    assert src["US_AUTO_SEARCH"] is True
    assert src["US_PWD_ALGO"] == "sha256.hex"
    assert (src["US_SIM_KEY_TYPE"], src["US_SIM_KEY_VALUE"]) == ("path", "/etc/key")
    assert src["US_HAS_RESOURCE"] is True and src["US_FIELD_KIND"] == "kind"
    assert src["US_MAIL_SERVER_LOGIN"] == src["US_MAIL_OUTGOING_LOGIN"] == src["US_MAIL_FILTERING_LOGIN"] == "imapLogin"
    assert src["US_MODULE_ACCESS"] == {"Calendar": {"ou": "staff"}}
    assert result.entries("PasswordPolicy", "UNKNOWN")
    assert "did you mean passwordPolicy" in result.notes("PasswordPolicy")
    assert result.entries("SOGoLDAPGroupExpansionEnabled", "DROPPED")


def test_force_external_login_with_email(tmp_path):
    conf = (LDAP % ("ldap.example.com", "")).replace(
        "{ SOGoUserSources", "{ SOGoForceExternalLoginWithEmail = YES; " "SOGoUserSources"
    )
    assert "US_MAIL_SERVER_LOGIN" not in source(migrate(tmp_path, conf))


SQL = """{ SOGoUserSources = ({ type = sql; id = sql; viewURL = "postgresql://u:p@db/sogo/view";
           canAuthenticate = YES; isAddressBook = YES; %s }); }"""


def test_sql_source(tmp_path):
    src = source(migrate(tmp_path, SQL % "MailFieldNames = (alias);"), "sql")
    assert (src["US_DB_TYPE"], src["US_DB_HOST"], src["US_DB_NAME"], src["US_DB_TABLE"]) == (
        "postgresql",
        "db",
        "sogo",
        "view",
    )
    assert (src["US_DB_USER"], src["US_DB_PASS"]) == ("u", "p")
    assert "US_DB_PORT" not in src
    assert (src["US_FIELD_UID"], src["US_FIELD_CN"]) == ("c_uid", "c_cn")
    assert src["US_MAIL"] == ["mail", "alias"]


@pytest.mark.parametrize(
    "fields, uid",
    [("", "c_uid"), ("LoginFieldNames = (mail, c_uid);", "c_uid"), ("LoginFieldNames = (mail, alias);", "mail")],
)
def test_sql_login_field_names(tmp_path, fields, uid):
    result = migrate(tmp_path, SQL % fields)
    src = source(result, "sql")
    assert src["US_FIELD_UID"] == uid
    assert src["US_MAIL_SERVER_LOGIN"] == "c_uid"  # D-ID-4: mail logins stay on c_uid


def test_sql_password_policy(tmp_path):
    policy = (
        "userPasswordPolicy = ({ label = POLICY_MIN_LENGTH; value = 0; }, "
        "{ label = POLICY_MIN_UPPERCASE_LETTER; value = 2; }, { label = POLICY_BOGUS; value = 1; });"
    )
    result = migrate(tmp_path, SQL % policy)
    src = source(result, "sql")
    assert src["US_DB_PWD_POLICY"] is True
    assert src["US_DB_PWD_LEN_MIN"] == 1
    assert src["US_DB_PWD_UPPERCASE_MIN"] == 2
    assert src["US_DB_PWD_DIGITS_MIN"] == -1
    assert src["US_DB_PWD_SPECIAL_ALLOWED"] == pe.SOGO5_SPECIAL_SYMBOLS
    assert "POLICY_BOGUS" in " ".join(e["note"] for e in result.report["entries"])


def test_source_type_absent(tmp_path):
    result = migrate(tmp_path, "{ SOGoUserSources = ({ id = x; canAuthenticate = YES; }); }")
    assert "USER_SOURCE" not in result.domain
    assert result.entries("SOGoUserSources", "ERROR")


def test_ldap_source_missing_required_fields(tmp_path):
    result = migrate(tmp_path, '{ SOGoUserSources = ({ type = ldap; id = x; hostname = "h.example.com"; }); }')
    assert "missing required" in result.notes("SOGoUserSources")

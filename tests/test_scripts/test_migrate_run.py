"""
End-to-end runs of the SOGo 5 configuration migration: scopes, domains, defaults policy, questions, report, files.
"""

import copy
import json
import plistlib
import stat

import pytest

import sogo5_config_migrate as mig
from app.config.settings.SogoSchema import check_data_for_sogo_schemas
from app.config.settings.SystemSettings import get_all_system_schemas
from app.config.settings.DomainSettings import get_all_domain_schemas
from app.config.settings.UserSettings import get_all_user_settings_schema
from app.config.settings.ProcessSetting import ProcessSetting
from app.utils.dict import merge_patch
from tests.test_scripts.helpers import FIXTURES, Result, migrate


@pytest.fixture(name="multi")
def fixture_multi(tmp_path):
    conf = (FIXTURES / "multi_domain.conf").read_text(encoding="utf-8")
    answers = tmp_path / "answers.json"
    answers.write_text(
        json.dumps(
            {
                "version": 1,
                "answers": {
                    "process:SOGO_P_DB_TYPE": "postgresql",
                    "process:SOGO_P_DB_HOST": "db6.acme.com",
                    "process:SOGO_P_DB_PORT": "5432",
                    "process:SOGO_P_DB_NAME": "sogo6",
                    "process:SOGO_P_DB_USER": "sogo6",
                    "process:SOGO_P_REDIS_URL": "redis://redis:6379/0",
                    "domain_name:others": "others.org",
                    "process:SOGO_P_DB_PASS": "never-read",
                },
            }
        ),
        encoding="utf-8",
    )
    return migrate(
        tmp_path,
        conf,
        "--files-root",
        str(FIXTURES / "files"),
        "--answers",
        str(answers),
        "--openid-redirect",
        "https://mail.acme.com/",
    )


def test_end_to_end_output_passes_the_sogo6_schemas(multi):
    """Spec 12: default domain, default + each diff merged, and the user defaults pass the real schemas."""
    assert multi.code == 0
    check_data_for_sogo_schemas(multi.system and {"SYSTEM_SETTINGS": multi.system}, get_all_system_schemas)
    check_data_for_sogo_schemas(multi.domain, get_all_domain_schemas)
    check_data_for_sogo_schemas(multi.users, get_all_user_settings_schema)
    for name in ("acme.com", "others.org"):
        payload = multi.domain_file(name)
        assert payload["domain_name"] == name
        merged = copy.deepcopy(multi.domain)
        merge_patch(payload["settings"], merged)
        check_data_for_sogo_schemas(merged, get_all_domain_schemas)
    for name in ("acme.com", "others.org"):
        merged = copy.deepcopy(multi.users)
        merge_patch(multi.json(f"domains/{name}.user-default.json"), merged)
        check_data_for_sogo_schemas(merged, get_all_user_settings_schema)


def test_end_to_end_process_conf_loads(multi, monkeypatch):
    for name in list(ProcessSetting.model_fields):
        monkeypatch.delenv(name, raising=False)
    settings = ProcessSetting(_env_file=str(multi.out / "process.conf"))  # type: ignore[call-arg]
    assert settings.SOGO_P_DB_HOST == "db6.acme.com"
    assert settings.SOGO_P_DB_PORT == 5432
    assert settings.SOGO_P_REDIS_URL == "redis://redis:6379/0"
    assert len(settings.SOGO_P_VOUCHER_SECRET) == 32
    assert settings.SOGO_INIT_USER_SETTINGS_PATH == "/etc/sogo/user_settings.json"
    assert multi.report["process_action_required"] == ["SOGO_P_DB_PASS"]  # secrets are never read from the file


def test_secret_files_are_private_and_secrets_never_in_the_report(multi):
    for name in ("process.conf", "domain_settings.json", "domains/acme.com.json", "domains/others.org.json"):
        assert stat.S_IMODE((multi.out / name).stat().st_mode) == 0o600
    report = (multi.out / "migration_report.md").read_text() + (multi.out / "migration_report.json").read_text()
    process = (multi.out / "process.conf").read_text()
    secret_values = ["qwerty", "s3cret", "p@ss"] + [
        line.split("=", 1)[1].strip('"')
        for line in process.splitlines()
        if line.startswith(("SECRET_KEY", "SOGO_P_VOUCHER", "SOGO_AES"))
    ]
    for value in secret_values:
        assert value not in report
    assert "US_LDAP_BIND_DN_PWD" in multi.report["secrets_written"]
    answers = json.loads((multi.out / "migration_answers.json").read_text())["answers"]
    assert "process:SOGO_P_DB_PASS" not in answers
    assert answers["domain_name:others"] == "others.org"


def test_domains_are_diffs_against_the_default(multi):
    acme = multi.domain_file("acme.com")["settings"]
    assert acme["AUTH_SETTINGS"]["SOGO_D_AUTH_TYPE"] == "openid"
    assert acme["MAIL_SETTINGS"] == {"SOGO_D_VACATION_ENABLED": False}
    others = multi.domain_file("others.org")
    assert others["domain_description"] == "Migrated from SOGo 5 domain 'others'"
    assert list(others["settings"]["USER_SOURCE"]) == ["others_sql"]  # added to the default sources
    assert others["settings"]["MAIL_SETTINGS"]["SOGO_D_IMAP_SERVER"] == "imap.others.org"
    assert multi.json("domains/others.org.user-default.json") == {"USER_GENERAL": {"SOGO_U_LANGUAGE": "German"}}
    assert multi.system["SOGO_S_DO_DOMAIN"] is True
    assert multi.system["SOGO_S_LOGIN_DOMAINS"] == ["acme.com", "others.org"]


def test_password_recovery_restricted_to_the_listed_domains(multi):
    assert multi.domain["AUTH_SETTINGS"]["SOGO_D_PWD_RECOVERY"] is False
    acme = multi.domain_file("acme.com")["settings"]["AUTH_SETTINGS"]
    assert acme["SOGO_D_PWD_RECOVERY"] is True
    assert acme["SOGO_D_PWD_RECOVERY_METHOD"] == ["secretQuestion", "secondaryEmail"]
    assert "needs SOGO_D_AUTH_TYPE = plain" in multi.notes("SOGoPasswordRecoveryEnabled")


def test_scope_checks_and_duplicate_sources(multi):
    entry = [e for e in multi.entries("SOGoMaximumFailedLoginCount") if e["scope"] == "Domain acme.com"][0]
    assert entry["category"] == "DROPPED" and "ignored by SOGo 5 at domain level" in entry["note"]
    assert "AUTH_SETTINGS" not in multi.domain_file("others.org")["settings"]
    duplicates = [e for e in multi.entries("SOGoUserSources", "ERROR") if "duplicate source id public" in e["note"]]
    assert len(duplicates) == 1


def test_report_categories(multi):
    categories = {e["category"] for e in multi.report["entries"]}
    assert {
        "MIGRATED",
        "DEFAULT_PRESERVED",
        "DROPPED",
        "DEPLOYMENT",
        "UNKNOWN",
        "IGNORED_DEBUG",
        "MANUAL",
        "ERROR",
    } <= categories
    assert multi.entries("WOWorkersCount", "DEPLOYMENT")
    assert multi.entries("WOSomethingElse", "DEPLOYMENT")
    assert multi.entries("ImapDebugEnabled", "IGNORED_DEBUG")
    assert "did you mean SOGoMailDisplayAttachmentAbove" in multi.notes("SOGoMailDisplayAttachementAbove")
    assert "not-sogo5" in multi.notes("SOGoOpenIdHttpVersion")
    assert multi.entries("DayStartTime", "MIGRATED")  # legacy name
    markdown = (multi.out / "migration_report.md").read_text()
    assert markdown.index("### System") < markdown.index("### Default domain") < markdown.index("### Domain acme.com")


def test_top_level_only_gives_no_domain_file(tmp_path):
    result = migrate(tmp_path, "{ SOGoLanguage = French; }")
    assert not (result.out / "domains").exists()
    assert "SOGO_S_DO_DOMAIN" not in result.system
    assert result.users["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "French"


def test_domain_overriding_one_group_input(tmp_path):
    conf = """{ SOGoCalendarJitsiBaseUrl = "https://meet.example.com/";
                domains = { example.com = { SOGoCalendarJitsiRoomPrefix = "team/"; }; }; }"""
    result = migrate(tmp_path, conf)
    assert result.setting("SOGO_D_JITSI_BASE_URL") == "https://meet.example.com/"
    settings = result.domain_file("example.com")["settings"]
    assert settings["CALENDAR_CONTACT_SETTINGS"]["SOGO_D_JITSI_BASE_URL"] == "https://meet.example.com/team/"


def test_domain_only_in_login_type_by_domain(tmp_path):
    conf = """{ SOGoLoginTypeByDomain = { example.org = { type = plain; imapAuthMech = plain; }; }; }"""
    result = migrate(tmp_path, conf)
    settings = result.domain_file("example.org")["settings"]
    assert settings["MAIL_SETTINGS"]["SOGO_D_IMAP_AUTH_MECH"] == "plain"


def test_domain_name_question(tmp_path):
    conf = "{ domains = { acme = { SOGoMailDomain = acme.com; SOGoLanguage = German; }; }; }"
    result = migrate(tmp_path, conf)
    assert result.domain_file("acme")["domain_name"] == "acme"
    assert result.entries("domains.acme", "MANUAL")
    result = migrate(tmp_path, conf, "--domain-map", "acme=acme.com")
    assert result.domain_file("acme.com")["domain_name"] == "acme.com"
    assert not result.entries("domains.acme")
    assert result.report["domains"] == [{"sogo5_id": "acme", "sogo6_name": "acme.com", "how": "--domain-map"}]


def test_domain_name_hints(tmp_path):
    root = mig.PDict(
        {
            "domains": {
                "acme": {"SOGoMailDomain": "acme.com", "SOGoUserSources": [{"baseDN": "ou=users,dc=acme,dc=org"}]}
            }
        }
    )
    migration = mig.Migration(
        root, {}, mig.Schema.load(mig.HERE / "sogo6_schema.json"), mig.Options(), mig.Answers({}, {}, False), set()
    )
    assert migration.domain_hints("acme") == ["acme.com", "acme.org"]


def test_two_domains_with_the_same_name(tmp_path):
    conf = "{ domains = { a = { SOGoLanguage = German; }; b = { SOGoLanguage = French; }; }; }"
    result = migrate(tmp_path, conf, "--domain-map", "a=x.com", "--domain-map", "b=x.com")
    assert any("both map to x.com" in m["text"] for m in result.report["messages"])


@pytest.mark.parametrize(
    "mode, category, written", [("sogo5", "DEFAULT_PRESERVED", False), ("sogo6", "BEHAVIOUR_CHANGE", "<absent>")]
)
def test_defaults_policy(tmp_path, mode, category, written):
    result = migrate(tmp_path, "{ SOGoLanguage = French; }", "--defaults", mode)
    assert result.entries("SOGoEnableMailCleaning", category)
    assert result.setting("SOGO_D_MAIL_PURGE_ALLOW") == written
    assert result.entries("SOGoDisableSharing", category)
    assert result.setting("SOGO_D_FOLDER_DISABLE_SHARING") == ([] if mode == "sogo5" else "<absent>")
    assert not result.entries("SOGoCalendarDAVAccessEnabled")  # same default in both versions


def test_legacy_name_and_current_name(tmp_path):
    result = migrate(tmp_path, "{ Language = German; SOGoLanguage = French; }")
    assert result.users["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "French"
    assert "SOGoLanguage wins" in result.notes("Language")


def test_gnustep_defaults_override(tmp_path):
    defaults = tmp_path / "GNUstepDefaults"
    defaults.write_text("{ sogod = { SOGoLanguage = Italian; }; NSGlobalDomain = {}; }", encoding="utf-8")
    result = migrate(tmp_path, "{ SOGoLanguage = French; }", "--gnustep-defaults", str(defaults))
    assert result.users["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "Italian"


def test_several_config_files_later_wins(tmp_path):
    first = tmp_path / "debconf.conf"
    first.write_text("{ SOGoLanguage = German; SOGoTimeZone = Europe/Berlin; }", encoding="utf-8")
    result = migrate(tmp_path, "{ SOGoLanguage = French; }", "--config", str(first))
    # helpers passes sogo.conf first, then --config debconf.conf: the last one wins
    assert result.users["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "German"
    assert result.users["USER_GENERAL"]["SOGO_U_TIMEZONE"] == "Europe/Berlin"


def test_strict_dry_run_and_force(tmp_path, capsys):
    conf = tmp_path / "sogo.conf"
    conf.write_text("{ SOGoTypo = 1; }", encoding="utf-8")
    out = tmp_path / "out"
    assert mig.main(["--config", str(conf), "--dry-run", "--strict"]) == mig.EXIT_STRICT
    assert "# SOGo 5 -> SOGo 6 configuration migration report" in capsys.readouterr().out
    assert not out.exists()
    assert mig.main(["--config", str(conf), "--out", str(out), "--non-interactive"]) == mig.EXIT_OK
    assert mig.main(["--config", str(conf), "--out", str(out), "--non-interactive"]) == mig.EXIT_INPUT
    assert mig.main(["--config", str(conf), "--out", str(out), "--non-interactive", "--force"]) == mig.EXIT_OK


def test_no_generate_secrets(tmp_path):
    result = migrate(tmp_path, "{ SOGoLanguage = French; }", "--no-generate-secrets")
    assert 'SOGO_P_VOUCHER_SECRET="CHANGE_ME' in (result.out / "process.conf").read_text()
    assert any("placeholders" in m["text"] for m in result.report["messages"])


def test_questions_asked_on_a_terminal(tmp_path, monkeypatch):
    conf = tmp_path / "sogo.conf"
    conf.write_text("{ domains = { acme = { SOGoLanguage = German; }; }; }", encoding="utf-8")
    replies = iter(["not a host", "acme.com", "postgresql", "", "", "", "", "redis://r:6379/0"])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(replies))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "dbpass")
    out = tmp_path / "out"
    assert mig.main(["--config", str(conf), "--out", str(out)]) == mig.EXIT_OK
    assert (out / "domains" / "acme.com.json").exists()
    process = (out / "process.conf").read_text()
    assert 'SOGO_P_DB_TYPE="postgresql"' in process and 'SOGO_P_DB_PASS="dbpass"' in process
    stored = json.loads((out / "migration_answers.json").read_text())["answers"]
    assert stored == {
        "domain_name:acme": "acme.com",
        "process:SOGO_P_DB_TYPE": "postgresql",
        "process:SOGO_P_REDIS_URL": "redis://r:6379/0",
    }


def test_key_without_value_is_reported_dropped(tmp_path):
    result = migrate(tmp_path, "{\n  SOGoGlobalAddressBookFirstEntries = ;\n  SOGoLanguage = French;\n}")
    assert result.code == 0
    assert result.users["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "French"
    (entry,) = result.entries("SOGoGlobalAddressBookFirstEntries")
    assert (entry["category"], entry["scope"], entry["line"]) == ("DROPPED", "Input", f"{tmp_path}/sogo.conf:2")


def test_redis_question_has_no_hint(tmp_path):
    result = migrate(tmp_path, '{ SOGoMemcachedHost = "cache.example.com"; }')
    assert result.entries("SOGoMemcachedHost", "DEPLOYMENT")
    root = mig.PDict({"SOGoMemcachedHost": "cache.example.com"})
    migration = mig.Migration(
        root, {}, mig.Schema.load(mig.HERE / "sogo6_schema.json"), mig.Options(), mig.Answers({}, {}, False), set()
    )
    (redis,) = [q for q in migration.process_questions() if q.target == "SOGO_P_REDIS_URL"]
    assert redis.hint == ""


def to_xml_plist(value) -> bytes:
    """The parsed OpenStep fixture written back as an Apple XML plist."""
    return plistlib.dumps(value, fmt=plistlib.FMT_XML, sort_keys=False)


def test_xml_config_gives_the_same_result(tmp_path, multi):
    """The multi-domain fixture written as XML: same settings files, same report except the line numbers."""
    root, _, _ = mig.parse_plist_file(FIXTURES / "multi_domain.conf")
    xml_dir = tmp_path / "xml"
    xml_dir.mkdir()
    (xml_dir / "sogo.conf").write_bytes(to_xml_plist(root))
    args = [
        "--config",
        str(xml_dir / "sogo.conf"),
        "--out",
        str(xml_dir / "out"),
        "--non-interactive",
        "--files-root",
        str(FIXTURES / "files"),
        "--answers",
        str(tmp_path / "answers.json"),
        "--openid-redirect",
        "https://mail.acme.com/",
    ]
    assert mig.main(args) == 0
    xml = Result(0, xml_dir / "out")
    assert xml.domain == multi.domain
    assert xml.users == multi.users
    for name in ("acme.com", "others.org"):
        assert xml.domain_file(name) == multi.domain_file(name)

    def summary(result):
        return sorted((e["key"], e["scope"], e["category"], e["note"]) for e in result.report["entries"])

    assert summary(xml) == summary(multi)
    lines = [e["line"] for e in xml.report["entries"] if e["key"] == "SOGoLanguage" and e["line"]]
    assert lines and all(line.startswith(f"{xml_dir}/sogo.conf:") for line in lines)


def test_xml_typed_values(tmp_path):
    conf = tmp_path / "sogo.conf"
    conf.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
  <key>SOGoMaximumFailedLoginCount</key><integer>5</integer>
  <key>SOGoVacationEnabled</key><true/>
  <key>SOGoMailAuxiliaryUserAccountsEnabled</key><true/>
  <key>SOGoMailCustomFromEnabled</key><false/>
  <key>SOGoSoftQuotaRatio</key><real>0.9</real>
  <key>SOGoDayStartTime</key><integer>8</integer>
  <key>NGImap4ConnectionTimeout</key><integer>45</integer>
  <key>SOGoGlobalAddressBookFirstEntries</key>
  <key>SOGoDisableSharing</key><array><string>Mail</string></array>
</dict></plist>""",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    assert mig.main(["--config", str(conf), "--out", str(out), "--non-interactive"]) == 0
    result = Result(0, out)
    assert result.setting("SOGO_D_LOGIN_CHECK_MAX_ATTEMPT") == 5
    assert result.setting("SOGO_D_VACATION_ENABLED") is True
    assert result.setting("SOGO_D_ALLOW_EXT_MAIL_ACCOUNT") is True
    assert result.setting("SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED") is False
    assert result.setting("SOGO_D_SOFT_EMAIL_QUOTA") == 9000
    assert result.setting("SOGO_U_WORKDAY_START_TIME") == "08:00"
    assert result.setting("SOGO_D_IMAP_TIMEOUT") == 45
    assert result.setting("SOGO_D_FOLDER_DISABLE_SHARING") == ["mail"]
    (entry,) = result.entries("SOGoGlobalAddressBookFirstEntries")
    assert (entry["category"], entry["line"]) == ("DROPPED", f"{conf}:10")
    assert result.entries("SOGoMaximumFailedLoginCount")[0]["line"] == f"{conf}:3"

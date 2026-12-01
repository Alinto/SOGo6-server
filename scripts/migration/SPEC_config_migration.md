# SOGo 5 → SOGo 6 configuration migration — specification

Status: draft for review. No code written yet.

## 1. Goal

Give a SOGo 5 administrator one command that reads their `sogo.conf` and produces
a SOGo 6 configuration that works the same way, plus a report that lists everything
that was not migrated and why.

```
sogo5-config-migrate --config /etc/sogo/sogo.conf --out ./sogo6-config/
```

Output:

| File                      | SOGo 6 target                                   | Loaded by                                   |
|---------------------------|-------------------------------------------------|---------------------------------------------|
| `process.conf`            | `ProcessSetting` (env / `KEY=value`)            | `/etc/sogo/process.conf` or container env   |
| `system_settings.json`    | `SystemSettings`                                | `SOGO_INIT_SYSTEM_SETTINGS_PATH`            |
| `domain_settings.json`    | `DomainSettings`: default domain + domain diffs | `SOGO_INIT_DOMAIN_SETTINGS_PATH` (see §9.1)  |
| `user_settings.json`      | `UserSettings` defaults set by the admin        | not loadable yet (see §9.2)                 |
| `migration_report.md`     | human report                                    | the admin                                   |
| `migration_report.json`   | machine report (same content)                   | CI, support, tooling                        |

### Non-goals

- Migrating data: user profiles, preferences stored in the database, ACLs,
  calendars, contacts, sieve scripts already on the server. That is a separate tool.
  This script only handles `sogo.conf`.
- Writing to a running SOGo 6 (database or admin API). The script only writes files.
- Producing gunicorn, Docker or Kubernetes configuration. The report gives hints
  for those parameters (§8.3), nothing more.

## 2. Constraints

- **Python standard library only.** Modules used: `argparse`, `json`, `re`,
  `dataclasses`, `pathlib`, `urllib.parse`, `difflib`, `secrets`, `zoneinfo`,
  `logging`, `os`, `sys`.
  - `plistlib` cannot be used: it reads only XML and binary plists, not the
    OpenStep/GNUstep text format of `sogo.conf`. A small parser is part of the
    script (§4).
  - No `marshmallow`. Validation uses a JSON snapshot of the SOGo 6 schemas (§6.1).
- **Python ≥ 3.9** (`zoneinfo`, `dataclasses`, `str.removeprefix`). No 3.10+ syntax
  (`match`, `X | Y` in runtime annotations), so it runs on the SOGo 5 host
  (Debian 11, Ubuntu 22.04, RHEL 9). On older hosts, copy `sogo.conf` and run
  the script elsewhere (for example in the SOGo 6 backend container).
- Read-only on its inputs. It never connects to LDAP, SQL, IMAP or anything else.
- Deterministic: the same input gives byte-identical output (sorted keys, stable
  ordering, generated secrets excepted, see `--no-generate-secrets`).

## 3. Command line

```
sogo5-config-migrate
  --config PATH            SOGo 5 plist. Repeatable; merged in order, later wins.
                           Mirrors SOGo 5: /etc/sogo/debconf.conf then /etc/sogo/sogo.conf.
  --gnustep-defaults PATH  Optional ~sogo/GNUstep/Defaults/.GNUstepDefaults; its "sogod"
                           domain overrides the --config files, like SOGo 5 does.
  --out DIR                Output directory (created if missing).
  --force                  Overwrite existing output files.
  --dry-run                Write nothing; print the report to stdout.
  --defaults {sogo5,sogo6} sogo5 (default): when a key is absent from sogo.conf and the
                           SOGo 5 default differs from the SOGo 6 default, write the
                           SOGo 5 default explicitly to keep behaviour. sogo6: keep the
                           SOGo 6 default and list the change in the report (§7).
  --domain-map OLD=NEW     Rename a SOGo 5 domain id to a SOGo 6 domain name (repeatable, §5.4).
  --files-root DIR         Prefix for file paths found in sogo.conf (template files, keys),
                           to read them from a copy of the old host's filesystem.
  --no-generate-secrets    Write placeholders instead of random secrets in process.conf.
  --strict                 Exit with an error if anything is UNKNOWN, MANUAL or ERROR.
  --report-format {md,json,both}  Default: both.
```

Exit codes: `0` done (warnings possible), `1` done but `--strict` triggered,
`2` input error (file missing, plist syntax error), `3` internal error.

Output files with secrets (`process.conf`, `domain_settings.json`) are created with mode `0600`.

## 4. Stage 1 — parse the plist

A recursive-descent parser for the OpenStep text format as accepted by GNUstep
(`NSDictionary dictionaryWithContentsOfFile:`):

| Element       | Syntax                                                                 |
|---------------|------------------------------------------------------------------------|
| Dictionary    | `{ key = value; ... }`. Last `;` optional before `}`. Key is a string. |
| Array         | `( v1, v2, ... )`. Trailing comma accepted.                            |
| Quoted string | `"..."` with escapes `\" \\ \n \t \r \UXXXX \ooo` (octal)               |
| Bare string   | `[A-Za-z0-9_$+/:.@%-]+` (so `YES`, `10`, `smtp`, `Europe/Paris`, `imapd:993`) |
| Data          | `<0fbd 7a>` → bytes (reported as UNSUPPORTED if found on a migrated key) |
| GNUstep typed | `<*I12>` int, `<*R1.5>` real, `<*BYES>` bool, `<*D2024-01-01 ...>` date |
| Comments      | `// ...` to end of line, `/* ... */` (not nested)                      |

- The root must be a dictionary.
- Every scalar stays a **string** at this stage (like SOGo 5: `YES` and `10` are
  strings until a getter reads them). Typed `<*...>` values keep their type.
- Duplicate key in one dictionary: last one wins (NSDictionary behaviour), reported
  as WARNING with both line numbers.
- Syntax error: stop, exit `2`, print `file:line:column` and the expected token.
- Every node keeps its source line, so the report can point to it.

Multiple files: shallow merge of the root dictionaries in order (SOGo 5 does
`addEntriesFromDictionary:`, so a key in a later file replaces the whole value,
including `domains`).

## 5. Stage 2 — resolve SOGo 5 scopes

### 5.1 SOGo 5 model

- Top-level keys: system values, also the parent of every domain.
- `domains = { <id> = { ... }; }`: per-domain values. A domain dictionary inherits
  every key it does not define from the top level (`SOGoDomainDefaults` with the
  system defaults as parent). The override is **shallow**: a dict or array value in
  a domain replaces the top-level value as a whole.
- Every documented parameter has a scope S (system only), D (domain) or U (user,
  the domain/system value is the user's default). The list comes from the
  Installation Guide tables and is stored in the equivalence table (§6.2).
- `SOGoUserSources`: top-level sources are registered for **all** domains; a
  domain's sources are registered for that domain only. Runtime result: a domain's
  users see the global sources plus their domain's sources. A duplicate `id` is
  skipped (first registered wins: top level first, then domains in file order).
- `SOGoLoginTypeByDomain = { login_default = {...}; <domain> = {...}; }`
  (undocumented, read by `SOGoSystemDefaults`): per-domain authentication type and
  OpenID settings, plus `imapAuthMech` / `smtpAuthMech`. When present it wins over
  `SOGoAuthenticationType` and the `SOGoOpenId*` keys.

### 5.2 SOGo 6 model

- `system_settings.json`: one `SYSTEM_SETTINGS` block.
- Default domain settings: applied to every domain.
- Per-domain settings: stored as a **diff** against the default and applied with
  JSON merge patch (`app.utils.dict.merge_patch`). Merge patch is **deep**:
  - scalar or list in the diff → replaces the default value;
  - dict in the diff → merged key by key. For `USER_SOURCE` (dict keyed by
    `US_UID`) this means a domain's sources are **added** to the default ones,
    which matches SOGo 5 runtime semantics (5.1);
  - `null` in the diff → removes the key.
- User defaults: one block per user subparent (`USER_GENERAL`, ...), applied when
  a profile is created.

### 5.3 Algorithm: resolve, then transform, then diff

Never translate the `domains` dictionary key by key: several SOGo 6 keys are built
from more than one SOGo 5 key (Jitsi URL, IMAP URL, forward constraints), so a
domain that overrides only one of them must still produce the right SOGo 6 value.

```
top      = merged root dictionary (minus "domains", "SOGoLoginTypeByDomain")
domains  = root.get("domains", {})
login_by = root.get("SOGoLoginTypeByDomain", {})

# 1. System and process: top level only
system6, process6 = transform(top, scopes={S}, targets={process, system})

# 2. Default domain and default user preferences
eff_default = top + login_by["login_default"] (mapped, see 5.5)
default6, user_default6 = transform(eff_default, targets={domain, user})
default6.USER_SOURCE = sources(top.SOGoUserSources)

# 3. Each SOGo 5 domain
for id, dom in domains:                       # file order
    name = domain_name(id, dom)               # 5.4
    check_scope(dom)                          # S keys inside a domain → WARNING, ignored (5.6)
    eff = shallow_merge(top, dom) + login_by.get(id)
    d6, u6 = transform(eff, targets={domain, user})
    d6.USER_SOURCE = sources(dom.SOGoUserSources) if defined else {}   # not inherited: already in default
    diff_d = diff(d6, default6)               # same logic as ModuleAdminConfig._compute_diff
    diff_u = diff(u6, user_default6)
    emit domain {name, description: "Migrated from SOGo 5 domain '<id>'", settings: diff_d}
    emit user defaults for name: diff_u

# 4. Domains only listed in SOGoLoginTypeByDomain (not in "domains") get an entry too.
# 5. SOGO_S_DO_DOMAIN = true if at least one domain entry was emitted.
```

`transform()` is Stage 3. `diff()` drops keys equal to the default; for lists it
compares the whole list.

### 5.4 Domain names

A SOGo 5 domain id is a label, not always a mail domain (for example `others`
with SQL `DomainFieldName`). SOGo 6 uses the user's mail domain. For each id:

1. `--domain-map id=name` given → use it.
2. id is a valid hostname (RFC 1123, contains a dot) → use it.
3. `SOGoMailDomain` set in that domain → use it, WARNING.
4. Otherwise → MANUAL: the domain is written under its id and flagged; the admin
   must fix it before import.

Two ids mapping to the same name → ERROR.

### 5.5 `SOGoLoginTypeByDomain` entries

| Entry key                       | SOGo 6 target                       |
|---------------------------------|-------------------------------------|
| `type` (`plain`, `openid`, ...) | `SOGO_D_AUTH_TYPE`                  |
| `SOGoOpenId*`                   | same as the top-level keys (§6.3)   |
| `imapAuthMech`                  | `SOGO_D_IMAP_AUTH_MECH`             |
| `smtpAuthMech`                  | `SOGO_D_SMTP_AUTH_MECH`             |
| anything else                   | UNKNOWN                             |

### 5.6 Scope checks

- An S key inside `domains.<id>` is ignored by SOGo 5. The script keeps that
  behaviour: not migrated, WARNING "ignored by SOGo 5 at domain level; SOGo 6 can
  set `<target>` per domain if you want it".
- A key whose SOGo 5 scope is unknown (not in the table) → UNKNOWN (§8.2).
- Duplicate source `id` (top level vs domain, or between domains) → ERROR, the
  first one is kept, as in SOGo 5.

## 6. Stage 3 — transform

### 6.1 SOGo 6 schema snapshot

The script must know, for every SOGo 6 key: its file (process/system/domain/user),
its subparent, its type, its allowed values and its default. It cannot import
marshmallow, so this comes from a committed JSON snapshot:

- `scripts/migration/sogo6_schema.json`, generated by
  `scripts/migration/dump_sogo6_schema.py`. The generator runs in the backend
  environment (it imports `app.config.settings.*` and pydantic for `ProcessSetting`);
  it is a developer tool, not shipped to admins, so the stdlib rule does not apply to it.
- A backend test regenerates the snapshot and fails if it differs from the committed
  file, so the snapshot cannot drift from the schemas.

Snapshot entry:

```json
"SOGO_D_IMAP_PORT": {"file": "domain", "subparent": "MAIL_SETTINGS",
                     "type": "int", "default": 143, "range": [1, 65535]}
```

Routing is done **by target key** through the snapshot, never by which dictionary of
`paramsEquivalence.py` the source key is in (several are in the wrong one, §10.2).

Validation before writing: type, `OneOf` choices, ranges, required fields of
duplicable blocks (`US_UID`, `US_NAME`, `US_TYPE`, `US_CAN_AUTH`,
`US_IS_ADDRESSBOOK`, `US_HAS_RESOURCE`), and the `dependencies` / `is_required`
rules. A value that fails → not written, ERROR in the report with the SOGo 5 line.

Optional: when run inside the SOGo 6 backend container, `--validate-with-app`
imports the real schemas and runs `check_data_for_sogo_schemas` on the output.

### 6.2 Equivalence table

`paramsEquivalence.py` stays the single source of truth, but a value can now be:

| Value                      | Meaning                                                             |
|----------------------------|---------------------------------------------------------------------|
| `"SOGO_X_KEY"`             | Direct copy with type coercion (bool, int, list, str).              |
| `Rule(...)`                | Transform: one or more targets, a function, notes.                  |
| `None`                     | Dropped on purpose. The comment becomes the report reason.          |
| `""`                       | No decision yet in SOGo 6 (TODO). Reported as NOT_DECIDED.          |

```python
@dataclass(frozen=True)
class Rule:
    targets: tuple[str, ...]            # SOGo 6 keys written by this rule
    fn: Callable | None = None          # (value, ctx) -> dict[target, value]
    sogo5_scope: str = "D"              # "S", "D" or "U" (from the Installation Guide)
    sogo5_default: Any = MISSING        # value SOGo 5 uses when the key is absent
    category: str = "MIGRATED"          # or DEPLOYMENT, MANUAL, ...
    note: str = ""                      # shown in the report
    group: str | None = None            # rules sharing a group run once together
```

- `sogo5_scope` and `sogo5_default` are also filled for `None` / `""` entries
  (a small `SOGO5_META` dict), so the scope check and the defaults policy work
  for every known key.
- `group`: multi-key rules (Jitsi base URL + room prefix, forward constraints +
  domains, calendar categories + colors) run once per scope with all their inputs.
- Every documented SOGo 5 key and every key read by the SOGo 5 code must be in the
  table. The keys missing today are listed in §10.2.

### 6.3 Value coercion (SOGo 5 semantics)

- **Bool**: like `-[NSString boolValue]`: true if the trimmed string starts with
  `Y`, `y`, `T`, `t` or a digit `1`–`9`; false otherwise. `<*BYES>` is a bool.
- **Int**: `int(str)`; a decimal string (`300.0`) → int, WARNING if it was not whole.
- **List**: array as is; a single string where a list is expected → one-item list
  (SOGo 5 accepts both for several keys).
- **Case**: SOGo 5 enums are matched case-insensitively and mapped to the SOGo 6 spelling.

### 6.4 Transform catalogue (non-trivial rules)

| SOGo 5                                                   | SOGo 6                                                                                     |
|----------------------------------------------------------|--------------------------------------------------------------------------------------------|
| `SOGoAuthenticationType` (empty, `LDAP`, `SQL`, `cas`, `saml2`, `openid`) | `SOGO_D_AUTH_TYPE`: empty/`ldap`/`sql` → `plain`, others lowercased. `saml2` → MANUAL (SOGo 6 SAML2 not done). |
| `SOGoIMAPServer` `imaps://h:993`, `imap://h:143/?tls=YES`, `h`  | `SOGO_D_IMAP_SERVER`, `_PORT` (default 143, 993 for imaps), `_ENCRYPTION` (`SSL/TLS`, `StartTLS`, `None`). `tlsVerifyMode` → WARNING, not migrated. |
| `SOGoSieveServer` `sieve://h:4190/?tls=YES`              | `SOGO_D_SIEVE_SERVER`, `_PORT`, `_ENCRYPTION`.                                              |
| `SOGoSMTPServer` `smtp://h:p`, `smtps://h`, `h:p`, `?tls=YES` | `SOGO_D_SMTP_SERVER`, `_PORT` (25, or 465 for smtps), `_ENCRYPTION`. SOGo 5 default `smtp://localhost` is written explicitly (§7). |
| `SOGoSMTPAuthenticationType` (`PLAIN`, `xoauth2`)        | `SOGO_D_SMTP_AUTH_MECH` lowercased; absent → `None`.                                       |
| `NGImap4AuthMechanism` (`plain`, `xoauth2`, `SAML`)      | `SOGO_D_IMAP_AUTH_MECH`; absent → `login`; `SAML` → MANUAL.                                 |
| `SOGoSieveFolderEncoding` `UTF-7`                        | `SOGO_D_SIEVE_FOLDER_ENCODING` `utf-7` / `utf-8`.                                          |
| `SOGoSieveScriptHeader/FooterTemplateFile` (path)        | `SOGO_D_SIEVE_HEADER/FOOTER` = file content, read from `--files-root` + path. Unreadable → MANUAL. |
| `SOGoCalendarJitsiBaseUrl` + `SOGoCalendarJitsiRoomPrefix` | `SOGO_D_JITSI_BASE_URL` = base URL joined with prefix (group rule). Format to confirm (§11). |
| `SOGoEnablePublicAccess`                                 | `SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE` **and** `SOGO_D_CARDAV_PUBLIC_ACCESS_ENABLE`.         |
| `SOGoDisableSharing`, `SOGoDisableExport`, `SOGoDisableSharingAnyAuthUser` (`Mail`, `Calendar`, `Contacts`) | `SOGO_D_FOLDER_DISABLE_*` with `mail`, `calendar`, `contact`. |
| `SOGoCreateIdentitiesDisabled`                           | `SOGO_D_IDENTITIES_ENABLED` = **not** value.                                               |
| `SOGoSearchMinimumWordLength` n                          | `SOGO_D_AUTOCOMPLETION_MIN_LEN` = n + 1 (min 2).                                           |
| `SOGoSoftQuotaRatio` (0 < x ≤ 1)                         | `SOGO_D_SOFT_EMAIL_QUOTA` = round(x × 10000).                                              |
| `SOGoMailJunkSettings {vendor; junkEmailAddress; notJunkEmailAddress; limit}` | `SOGO_D_MAIL_JUNK_SETTINGS` = `mail`, `_SPAM`, `_HAM`. `vendor` ≠ `generic` → MANUAL; `limit` dropped. |
| `SOGoForwardConstraints` 0/1/2/3 + `SOGoForwardConstraintsDomains` | `SOGO_D_FORWARD_ALLOW_{USER,SOGO,EXT}_DOMAIN` + `SOGO_D_FORWARD_WHITELIST`: 0 → all true; 1 → ext false; 2 → user and sogo false; 3 → ext false + whitelist. (Today mapped to `None`; proposal.) |
| `SOGoFoldersSendEMailNotifications` (D)                  | user defaults `SOGO_U_CALENDAR_CREATION_NOTIF` and `SOGO_U_ADDRESSBOOK_CREATION_NOTIF`.    |
| `SOGoDisableOrganizerEventCheck` (S)                     | user default `SOGO_U_DAV_FORCE_SYNC_FROM_CLIENT` (in every domain's user defaults).        |
| `SOGoDomainAllowed`                                      | `SOGO_S_KNOWN_DOMAIN`.                                                                     |
| `SOGoDayStartTime` / `SOGoDayEndTime` `8`                | `SOGO_U_WORKDAY_START_TIME` / `_END_TIME` `08:00`.                                         |
| `SOGoTimeFormat`, `SOGoShortDateFormat`, `SOGoLongDateFormat` (strftime) | `SOGO_U_TIME_FORMAT`, `SOGO_U_SHORT_DATE`, `SOGO_U_LONG_DATE` in the UI token format (`%H`→`HH`, `%M`→`mm`, `%d`→`dd`, `%b`→`MMM`, `%B`→`MMMM`, `%A`→`EEEE`, `%y`→`yy`, `%Y`→`yyyy`, ...). Unknown directive → MANUAL. Target token set to confirm with the frontend. |
| `SOGoFirstWeekOfYear`                                    | `SOGO_U_CALENDAR_WEEK_NUMBER_FORMAT`: `First4DayWeek` → `%V`; `FirstFullWeek` → `%U` if first day is Sunday else `%W`; `January1` → no equivalent, MANUAL. |
| `SOGoCalendarWeekdays` (`SU`, `MO`, ...)                  | `SOGO_U_CALENDAR_DAYS_SHOWED` (0 = Sunday … 6).                                            |
| `SOGoCalendarDefaultReminder` `-PT15M`, `-P1D`, `NONE`   | `SOGO_U_EVENT_DEFAULT_REMINDER` in minutes as string. Target format to confirm (TODO in schema). |
| `SOGoCalendarCategories` + `SOGoCalendarCategoriesColors` (dict name → color) | `SOGO_U_CALENDAR_CATEGORIES` list of `{name, color, is_default}`; `is_default` true for names in the SOGo 5 built-in list. |
| `SOGoMailLabelsColors` `{ $label1 = (name, color); }`    | `SOGO_U_MAIL_CATEGORIES` same shape. `$forwarded`, `$mdnsent` are system flags → dropped. |
| `SOGoContactsCategories` (names only)                    | `SOGO_U_CONTACT_CATEGORIES`; `color` is required in SOGo 6 → a default color, WARNING.     |
| `SOGoMailUseSignatureOnNew/Reply/Forward`                | `SOGO_U_USE_SIGNATURE` list (group rule).                                                  |
| `SOGoMailDisplayAttachmentAbove` bool                    | `SOGO_U_ATTACHMENT_POSITION` `above` / `below`.                                            |
| `SOGoMailMessageForwarding` `inline` / `attached`        | `SOGO_U_MAIL_FORWARDING_FORMAT` `inline` / `attachment`.                                   |
| `SOGoRefreshViewCheck` `manually`, `every_minute`, `every_N_minutes`, `once_per_hour` | `SOGO_U_REFRESH_MAIL_VIEW` 0, 1, N, 60.                      |
| `SOGoLoginModule` `Mail`, `Calendar`, `Contacts`, `Last` | `SOGO_U_FIRST_MODULE` `mail`, `calendar`, `contact`, `last`.                               |
| `SOGoTimeZone`                                           | `SOGO_U_TIMEZONE`, checked with `zoneinfo.available_timezones()` (skipped with a WARNING if the host has no tz database). |
| `SOGoSieveFilters`                                       | MANUAL: SOGo 5 stores a filter structure, SOGo 6 expects a sieve script. Generating sieve is out of scope for v1. |
| `SOGoProfileURL` `mysql://u:p@h:3306/db/table`           | `process.conf` `SOGO_P_DB_TYPE/HOST/PORT/USER/PASS/NAME` (URL-decoded). `oracle://` → ERROR. Other `OCS*URL` keys: dropped (SOGo 6 has its own tables). |

### 6.5 User sources (`SOGoUserSources` entries)

Each array entry becomes `USER_SOURCE.<US_UID>`. Rules:

- `type`: absent or `ldap` → `ldap`; `sql` → `db`.
- `id` → `US_UID`; `US_NAME` (required) = `displayName` or `id`; `displayName` → `US_DISPLAY_NAME`.
- `canAuthenticate`, `isAddressBook` → `US_CAN_AUTH`, `US_IS_ADDRESSBOOK` (absent = false, like SOGo 5).
- `US_HAS_RESOURCE` (required, no SOGo 5 key) = true if `KindFieldName` or
  `MultipleBookingsFieldName` is set, else false. LDAP `objectClass: CalendarResource`
  detection is not covered → note in the report.
- `listRequiresDot` → `US_AUTO_SEARCH` = **not** value (SOGo 5 default YES → false).
- SOGo 5 defaults that differ from SOGo 6 are always written:
  - LDAP: `CNFieldName` `cn`, `UIDFieldName` `uid`, `IDFieldName` `cn` (SOGo 6 default `uid`),
    port `389` (SOGo 6 default is `390`).
  - SQL: `US_FIELD_UID` `c_uid`, `US_FIELD_CN` `c_cn`, `US_DB_FIELD_PWD` `c_password`,
    `US_MAIL` `["mail"]` (+ `MailFieldNames`).
- LDAP `hostname`: plain host, or `ldap://h:p` / `ldaps://h:p` → `US_LDAP_HOSTNAME`,
  `US_LDAP_PORT`, `US_LDAP_ENCRYPTION`. `port` and `encryption` (`SSL` → `SSL/TLS`,
  `STARTTLS` → `StartTLS`) are used when given separately. Several hosts → first one + WARNING.
- `bindPassword` → `US_LDAP_BIND_DN_PWD`; `passwordPolicy` → `US_LDAP_PWD_POLICY`.
- SQL `viewURL` `mysql://u:p@h:p/db/table` → `US_DB_TYPE/USER/PASS/HOST/PORT/NAME/TABLE`.
- `userPasswordAlgorithm` lowercased (`SHA256.HEX` → `sha256.hex`), checked against the
  SOGo 6 list. `keyPath` → `US_SIM_KEY_TYPE` = `path`, `US_SIM_KEY_VALUE` = path.
- `userPasswordPolicy` list of `{label; value}` → `US_DB_PWD_POLICY` = true and
  `POLICY_MIN_LENGTH` → `US_DB_PWD_LEN_MIN`, `POLICY_MIN_UPPERCASE_LETTER` → `_UPPERCASE_MIN`,
  `POLICY_MIN_LOWERCASE_LETTER` → `_LOWERCASE_MIN`, `POLICY_MIN_DIGIT` → `_DIGITS_MIN`,
  `POLICY_MIN_SPECIAL_SYMBOLS` → `_SPECIAL_MIN`. Other labels → MANUAL.
- `authenticationFilter` (SQL) and `filter` (LDAP) use EOQualifier syntax
  (`(description!='location')`). SOGo 6 `US_FILTER` uses its own syntax
  (`attr == value`, ` AND `, ` OR `, parentheses). Best-effort translation for that
  subset, always flagged REVIEW; anything else → MANUAL with the original string.
- `ModulesConstraints {Mail = {...}; Calendar = {...}; ActiveSync = {...}}` → `US_MODULE_ACCESS`
  (`Mail`, `Calendar`, `Contact`); `ActiveSync` dropped with a note.
- `mapping` → `US_MAPPING` as is, REVIEW (still TODO in SOGo 6).
- Domain-level keys that SOGo 6 stores per source (`SOGoLDAPContactInfoAttribute`,
  `SOGoLDAPQueryTimeout`) are copied into every source of that scope that does not set them.
- `DomainFieldName`, `modifiers`, `objectClasses`, `abOU`, `disableSubgroups`,
  `globalAddressBookFirstEntriesCount`, `MSExchangeHostname` → dropped, with reason.
  `DomainFieldName` gets a WARNING: SQL multi-domain sources change behaviour.
- Unknown key inside a source → UNKNOWN with a "did you mean" hint (`difflib`), for example
  `PasswordPolicy` → `passwordPolicy`, `bindbindAsCurrentUser` → `bindAsCurrentUser`.
- `US_LDAP_CA_PATH`: no SOGo 5 key; never written (the SOGo 6 validator checks the file exists).

## 7. Defaults policy

For each SOGo 6 key reachable from a SOGo 5 key, the script knows three values:
the SOGo 5 explicit value (if any), the SOGo 5 default (`Rule.sogo5_default`, from
`SOGoDefaults.plist` and the "Defaults to … when unset" lines of the guide) and the
SOGo 6 default (snapshot).

| Case                                                         | `--defaults sogo5` (default)              | `--defaults sogo6`              |
|--------------------------------------------------------------|-------------------------------------------|---------------------------------|
| Key set in sogo.conf                                         | transform, write                          | transform, write                |
| Absent, transform(SOGo 5 default) == SOGo 6 default          | not written                               | not written                     |
| Absent, transform(SOGo 5 default) ≠ SOGo 6 default           | written, category DEFAULT_PRESERVED       | not written, BEHAVIOUR_CHANGE   |

Main differences found today (SOGo 5 → SOGo 6 default):

| SOGo 6 key                                         | SOGo 5 default | SOGo 6 default        |
|----------------------------------------------------|----------------|-----------------------|
| `SOGO_D_FOLDER_DISABLE_SHARING / _EXPORT / _ANY_AUTH` | nothing disabled | everything disabled |
| `SOGO_D_MAIL_FILTERING_ENABLED`, `SOGO_D_VACATION_ENABLED`, `SOGO_D_FORWARD_ENABLED`, `SOGO_D_NOTIFY_ENABLED` | false | true |
| `SOGO_D_JITSI_LINK_ENABLED`                         | false          | true                  |
| `SOGO_D_PWD_RECOVERY`                               | false          | true                  |
| `SOGO_D_IDENTITIES_ENABLED`                         | true           | false                 |
| `SOGO_D_MAIL_PURGE_ALLOW`                           | false          | true                  |
| `SOGO_D_REMINDER_ALLOW_MAIL`                        | false          | true                  |
| `SOGO_U_CALENDAR_CREATION_NOTIF` / `_ADDRESSBOOK_`  | false          | true                  |
| `SOGO_D_SMTP_SERVER` / `SOGO_D_IMAP_SERVER`         | `localhost`    | empty                 |
| `US_LDAP_PORT`, `US_LDAP_ID`, SQL field names       | see §6.5       |                       |

`SOGO_D_LOGIN_MFA` (SOGo 6 default true) has no SOGo 5 equivalent key (TOTP was a
per-user setting): reported as BEHAVIOUR_CHANGE in both modes, not written.

## 8. Report

### 8.1 Categories

Each SOGo 5 key found in the input (including keys inside `domains.*`,
`SOGoLoginTypeByDomain.*` and each user source) gets exactly one line:

| Category            | Meaning                                                                            |
|---------------------|------------------------------------------------------------------------------------|
| MIGRATED            | Copied or transformed. Shows target keys and the file.                              |
| DEFAULT_PRESERVED   | Not in sogo.conf; SOGo 5 default written explicitly (§7).                           |
| BEHAVIOUR_CHANGE    | SOGo 6 behaves differently and the script could not or was told not to keep it.     |
| DROPPED             | Known, intentionally not migrated (`None`). Reason from the equivalence table.      |
| DEPLOYMENT          | Belongs to gunicorn / Docker / Kubernetes / reverse proxy now (§8.3).               |
| NOT_DECIDED         | SOGo 6 has no decision yet (`""` in the table).                                    |
| MANUAL              | Must be done by hand (sieve filters, SAML2, unreadable file, untranslatable filter). |
| UNKNOWN             | Not in the equivalence table. Sub-tag: `sogo5-known` (documented or read by SOGo 5 code, the table must be completed) or `not-sogo5` (typo or dead key; SOGo 5 ignored it too) with a "did you mean". |
| IGNORED_DEBUG       | Debug and logging keys (`*DebugEnabled`, `NGLogDefaultLogLevel`, `ImapDebugEnabled`, ...). |
| ERROR               | Invalid value, conflict, or failed validation. Not written.                         |

The report also has: input files and their hash, the domain mapping table (§5.4), the
list of secrets written (key names only, values never printed), and the list of
values required in `process.conf` that have no SOGo 5 source.

### 8.2 Layout of `migration_report.md`

1. Summary: counts per category; `ACTION REQUIRED` list first (ERROR, MANUAL, required env values).
2. Per scope (System, Default domain, each domain, each user source): table
   `SOGo 5 key | line | category | SOGo 6 target(s) | note`.
3. Behaviour changes.
4. Deployment hints.

`migration_report.json` holds the same entries as a list of objects
(`key`, `scope`, `file`, `line`, `category`, `targets`, `note`).

### 8.3 Deployment hints

| SOGo 5                         | Hint                                                         |
|--------------------------------|--------------------------------------------------------------|
| `WOPort`                       | gunicorn `bind`                                              |
| `WOWorkersCount`               | gunicorn `workers`                                           |
| `WOListenQueueSize`            | gunicorn `backlog`                                           |
| `WOWatchDogRequestTimeout`     | gunicorn `timeout` (SOGo 5 value is in minutes)              |
| `WOMaxUploadSize`, `SOGoMaximumMessageSizeLimit` | Flask `MAX_CONTENT_LENGTH`, reverse proxy body size |
| `SxVMemLimit`                  | container memory limit                                       |
| `WOPidFile`, `WOLogFile`       | none (SOGo 6 log path: `SOGO_LOG_PATH`)                      |
| `SOGoMemcachedHost`            | replaced by Redis: set `SOGO_P_REDIS_URL`                    |
| `SOGoSecretValue`, `SOGoSecretType` | not migrated; keep the value, the data migration needs it to decrypt SOGo 5 data |

## 9. Output formats

### 9.1 `process.conf` and the JSON files

`process.conf`: `KEY="value"` lines, values double-quoted with `\` and `"` escaped
(dotenv rules used by pydantic-settings), grouped and commented like
`scripts/init/process.conf`.

- Required with no SOGo 5 source: `SOGO_P_REDIS_URL` → empty value + ACTION REQUIRED
  (the `SOGoMemcachedHost` host is given as a hint).
- Secrets: `SECRET_KEY` (64 hex), `SOGO_P_VOUCHER_SECRET` (32 chars `[A-Za-z0-9_-]`),
  `SOGO_AES_ENC_KEY` (32 chars), `SOGO_P_ADMIN_PWD` → generated with `secrets`
  unless `--no-generate-secrets`.
- `SOGO_INIT_SYSTEM_SETTINGS_PATH` / `SOGO_INIT_DOMAIN_SETTINGS_PATH` →
  `/etc/sogo/system_settings.json` / `/etc/sogo/domain_settings.json`.

`system_settings.json`:

```json
{"settings": {"SYSTEM_SETTINGS": {"SOGO_S_DO_DOMAIN": true, "SOGO_S_KNOWN_DOMAIN": ["example.org"]}}}
```

`domain_settings.json`: the current init format (`settings` = default domain),
plus a `domains` list whose items are the payload of the admin "create domain" call:

```json
{
  "settings": {"AUTH_SETTINGS": {...}, "USER_SOURCE": {"public": {...}}, "MAIL_SETTINGS": {...}, ...},
  "domains": [
    {"domain_name": "example.org",
     "domain_description": "Migrated from SOGo 5 domain 'example.org'",
     "settings": {"USER_SOURCE": {"public2": {...}}, "MAIL_SETTINGS": {"SOGO_D_IMAP_SERVER": "..."}}}
  ]
}
```

Today `check_basic_config()` reads only `settings`; `domains` is ignored until the
loader is extended (§10.1, point 1).

### 9.2 `user_settings.json`

```json
{
  "settings": {"USER_GENERAL": {"SOGO_U_LANGUAGE": "Japanese", "SOGO_U_TIMEZONE": "Europe/Paris"}, ...},
  "domains": {"example.org": {"USER_GENERAL": {"SOGO_U_LANGUAGE": "French"}}}
}
```

There is no place in SOGo 6 to load this yet (§10.1, point 2).

## 10. Flow and logic review — problems found

### 10.1 Backend gaps (block a full migration)

1. **Per-domain settings cannot be initialised from a file.** `init_config.check_basic_config()`
   loads only system and default domain. Per-domain entries need the admin API
   (`create_domain_settings`). Proposal: extend the loader to create each item of
   `domains` when the domain table is empty.
2. **User defaults have nowhere to go.** `ModuleUserProfile` reads
   `domain_settings["USER_DEFAULT"]`, but `check_data_for_sogo_schemas` keeps only the
   subparents of `get_all_domain_schemas()`, so `USER_DEFAULT` is dropped on every
   write (API and init). The column `domain_user_defaults` exists in the domain table
   but nothing uses it, and there is no `SOGO_INIT_USER_SETTINGS_PATH`. A storage
   (default + per domain) and a loader must be decided (§11, Q1).
3. **Targets missing from the SOGo 6 schemas:** `SOGO_D_MAIL_REFRESH_INTERVAL_ALLOWED`
   (exists in `UserModuleSettingsObj` but not in the schema, so it is dropped on write),
   `SOGO_U_DISPLAY_REMOTE_INLINE`, `SOGO_U_DRAFT_AUTOSAVE` (the domain has
   `SOGO_D_MAIL_DRAFT_AUTOSAVE`, in seconds, where SOGo 5 used minutes).
4. **`UserSourceSettings.PWD_ALGO` is missing a comma** after `'sha.hex'`: Python joins
   `'sha.hex' 'sha256'` into `'sha.hexsha256'`, so both `sha.hex` and `sha256` are
   rejected. `sym-aes-128-cbc` is commented out but still used in `dependencies`.
5. `US_LDAP_PORT` defaults to `390` (389 is the LDAP standard). The script always writes
   the port, but the default looks like a dev value.
6. `US_LDAP_CA_PATH` validation checks that the file exists on the machine that
   validates; a migrated path from the SOGo 5 host would fail. The script never writes it.

Noticed in passing, not migration-related: `UserSourceSettings.normalize_path` uses
`US_LDAP_CA_CERT_FILE` (field is `US_LDAP_CA_PATH`); `user_settings_dict` maps
`USER_CONTACT_GENERAL` to `UserContactCategorySettings`.

### 10.2 `paramsEquivalence.py` fixes needed

- **Targets that do not exist** (typos or renamed): `SOGO_D_DAV_START_TIME` →
  `SOGO_D_CALDAV_START_TIME`; `SOGO_D_MAIL_ALLOW_PURGE` → `SOGO_D_MAIL_PURGE_ALLOW`;
  `SOGO_U_ALLOW_MAIL_FOLDER_SUBSCRIBE` → `SOGO_U_ALLOW_MAILFOLDER_SUBSCRIBE`;
  `US_US_LDAP_PWD_POLICY` → `US_LDAP_PWD_POLICY`; `US_LDAP_BIND_PWD` → `US_LDAP_BIND_DN_PWD`;
  `US_PWD_ALGO_SIM_KEY` → `US_SIM_KEY_TYPE` + `US_SIM_KEY_VALUE`;
  `SQL_USER_URL` → split into `US_DB_*`; `SQL_PREPEND_PWD_SCHEME` → `US_DB_PREPEND_PWD_SCHEME`;
  `SQL_USER_FILTER` → `US_FILTER`; `SQL_DOMAIN_FIELD` → no target;
  `SOGO_D_USERSOURCE` → `USER_SOURCE` (handled by §6.5).
- **Source keys that never match:** `"IMAPHostFieldName "`, `"IMAPLoginFieldName "`,
  `"SieveHostFieldName "` have a trailing space; `LoginFieldName` is read as
  `LoginFieldNames` by SOGo 5.
- **Rules that are now mappable:** `SOGoMailUseSignatureOn*` → `SOGO_U_USE_SIGNATURE`;
  `SOGoMailReceiptAllow` → `SOGO_U_MAIL_ALLOW_RECEIPT`; `SOGoForwardConstraints*` (§6.4);
  `port` / `encryption` of LDAP sources (needed: the sample config uses `port = 389`).
- `SOGoCalendarCategoriesColors` is a dictionary name → color in SOGo 5, not an array.
- `SOGoEnablePublicAccess` must write CardDAV too.
- Dictionary placement does not match scope (for example `SOGoMailAuxiliaryUserAccountsEnabled`
  and `SOGoSieveFilters` are in `users_default_526` but target `SOGO_D_*`). Harmless once
  routing uses the target key (§6.1), but worth cleaning.
- **SOGo 5 keys missing from the table** (documented): `mailJunkIcon`,
  `NGImap4ConnectionTimeout`, `NGSmtpConnectionTimeout`, `OCSAclURL`, `OCSAdminURL`,
  `OCSCacheFolderURL`, `OCSEMailAlarmsFolderURL`, `OCSFolderInfoURL`, `OCSSessionsFolderURL`,
  `OCSStoreURL`, `SOGoProfileURL`, `SOGoContentSecurityPolicy`, `SOGoEASDebugEnabled`,
  `SOGoEASDisableUI`, `SOGoEASSearchInBody`, `SOGoInternalSyncInterval`,
  `SOGoMailAuxiliaryUserAccountsReadOnly`, `SOGoMaximumFailedPasswordRecoveryCount`,
  `SOGoMaximumFailedTotpCount`, `SOGoMaximumPictureSize`, `SOGoMaximumPingInterval`,
  `SOGoMaximumSyncInterval`, `SOGoMaximumSyncResponseSize`, `SOGoMaximumSyncWindowSize`,
  `SOGoPasswordRecoveryBaseURLs`. Undocumented but read by the code: `SOGoLoginTypeByDomain`,
  `WOSendMail` (present), `SOGoOpenIdHttpVersion`, `SOGoOpenIdSendDomainInfo`,
  `NGImap4ConnectionStringSeparator`, `SOGoGlobalAddressBookFirstEntries`, `SOGoURLCreateAccount`.
  The full list is built by grepping `SOGoDefaults.plist`, the `*Defaults.m` getters and the
  `objectForKey:` calls of `LDAPSource.m` / `SQLSource.m`, and kept as a test fixture
  (`sogo5_known_keys.txt`) so UNKNOWN can tell `sogo5-known` from `not-sogo5`.

### 10.3 Logic points settled by this spec

- Resolve, then transform, then diff (§5.3): avoids wrong results for multi-key rules
  overridden in a domain.
- Shallow override in SOGo 5 versus deep merge patch in SOGo 6: harmless for scalars
  and lists; for dict values the diff is computed on the transformed SOGo 6 values,
  so the result is right. `USER_SOURCE` union matches SOGo 5 runtime behaviour.
- S keys inside a domain are ignored, as SOGo 5 does (§5.6).
- Domain ids that are not mail domains (§5.4).
- `SOGoLoginTypeByDomain` precedence over `SOGoAuthenticationType` (§5.1).
- Domain-level keys that become per-source keys (§6.5).
- System keys that become user defaults (`SOGoDisableOrganizerEventCheck`) go into the
  default user settings, not into a domain.

## 11. Open questions

1. **User defaults storage (blocker):** column `domain_user_defaults` of the domain table
   plus a new key in the settings table for the default, or a `USER_DEFAULT` schema
   inside domain settings? And which loader (`SOGO_INIT_USER_SETTINGS_PATH`)?
2. **Per-domain init:** extend `check_basic_config()` with the `domains` list (§9.1), or
   ship a separate `import` command that calls the admin API?
3. **Defaults mode:** is `--defaults sogo5` the right default? It keeps behaviour, but
   carries old choices (sharing enabled, vacation disabled, ...) into SOGo 6.
4. **Date/time formats:** which token set does the frontend use (date-fns, dayjs, Intl)?
   Needed for the strftime conversion.
5. **Jitsi URL:** how should `SOGO_D_JITSI_BASE_URL` combine base URL and room prefix
   (`https://meet.example.com/prefix`?), or should SOGo 6 get a separate prefix key?
6. **`SOGoSieveFilters`:** generate a sieve script for `SOGO_D_SIEVE_FIRST_FILTER` in a
   later version, or leave it MANUAL?
7. **Delivery:** single file `sogo5_config_migrate.py` next to `paramsEquivalence.py`, or a
   small package? (Proposal: one script + `paramsEquivalence.py` + `sogo6_schema.json`,
   copyable to the SOGo 5 host as three files.)

## 12. Tests

Run with `pytest` in the backend test suite (the script itself stays stdlib).

- Parser: every syntax element of §4, comments, typed values, duplicate keys, errors with
  line/column; a fixture copied from the SOGo 5 example config.
- Coercion: `boolValue` cases (`YES`, `yes`, `Y`, `true`, `1`, `0`, `NO`, `""`).
- Each rule of §6.4 and §6.5: input → output.
- Multi-domain: top-level only; domains only; domain overriding one of two group inputs
  (Jitsi); S key inside a domain; duplicate source id; non-FQDN domain id with and
  without `--domain-map`; `SOGoLoginTypeByDomain` with `login_default`.
- Defaults policy: both modes on the §7 table.
- Report: each category appears; secrets never appear in the report.
- Snapshot drift test (§6.1).
- End to end: the generated JSON passes `check_data_for_sogo_schemas` (default domain and
  default + each diff merged), and `process.conf` loads with `ProcessSetting`.

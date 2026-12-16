"""
Ces tests utilisent un fake ClientSQL pour tester la logique métier du module.
"""

from unittest import mock
import pytest

from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.utils.exceptions import BugException, RequestException, AggravatedException
from app.config.db import tables as tbl
from app.utils import errors as err
from app.utils.db.Table import Table, Column


class FakeClientSQL:
    """Fake ClientSQL for testing ModuleUserProfile."""

    def __init__(self):
        # Default results
        self.select_result = []
        self.insert_result = 1
        self.update_result = 1
        self.delete_result = 1

        # Track method calls
        self.connect_called = False
        self.select_calls = []
        self.insert_calls = []
        self.update_calls = []
        self.delete_calls = []

        # Connection state
        self.connected = False

    def connect(self):
        """Simulate database connection."""
        self.connected = True
        self.connect_called = True

    def select_from_table(self, table, columns, condition=None):
        """Simulate SELECT query."""
        self.select_calls.append({
            'table': table,
            'columns': columns,
            'condition': condition
        })
        return self.select_result

    def insert_in_table(self, table_name, column_tuple, values_tuple):
        """Simulate INSERT query."""
        self.insert_calls.append({
            'table': table_name,
            'columns': column_tuple,
            'values': values_tuple
        })
        if isinstance(self.insert_result, Exception):
            raise self.insert_result
        return self.insert_result

    def update_in_table(self, table_name, column_tuple, values_list, condition):
        """Simulate UPDATE query."""
        self.update_calls.append({
            'table': table_name,
            'columns': column_tuple,
            'values': values_list,
            'condition': condition
        })
        if isinstance(self.update_result, Exception):
            raise self.update_result
        return self.update_result

    def delete_from_table(self, table_name, condition):
        """Simulate DELETE query."""
        self.delete_calls.append({
            'table': table_name,
            'condition': condition
        })
        return self.delete_result


class FakeProcessSettings:
    """Fake ProcessSetting for testing."""

    def __init__(self):
        self.SOGO_P_DB_TYPE = "SQL"
        self.SOGO_AES_ENC_KEY = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="  # 32 bytes, base64

    def get_db_settings(self):
        """Return fake database settings."""
        return {
            'host': 'localhost',
            'port': 3306,
            'user': 'test',
            'password': 'test',
            'database': 'test_db'
        }


class FakeUser:
    """Fake User for testing."""

    def __init__(self, uid='testuser', mail='testuser@example.com', cn='Test User'):
        self.uid = uid
        self.mail = mail
        self.cn = cn


def patch_import_manager(monkeypatch, fake_client):
    """Patch get_sogo6_database to return fake client."""
    monkeypatch.setattr(
        "app.module.user.ModuleUserProfile.get_sogo6_database",
        lambda process_settings: fake_client
    )


def get_default_domain_settings():
    """Return default domain settings for testing."""
    return {
        "USER_MODULE_SETTINGS": {
            "SOGO_D_IDENTITIES_ENABLED": True,
            "SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED": True,
            "SOGO_D_IDENTITIES_CUSTOM_NAME_ENABLED": True,
            "SOGO_D_IDENTITIES_CUSTOM_REPLY_TO_ENABLED": True,
            "SOGO_D_ALLOW_EXT_MAIL_ACCOUNT": True,
            "SOGO_D_SIGNATURE_SIZE_LIMIT": 100
        }
    }


# ========== Tests for initialization ==========

def test_module_init_success(monkeypatch):
    """Test ModuleUserProfile initialization."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()

    module = ModuleUserProfile(process_settings, domain_settings)

    assert module.sogo_db_manager == fake_client
    assert module.process_settings == process_settings
    assert module.user_domain == domain_settings


# ========== Tests for is_user_profile_present ==========

def test_is_user_profile_present_found(monkeypatch):
    """Test checking if user profile exists - found."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [('testuser',)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    result = module.is_user_profile_present('testuser')

    assert result is True
    assert fake_client.connect_called is True
    assert len(fake_client.select_calls) == 1


def test_is_user_profile_present_not_found(monkeypatch):
    """Test checking if user profile exists - not found."""
    fake_client = FakeClientSQL()
    fake_client.select_result = []
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    result = module.is_user_profile_present('testuser')

    assert result is False


def test_is_user_profile_present_duplicate(monkeypatch):
    """Test checking if user profile exists - duplicate found."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [('testuser',), ('testuser',)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    with pytest.raises(AggravatedException):
        module.is_user_profile_present('testuser')


# ========== Tests for create_user_profile ==========

def test_create_user_profile_success(monkeypatch):
    """Test creating a user profile."""
    fake_client = FakeClientSQL()
    fake_client.insert_result = 1
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    module.create_user_profile(user)

    assert len(fake_client.insert_calls) == 1
    assert fake_client.insert_calls[0]['table'] == tbl.TABLE_USER.name


def _inserted_preferences(fake_client) -> dict:
    """Return the preferences column of the inserted user profile."""
    insert = fake_client.insert_calls[0]
    return dict(zip(insert['columns'], insert['values'][0]))[tbl.COL_USER_DEFAULTS.name]


def test_create_user_profile_without_admin_defaults(monkeypatch):
    """Without admin default preferences, the marshmallow defaults are used."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)
    module = ModuleUserProfile(FakeProcessSettings(), get_default_domain_settings())

    module.create_user_profile(FakeUser())

    preferences = _inserted_preferences(fake_client)
    assert preferences["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "English"
    assert preferences["USER_GENERAL"]["SOGO_U_TIMEZONE"] == "UTC"


def test_create_user_profile_with_admin_defaults(monkeypatch):
    """The admin default preferences are used, missing values fall back on the marshmallow defaults."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)
    module = ModuleUserProfile(FakeProcessSettings(), get_default_domain_settings())

    module.create_user_profile(FakeUser(), {"USER_GENERAL": {"SOGO_U_LANGUAGE": "French", "SOGO_U_TIMEZONE": "Europe/Paris"}})

    preferences = _inserted_preferences(fake_client)
    assert preferences["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "French"
    assert preferences["USER_GENERAL"]["SOGO_U_TIMEZONE"] == "Europe/Paris"
    assert preferences["USER_GENERAL"]["SOGO_U_TIME_FORMAT"] == "HH:mm"
    #MFA is not a preference anymore (column mfa_method of the user profile)
    assert "SOGO_U_MFA_ENABLE" not in preferences["USER_SECURITY"]


def test_create_user_profile_with_invalid_admin_defaults(monkeypatch):
    """An invalid part of the admin defaults falls back on the marshmallow defaults, the other parts are kept."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)
    module = ModuleUserProfile(FakeProcessSettings(), get_default_domain_settings())

    module.create_user_profile(FakeUser(), {"USER_GENERAL": {"SOGO_U_TIMEZONE": "Not/A_Timezone"},
                                            "USER_SECURITY": {"SOGO_U_PWD_SECOND_MAIL": "backup@example.com"}})

    preferences = _inserted_preferences(fake_client)
    assert preferences["USER_GENERAL"]["SOGO_U_TIMEZONE"] == "UTC"
    assert preferences["USER_SECURITY"]["SOGO_U_PWD_SECOND_MAIL"] == "backup@example.com"


def test_create_user_profile_insert_failed(monkeypatch):
    """Test creating user profile with insert failure."""
    fake_client = FakeClientSQL()
    fake_client.insert_result = BugException("Insert failed", err.ERROR_USER_PROFILE_CREATION_FAILED)
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()

    with pytest.raises(BugException):
        module.create_user_profile(user)


def test_create_user_profile_wrong_row_count(monkeypatch):
    """Test creating user profile with wrong row count."""
    fake_client = FakeClientSQL()
    fake_client.insert_result = 0
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()

    with pytest.raises(BugException):
        module.create_user_profile(user)


# ========== Tests for _get_user_column ==========


def test_get_user_column_success(monkeypatch):
    """Test getting a user column."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({'key': 'value'},)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)


    result = module._get_user_column('testuser', tbl.COL_USER_DEFAULTS)

    assert result == {'key': 'value'}
    assert len(fake_client.select_calls) == 1


def test_get_user_column_not_found(monkeypatch):
    """Test getting a user column - user not found."""
    fake_client = FakeClientSQL()
    fake_client.select_result = []
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    with pytest.raises(RequestException):
        module._get_user_column('testuser', tbl.COL_USER_DEFAULTS)


def test_get_user_column_duplicate(monkeypatch):
    """Test getting a user column - duplicate users."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({'key': 'value'},), ({'key': 'value2'},)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    with pytest.raises(AggravatedException):
        module._get_user_column('testuser', tbl.COL_USER_DEFAULTS)


def test_get_user_column_none_value(monkeypatch):
    """Test getting a user column with None value."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [(None,)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    result = module._get_user_column('testuser', tbl.COL_USER_DEFAULTS)

    assert result == {}


# ========== Tests for _update_user_column ==========

def test_update_user_column_success(monkeypatch):
    """Test updating a user column."""
    fake_client = FakeClientSQL()
    fake_client.update_result = 1
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    module._update_user_column('testuser', tbl.COL_USER_DEFAULTS.name, {'key': 'value'})

    assert len(fake_client.update_calls) == 1
    assert fake_client.update_calls[0]['table'] == tbl.TABLE_USER.name


def test_update_user_column_not_found(monkeypatch):
    """Test updating a user column - user not found."""
    fake_client = FakeClientSQL()
    fake_client.update_result = 0
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    with pytest.raises(RequestException):
        module._update_user_column('testuser', tbl.COL_USER_DEFAULTS.name, {'key': 'value'})


def test_update_user_column_duplicate(monkeypatch):
    """Test updating a user column - duplicate users."""
    fake_client = FakeClientSQL()
    fake_client.update_result = 2
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    with pytest.raises(AggravatedException):
        module._update_user_column('testuser', tbl.COL_USER_DEFAULTS.name, {'key': 'value'})


# ========== Tests for list_accounts ==========

def test_list_accounts_main_only(monkeypatch):
    """Test listing accounts with only main account."""
    fake_client = FakeClientSQL()
    main_account = {
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'}],
        'receipts': {},
        'certificates': {}
    }

    def select_side_effect(*args, **kwargs):
        # First call returns main_account, second call returns empty external_accounts
        if not hasattr(select_side_effect, 'call_count'):
            select_side_effect.call_count = 0
        select_side_effect.call_count += 1

        if select_side_effect.call_count == 1:
            return [(main_account,)]
        return [({},)]

    fake_client.select_from_table = select_side_effect
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    result = module.list_accounts(user)

    assert len(result) == 1
    assert result[0]['id'] == '0'
    assert 'identities' in result[0]


def test_list_accounts_with_external(monkeypatch):
    """Test listing accounts with external accounts."""
    fake_client = FakeClientSQL()
    main_account = {
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'}],
        'receipts': {},
        'certificates': {}
    }
    external_accounts = {
        'hash123': {
            'name': 'External Account',
            'mail_server': {},
            'mail_outgoing': {},
            'identities': [],
            'receipts': {},
            'certificates': {}
        }
    }

    def select_side_effect(*args, **kwargs):
        # First call returns main_account, second call returns external_accounts
        if not hasattr(select_side_effect, 'call_count'):
            select_side_effect.call_count = 0
        select_side_effect.call_count += 1

        if select_side_effect.call_count == 1:
            return [(main_account,)]
        return [(external_accounts,)]

    fake_client.select_from_table = select_side_effect
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    result = module.list_accounts(user)

    assert len(result) == 2
    assert result[0]['id'] == '0'
    assert result[1]['id'] == 'hash123'


def test_list_accounts_identities_disabled(monkeypatch):
    """Test listing accounts when identities are disabled."""
    fake_client = FakeClientSQL()
    main_account = {
        'identities': [
            {'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'},
            {'mail': 'alias@example.com', 'name': 'Alias', 'replyTo': 'alias@example.com'}
        ],
        'receipts': {},
        'certificates': {}
    }

    def select_side_effect(*args, **kwargs):
        # First call returns main_account, second call returns empty external_accounts
        if not hasattr(select_side_effect, 'call_count'):
            select_side_effect.call_count = 0
        select_side_effect.call_count += 1

        if select_side_effect.call_count == 1:
            return [(main_account,)]
        return [({},)]

    fake_client.select_from_table = select_side_effect
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_IDENTITIES_ENABLED"] = False
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    result = module.list_accounts(user)

    # Should only keep first identity when identities disabled
    assert len(result[0]['identities']) == 1


# ========== Tests for get_account_detail ==========

def test_get_account_detail_main_account(monkeypatch):
    """Test getting main account detail."""
    fake_client = FakeClientSQL()
    main_account = {
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'}],
        'receipts': {},
        'certificates': {}
    }
    fake_client.select_result = [(main_account,)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    result = module.get_account_detail(user, '0')

    assert 'identities' in result
    assert len(result['identities']) == 1


def test_get_account_detail_external_account(monkeypatch):
    """Test getting external account detail."""
    fake_client = FakeClientSQL()
    external_accounts = {
        'hash123': {
            'name': 'External Account',
            'mail_server': {},
            'mail_outgoing': {},
            'identities': [],
            'receipts': {},
            'certificates': {}
        }
    }
    fake_client.select_result = [(external_accounts,)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    result = module.get_account_detail(user, 'hash123')

    assert result['name'] == 'External Account'


def test_get_account_detail_not_found(monkeypatch):
    """Test getting external account detail - not found."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({},)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()

    with pytest.raises(RequestException):
        module.get_account_detail(user, 'nonexistent')


# ========== Tests for create_external_account ==========

def test_create_external_account_success(monkeypatch):
    """Test creating an external account."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({},)]
    fake_client.update_result = 1
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    account_data = {
        'name': 'New External Account',
        'mail_server': {'host': 'imap.example.com', 'password': 'secret'},
        'mail_outgoing': {'host': 'smtp.example.com', 'password': 'secret'},
        'identities': [{'mail': 'external@example.com', 'name': 'External'}],
        'receipts': {},
        'certificates': {}
    }

    result = module.create_external_account('testuser', account_data)

    assert 'id' in result
    assert result['name'] == 'New External Account'
    assert len(fake_client.update_calls) == 1


def test_create_external_account_signature_too_large(monkeypatch):
    """Test creating external account with signature exceeding size limit."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({},)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_SIGNATURE_SIZE_LIMIT"] = 1  # 1 KB limit
    module = ModuleUserProfile(process_settings, domain_settings)

    large_signature = 'x' * 2000  # 2 KB signature
    account_data = {
        'name': 'New External Account',
        'mail_server': {},
        'mail_outgoing': {},
        'identities': [{'mail': 'external@example.com', 'name': 'External', 'signatures': [{'name': 'sig1', 'content': large_signature, 'isDefault': False}]}],
        'receipts': {},
        'certificates': {}
    }

    with pytest.raises(RequestException):
        module.create_external_account('testuser', account_data)


def test_update_external_account_signature_too_large(monkeypatch):
    """Updating an external account checks the signature size like the creation does."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({
        'hash123': {'name': 'Ext', 'mail_server': {}, 'mail_outgoing': {}, 'identities': []}
    },)]
    patch_import_manager(monkeypatch, fake_client)
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_SIGNATURE_SIZE_LIMIT"] = 1  # 1 KB limit
    module = ModuleUserProfile(FakeProcessSettings(), domain_settings)

    update_data = {
        'identities': [{
            'mail': 'external@example.com',
            'name': 'External',
            'signatures': [{'name': 'sig1', 'content': 'x' * 2000, 'isDefault': False}]
        }]
    }

    with pytest.raises(RequestException) as e:
        module.update_external_account(FakeUser(), 'hash123', update_data)

    assert e.value.error == err.ERROR_SIGNATURE_SIZE_EXCEEDED
    assert not fake_client.update_calls


# ========== Tests for update_external_account ==========

def test_update_external_account_success(monkeypatch):
    """Test updating an external account."""
    fake_client = FakeClientSQL()
    existing_account = {
        'hash123': {
            'name': 'Old Name',
            'mail_server': {},
            'mail_outgoing': {},
            'identities': [],
            'receipts': {},
            'certificates': {}
        }
    }
    fake_client.select_result = [(existing_account,)]
    fake_client.update_result = 1
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    update_data = {'name': 'New Name'}

    result = module.update_external_account(user, 'hash123', update_data)

    assert result['id'] == 'hash123'
    assert result['name'] == 'New Name'
    assert len(fake_client.update_calls) == 1


def test_update_external_account_not_found(monkeypatch):
    """Test updating external account - not found."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({},)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()

    with pytest.raises(RequestException):
        module.update_external_account(user, 'nonexistent', {'name': 'New Name'})


# ========== Tests for delete_external_account ==========

def test_delete_external_account_success(monkeypatch):
    """Test deleting an external account."""
    fake_client = FakeClientSQL()
    existing_accounts = {
        'hash123': {
            'name': 'Account to Delete',
            'mail_server': {},
            'mail_outgoing': {},
            'identities': [],
            'receipts': {},
            'certificates': {}
        }
    }
    fake_client.select_result = [(existing_accounts,)]
    fake_client.update_result = 1
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    module.delete_external_account(user, 'hash123')

    assert len(fake_client.update_calls) == 1


def test_delete_external_account_not_found(monkeypatch):
    """Test deleting external account - not found."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({},)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()

    with pytest.raises(RequestException):
        module.delete_external_account(user, 'nonexistent')


# ========== Tests for update_main_account ==========

def test_update_main_account_success(monkeypatch):
    """Test updating main account."""
    fake_client = FakeClientSQL()
    main_account = {
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'}],
        'receipts': {},
        'certificates': {}
    }
    fake_client.select_result = [(main_account,)]
    fake_client.update_result = 1
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    update_data = {
        'identities': [{'mail': 'test@example.com', 'name': 'New Name', 'replyTo': 'test@example.com'}]
    }

    result = module.update_main_account(user, update_data)

    assert result['id'] == '0'
    assert len(fake_client.update_calls) == 1


def test_update_main_account_no_identities(monkeypatch):
    """Test updating main account with no identities."""
    fake_client = FakeClientSQL()
    main_account = {
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'}],
        'receipts': {},
        'certificates': {}
    }
    fake_client.select_result = [(main_account,)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    update_data = {'identities': None}

    with pytest.raises(RequestException):
        module.update_main_account(user, update_data)


def test_update_main_account_identities_forbidden(monkeypatch):
    """Test updating main account when multiple identities are forbidden."""
    fake_client = FakeClientSQL()
    main_account = {
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'}],
        'receipts': {},
        'certificates': {}
    }
    fake_client.select_result = [(main_account,)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_IDENTITIES_ENABLED"] = False
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    update_data = {
        'identities': [
            {'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'},
            {'mail': 'alias@example.com', 'name': 'Alias', 'replyTo': 'alias@example.com'}
        ]
    }

    with pytest.raises(RequestException):
        module.update_main_account(user, update_data)


def test_update_main_account_custom_from_forbidden(monkeypatch):
    """Test updating main account when custom from is forbidden."""
    fake_client = FakeClientSQL()
    main_account = {
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'}],
        'receipts': {},
        'certificates': {}
    }
    fake_client.select_result = [(main_account,)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED"] = False
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser(mail='test@example.com')
    update_data = {
        'identities': [{'mail': 'different@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'}]
    }

    with pytest.raises(RequestException):
        module.update_main_account(user, update_data)


def _main_account_module_without_custom_reply_to(monkeypatch) -> tuple[ModuleUserProfile, FakeClientSQL]:
    """Module whose domain forbids a custom reply-to, with one identity in the main account."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'}],
        'receipts': {},
        'certificates': {}
    },)]
    patch_import_manager(monkeypatch, fake_client)
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_IDENTITIES_CUSTOM_REPLY_TO_ENABLED"] = False
    return ModuleUserProfile(FakeProcessSettings(), domain_settings), fake_client


@pytest.mark.parametrize("reply_to", ["test@example.com", "", None])
def test_update_main_account_accepts_no_custom_reply_to(monkeypatch, reply_to):
    """Without custom reply-to, the user's own address, an empty one or none is accepted (replyTo key of the API)."""
    module, fake_client = _main_account_module_without_custom_reply_to(monkeypatch)
    identity = {'mail': 'test@example.com', 'name': 'Test User', 'signatures': []}
    if reply_to is not None:
        identity['replyTo'] = reply_to

    module.update_main_account(FakeUser(mail='test@example.com'), {'identities': [identity]})

    assert len(fake_client.update_calls) == 1


def test_update_main_account_custom_reply_to_forbidden(monkeypatch):
    """Without custom reply-to, another address in replyTo is refused."""
    module, fake_client = _main_account_module_without_custom_reply_to(monkeypatch)
    update_data = {
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'other@example.com'}]
    }

    with pytest.raises(RequestException) as e:
        module.update_main_account(FakeUser(mail='test@example.com'), update_data)

    assert e.value.error == err.ERROR_IDENTITIES_CUSTOM_REPLY_TO_FORBIDDEN
    assert not fake_client.update_calls


# ========== Tests for get_user_preferences ==========

def test_get_user_preferences_success(monkeypatch):
    """Test getting user preferences."""
    fake_client = FakeClientSQL()
    preferences = {'MAIL': {'theme': 'dark'}, 'CALENDAR': {'defaultView': 'week'}}
    fake_client.select_result = [(preferences,)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    result = module.get_user_preferences('testuser')

    assert result == preferences


# ========== Tests for get_partial_user_preferences ==========

def test_get_partial_user_preferences_success(monkeypatch):
    """Test getting partial user preferences."""
    fake_client = FakeClientSQL()
    preferences = {'MAIL': {'theme': 'dark'}, 'CALENDAR': {'defaultView': 'week'}}
    fake_client.select_result = [(preferences,)]
    patch_import_manager(monkeypatch, fake_client)

    # Mock user_settings_dict
    mock_schema = mock.Mock()
    mock_schema.subparent = 'MAIL'

    with mock.patch('app.module.user.ModuleUserProfile.user_settings_dict', {'mail': mock_schema}):
        process_settings = FakeProcessSettings()
        domain_settings = get_default_domain_settings()
        module = ModuleUserProfile(process_settings, domain_settings)

        result = module.get_partial_user_preferences('testuser', 'mail')

        assert 'MAIL' in result


def test_get_partial_user_preferences_unknown_subparent(monkeypatch):
    """Test getting partial user preferences with unknown subparent."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)

    with mock.patch('app.module.user.ModuleUserProfile.user_settings_dict', {}):
        process_settings = FakeProcessSettings()
        domain_settings = get_default_domain_settings()
        module = ModuleUserProfile(process_settings, domain_settings)

        with pytest.raises(RequestException):
            module.get_partial_user_preferences('testuser', 'unknown')


# ========== Tests for update_user_preferences ==========

def test_update_user_preferences_full_success(monkeypatch):
    """Test updating full user preferences."""
    fake_client = FakeClientSQL()
    current_prefs = {'MAIL': {'theme': 'light'}}
    fake_client.select_result = [(current_prefs,)]
    fake_client.update_result = 1
    patch_import_manager(monkeypatch, fake_client)

    # Mock the validation function
    with mock.patch('app.module.user.ModuleUserProfile.check_data_for_sogo_schemas', return_value={'MAIL': {'theme': 'dark'}}):
        process_settings = FakeProcessSettings()
        domain_settings = get_default_domain_settings()
        module = ModuleUserProfile(process_settings, domain_settings)

        new_data = {'MAIL': {'theme': 'dark'}}
        result = module.update_user_preferences('testuser', new_data, subparent=None)

        assert result == {'MAIL': {'theme': 'dark'}}


def test_update_user_preferences_partial_success(monkeypatch):
    """Test updating partial user preferences."""
    fake_client = FakeClientSQL()
    current_prefs = {'MAIL': {'theme': 'light'}, 'CALENDAR': {'defaultView': 'week'}}
    fake_client.select_result = [(current_prefs,)]
    fake_client.update_result = 1
    patch_import_manager(monkeypatch, fake_client)

    # Mock user_settings_dict and validation
    mock_schema = mock.Mock()
    mock_schema.subparent = 'MAIL'

    with mock.patch('app.module.user.ModuleUserProfile.user_settings_dict', {'mail': mock_schema}), \
         mock.patch('app.module.user.ModuleUserProfile.check_data_for_sogo_schemas', return_value={'MAIL': {'theme': 'dark'}, 'CALENDAR': {'defaultView': 'week'}}):

        process_settings = FakeProcessSettings()
        domain_settings = get_default_domain_settings()
        module = ModuleUserProfile(process_settings, domain_settings)

        new_data = {'theme': 'dark'}
        result = module.update_user_preferences('testuser', new_data, subparent='mail')

        assert result == {'theme': 'dark'}


# ========== Tests for get_delegations_given ==========

def test_get_delegations_given_success(monkeypatch):
    """Test getting delegations given."""
    fake_client = FakeClientSQL()
    delegations = ['user1@example.com', 'user2@example.com']
    fake_client.select_result = [(delegations,)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    result = module.get_delegations_given(user)

    assert result == delegations


def test_get_delegations_given_empty(monkeypatch):
    """Test getting delegations given - empty."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [(None,)]
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()
    result = module.get_delegations_given(user)

    assert result == []


# ========== Tests for add_delegation_given ==========

def test_add_delegation_given_not_implemented(monkeypatch):
    """Test that add_delegation_given raises NotImplementedError."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser()

    with pytest.raises(NotImplementedError):
        module.add_delegation_given(user, 'delegate@example.com')


# ========== Tests for _validate_signatures_size ==========

def test_validate_signatures_size_no_limit(monkeypatch):
    """Test signature validation with no size limit."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_SIGNATURE_SIZE_LIMIT"] = 0  # No limit
    module = ModuleUserProfile(process_settings, domain_settings)

    identities = [
        {'mail': 'test@example.com', 'signatures': [{'name': 'sig1', 'content': 'x' * 10000, 'isDefault': False}]}
    ]

    # Should not raise exception
    module._validate_signatures_size(identities)


def test_validate_signatures_size_within_limit(monkeypatch):
    """Test signature validation within size limit."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_SIGNATURE_SIZE_LIMIT"] = 10  # 10 KB limit
    module = ModuleUserProfile(process_settings, domain_settings)

    identities = [
        {'mail': 'test@example.com', 'signatures': [{'name': 'sig1', 'content': 'x' * 100, 'isDefault': False}]}
    ]

    # Should not raise exception
    module._validate_signatures_size(identities)


def test_validate_signatures_size_exceeds_limit(monkeypatch):
    """Test signature validation exceeding size limit."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_SIGNATURE_SIZE_LIMIT"] = 1  # 1 KB limit
    module = ModuleUserProfile(process_settings, domain_settings)

    identities = [
        {'mail': 'test@example.com', 'signatures': [{'name': 'sig1', 'content': 'x' * 2000, 'isDefault': False}]}
    ]

    with pytest.raises(RequestException):
        module._validate_signatures_size(identities)


# ========== Tests for signatures list format ==========

LEGACY_SIGNATURES = {'Pro': '<p>Regards</p>', 'Perso': '<p>Bye</p>'}
LIST_SIGNATURES = [
    {'name': 'Pro', 'content': '<p>Regards</p>', 'isDefault': False},
    {'name': 'Perso', 'content': '<p>Bye</p>', 'isDefault': False},
]


def test_normalize_account_signatures_converts_legacy_dict():
    """Signatures stored as {name: content} are returned as a list, none being the default."""
    account = {'identities': [{'mail': 'test@example.com', 'signatures': dict(LEGACY_SIGNATURES)}]}

    ModuleUserProfile._normalize_account_signatures(account)

    assert account['identities'][0]['signatures'] == LIST_SIGNATURES


def test_normalize_account_signatures_keeps_list():
    """Signatures already in the list format are kept as they are."""
    signatures = [{'name': 'Pro', 'content': 'a', 'isDefault': True}]
    account = {'identities': [{'mail': 'test@example.com', 'signatures': signatures}]}

    ModuleUserProfile._normalize_account_signatures(account)

    assert account['identities'][0]['signatures'] == [{'name': 'Pro', 'content': 'a', 'isDefault': True}]


def test_normalize_account_signatures_missing_or_no_identities():
    """An identity without signatures gets an empty list, an account without identities is left as is."""
    account = {'identities': [{'mail': 'test@example.com'}]}
    ModuleUserProfile._normalize_account_signatures(account)
    assert account['identities'][0]['signatures'] == []

    account_without_identities: dict = {'name': 'External'}
    ModuleUserProfile._normalize_account_signatures(account_without_identities)
    assert account_without_identities == {'name': 'External'}


def test_list_accounts_converts_legacy_signatures(monkeypatch):
    """GET /mailboxes and /profile return legacy signatures in the list format, main and external accounts."""
    fake_client = FakeClientSQL()
    main_account = {
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'signatures': dict(LEGACY_SIGNATURES)}],
    }
    external_accounts = {
        'hash123': {
            'name': 'External',
            'mail_server': {},
            'mail_outgoing': {},
            'identities': [{'mail': 'ext@example.com', 'name': 'Ext', 'signatures': dict(LEGACY_SIGNATURES)}],
        }
    }
    results = iter([[(main_account,)], [(external_accounts,)]])
    fake_client.select_from_table = lambda *args, **kwargs: next(results)
    patch_import_manager(monkeypatch, fake_client)

    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_ALLOW_EXT_MAIL_ACCOUNT"] = True
    module = ModuleUserProfile(FakeProcessSettings(), domain_settings)

    result = module.list_accounts(FakeUser())

    assert result[0]['identities'][0]['signatures'] == LIST_SIGNATURES
    assert result[1]['identities'][0]['signatures'] == LIST_SIGNATURES


def test_get_account_detail_converts_legacy_signatures(monkeypatch):
    """GET /mailboxes/<id> returns legacy signatures of an external account in the list format."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({
        'hash123': {
            'name': 'External',
            'identities': [{'mail': 'ext@example.com', 'name': 'Ext', 'signatures': dict(LEGACY_SIGNATURES)}],
        }
    },)]
    patch_import_manager(monkeypatch, fake_client)
    module = ModuleUserProfile(FakeProcessSettings(), get_default_domain_settings())

    result = module.get_account_detail(FakeUser(), 'hash123')

    assert result['identities'][0]['signatures'] == LIST_SIGNATURES


def test_update_main_account_saves_signatures_list(monkeypatch):
    """The identities sent replace the stored ones, the default signature is saved."""
    fake_client = FakeClientSQL()
    fake_client.select_result = [({
        'identities': [{'mail': 'test@example.com', 'name': 'Test User', 'signatures': dict(LEGACY_SIGNATURES)}],
    },)]
    patch_import_manager(monkeypatch, fake_client)
    module = ModuleUserProfile(FakeProcessSettings(), get_default_domain_settings())
    user = FakeUser()
    signatures = [
        {'name': 'Pro', 'content': '<p>Regards</p>', 'isDefault': True},
        {'name': 'Perso', 'content': '<p>Bye</p>', 'isDefault': False},
    ]

    result = module.update_main_account(user, {
        'identities': [{'mail': user.mail, 'name': user.cn, 'replyTo': user.mail, 'signatures': signatures}]
    })

    assert result['identities'][0]['signatures'] == signatures
    saved_main_account = fake_client.update_calls[0]['values'][0]
    assert saved_main_account['identities'][0]['signatures'] == signatures


def test_update_external_account_rewrites_legacy_signatures(monkeypatch):
    """Updating an external account without its identities saves the legacy signatures in the list format."""
    fake_client = FakeClientSQL()
    external_accounts = {
        'hash123': {
            'name': 'Old Name',
            'mail_server': {},
            'mail_outgoing': {},
            'identities': [{'mail': 'ext@example.com', 'name': 'Ext', 'signatures': dict(LEGACY_SIGNATURES)}],
        }
    }
    fake_client.select_result = [(external_accounts,)]
    patch_import_manager(monkeypatch, fake_client)
    module = ModuleUserProfile(FakeProcessSettings(), get_default_domain_settings())

    result = module.update_external_account(FakeUser(), 'hash123', {'name': 'New Name'})

    assert result['identities'][0]['signatures'] == LIST_SIGNATURES
    saved_accounts = fake_client.update_calls[0]['values'][0]
    assert saved_accounts['hash123']['identities'][0]['signatures'] == LIST_SIGNATURES


# ========== Tests for _clean_main_account ==========

def test_clean_main_account_identities_disabled(monkeypatch):
    """Test cleaning main account with identities disabled."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_IDENTITIES_ENABLED"] = False
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser(mail='test@example.com', cn='Test User')
    main_account = {
        'identities': [
            {'mail': 'test@example.com', 'name': 'Test User', 'replyTo': 'test@example.com'},
            {'mail': 'alias@example.com', 'name': 'Alias', 'replyTo': 'alias@example.com'}
        ]
    }

    module._clean_main_account(user, main_account)

    # Should keep only first identity
    assert len(main_account['identities']) == 1


def test_clean_main_account_custom_fields_disabled(monkeypatch):
    """Test cleaning main account with custom fields disabled."""
    fake_client = FakeClientSQL()
    patch_import_manager(monkeypatch, fake_client)

    process_settings = FakeProcessSettings()
    domain_settings = get_default_domain_settings()
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_IDENTITIES_CUSTOM_FROM_ENABLED"] = False
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_IDENTITIES_CUSTOM_NAME_ENABLED"] = False
    domain_settings["USER_MODULE_SETTINGS"]["SOGO_D_IDENTITIES_CUSTOM_REPLY_TO_ENABLED"] = False
    module = ModuleUserProfile(process_settings, domain_settings)

    user = FakeUser(mail='test@example.com', cn='Test User')
    main_account = {
        'identities': [
            {'mail': 'custom@example.com', 'name': 'Custom Name', 'replyTo': 'custom@example.com'}
        ]
    }

    module._clean_main_account(user, main_account)

    # Should override with user's actual values
    assert main_account['identities'][0]['mail'] == 'test@example.com'
    assert main_account['identities'][0]['name'] == 'Test User'
    assert main_account['identities'][0]['replyTo'] == 'test@example.com'


# ========== add_folder_key - keep_existing ==========

def _folder_module(folders):
    """ModuleUserProfile whose folders column reads back ``folders`` and records the written value."""
    module = object.__new__(ModuleUserProfile)
    module._get_user_column = mock.MagicMock(return_value=folders)
    module._update_user_column = mock.MagicMock()
    return module


def test_add_folder_key_overwrites_existing_value_by_default():
    module = _folder_module({"CALENDAR": {"SUBS": {"k": False}}})
    module.add_folder_key("u", "CALENDAR", "k", owner_key="SUBS")
    written = module._update_user_column.call_args.args[2]
    assert written["CALENDAR"]["SUBS"]["k"] == {"display": True}


def test_add_folder_key_defaults_to_displayed_dict_entry():
    module = _folder_module({"CALENDAR": {"OWNER": {}}})
    module.add_folder_key("u", "CALENDAR", "k")
    written = module._update_user_column.call_args.args[2]
    assert written["CALENDAR"]["OWNER"] == {"k": {"display": True}}


def test_add_folder_key_keep_existing_keeps_legacy_display_toggle():
    module = _folder_module({"CALENDAR": {"SUBS": {"k": False}}})
    module.add_folder_key("u", "CALENDAR", "k", owner_key="SUBS", keep_existing=True)
    written = module._update_user_column.call_args.args[2]
    assert written["CALENDAR"]["SUBS"]["k"] == {"display": False}


def test_add_folder_key_keep_existing_adds_missing_key():
    module = _folder_module({"CALENDAR": {"OWNER": {}}})
    module.add_folder_key("u", "CALENDAR", "k", owner_key="SUBS", keep_existing=True)
    written = module._update_user_column.call_args.args[2]
    assert written["CALENDAR"]["SUBS"] == {"k": {"display": True}}


def test_add_folder_key_stores_given_value():
    module = _folder_module({"CALENDAR": {"OWNER": {}}})
    module.add_folder_key("u", "CALENDAR", "k", owner_key="SUBS", value={"display": True, "name": "Cal"})
    written = module._update_user_column.call_args.args[2]
    assert written["CALENDAR"]["SUBS"] == {"k": {"display": True, "name": "Cal"}}


# ========== update_user_folders ==========

def test_update_user_folders_stores_displayed_dict_entries():
    module = _folder_module({})
    module.update_user_folders("u", "cal", "book")
    written = module._update_user_column.call_args.args[2]
    assert written == {"CALENDAR": {"OWNER": {"cal": {"display": True}}},
                       "ADDRESSBOOKS": {"OWNER": {"book": {"display": True}}}}


# ========== update_folder_display / update_folder_name ==========

def test_update_folders_display_dict_entry_only_changes_display():
    module = _folder_module({"CALENDAR": {"SUBS": {"k": {"display": True, "name": "Mine"}}}})
    folders = module.update_folders_display("u", {"CALENDAR": {"SUBS": {"k": {"display": False}}}})
    assert folders["CALENDAR"]["SUBS"]["k"] == {"display": False, "name": "Mine"}


def test_update_folders_display_owned_entry():
    module = _folder_module({"CALENDAR": {"OWNER": {"k": {"display": True}}}})
    folders = module.update_folders_display("u", {"CALENDAR": {"OWNER": {"k": {"display": False}}}})
    assert folders["CALENDAR"]["OWNER"]["k"] == {"display": False}


def test_update_folders_display_upgrades_legacy_bool_entry():
    module = _folder_module({"CALENDAR": {"OWNER": {"k": True}}})
    folders = module.update_folders_display("u", {"CALENDAR": {"OWNER": {"k": {"display": False}}}})
    assert folders["CALENDAR"]["OWNER"]["k"] == {"display": False}


def test_update_folders_display_several_entries_leaves_others_untouched():
    module = _folder_module({"CALENDAR": {"OWNER": {"c1": {"display": True}, "c2": {"display": True}},
                                          "SUBS": {"c3": {"display": True, "name": "Shared"}}},
                             "ADDRESSBOOKS": {"OWNER": {"b1": {"display": False}}}})
    folders = module.update_folders_display("u", {"CALENDAR": {"OWNER": {"c1": {"display": False}},
                                                               "SUBS": {"c3": {"display": False}}},
                                                  "ADDRESSBOOKS": {"OWNER": {"b1": {"display": True}}}})
    assert folders == {"CALENDAR": {"OWNER": {"c1": {"display": False}, "c2": {"display": True}},
                                    "SUBS": {"c3": {"display": False, "name": "Shared"}}},
                       "ADDRESSBOOKS": {"OWNER": {"b1": {"display": True}}}}
    module._update_user_column.assert_called_once()


@pytest.mark.parametrize("patch", [
    {"CALENDAR": {"OWNER": {"unknown": {"display": False}}}},
    {"CALENDAR": {"SUBS": {"k": {"display": False}}}},
    {"ADDRESSBOOKS": {"OWNER": {"k": {"display": False}}}},
])
def test_update_folders_display_unknown_entry_raises_and_writes_nothing(patch):
    folders = {"CALENDAR": {"OWNER": {"k": {"display": True}, "k2": {"display": True}}}}
    module = _folder_module(folders)
    patch = {"CALENDAR": {"OWNER": {"k2": {"display": False}}}, **patch} if "ADDRESSBOOKS" in patch else patch
    with pytest.raises(RequestException) as exc:
        module.update_folders_display("u", patch)
    assert exc.value.error == err.ERROR_FOLDER_KEY_NOT_FOUND
    assert folders["CALENDAR"]["OWNER"]["k2"] == {"display": True}
    module._update_user_column.assert_not_called()


def test_strip_folders_personal_settings_removes_only_name_and_color():
    folders = {"CALENDAR": {"SUBS": {"k": {"display": False, "name": "Shared", "color": "#FF0000"}},
                            "OWNER": {"o": {"display": True}}},
               "ADDRESSBOOKS": {"OWNER": {"b": True}}}
    assert ModuleUserProfile.strip_folders_personal_settings(folders) == {
        "CALENDAR": {"SUBS": {"k": {"display": False}}, "OWNER": {"o": {"display": True}}},
        "ADDRESSBOOKS": {"OWNER": {"b": True}}}
    # The source is left untouched
    assert folders["CALENDAR"]["SUBS"]["k"]["name"] == "Shared"


def test_update_folder_personal_settings_dict_entry_keeps_display():
    module = _folder_module({"CALENDAR": {"SUBS": {"k": {"display": False, "name": "Old"}}}})
    folders = module.update_folder_personal_settings("u", "CALENDAR", "k", {"name": "New"})
    assert folders["CALENDAR"]["SUBS"]["k"] == {"display": False, "name": "New"}
    module._update_user_column.assert_called_once()


def test_update_folder_personal_settings_merges_color_keeping_name():
    module = _folder_module({"CALENDAR": {"SUBS": {"k": {"display": True, "name": "Mine"}}}})
    folders = module.update_folder_personal_settings("u", "CALENDAR", "k", {"color": "#FF0000"})
    assert folders["CALENDAR"]["SUBS"]["k"] == {"display": True, "name": "Mine", "color": "#FF0000"}


def test_update_folder_personal_settings_converts_legacy_bool_entry():
    module = _folder_module({"CALENDAR": {"SUBS": {"k": False}}})
    folders = module.update_folder_personal_settings("u", "CALENDAR", "k", {"name": "New"})
    assert folders["CALENDAR"]["SUBS"]["k"] == {"display": False, "name": "New"}


def test_update_folder_personal_settings_not_subscribed_raises():
    module = _folder_module({"CALENDAR": {"OWNER": {"k": True}}})
    with pytest.raises(RequestException) as exc:
        module.update_folder_personal_settings("u", "CALENDAR", "k", {"name": "New"})
    assert exc.value.error == err.ERROR_FOLDER_KEY_NOT_FOUND
    module._update_user_column.assert_not_called()


def test_add_folder_key_keep_existing_upgrades_legacy_bool_entry():
    module = _folder_module({"CALENDAR": {"SUBS": {"k": False}}})
    module.add_folder_key("u", "CALENDAR", "k", owner_key="SUBS", keep_existing=True,
                          value={"display": True, "name": "Cal"})
    written = module._update_user_column.call_args.args[2]
    assert written["CALENDAR"]["SUBS"]["k"] == {"display": False, "name": "Cal"}


def test_add_folder_key_keep_existing_leaves_dict_entry_untouched():
    module = _folder_module({"CALENDAR": {"SUBS": {"k": {"display": False, "name": "Mine"}}}})
    module.add_folder_key("u", "CALENDAR", "k", owner_key="SUBS", keep_existing=True,
                          value={"display": True, "name": "Cal"})
    module._update_user_column.assert_not_called()

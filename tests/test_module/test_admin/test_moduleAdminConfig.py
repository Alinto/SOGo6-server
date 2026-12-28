"""
Tests unitaires pour ModuleAdminConfig (Module layer).
Ces tests utilisent un fake ClientSQL pour tester la logique métier du module.
"""

import pytest
from copy import deepcopy
from unittest.mock import MagicMock, patch

from app.module.admin.ModuleAdminConfig import ModuleAdminConfig, _compute_diff
from app.utils.exceptions import RequestException, AggravatedException, BugException
from app.utils import errors as err
from app.utils.api.paginate_sort_filter import CollectionPaginateArgs


# ---------------------------------------------------------------------------
# Helpers / constants
# ---------------------------------------------------------------------------

DOMAIN_ID = "example.com"

DEFAULT_DOMAIN_SETTINGS = {
    "SOGoLoginDomain": "example.com",
    "SOGoTimeZone": "UTC",
    "nested": {
        "key1": "value1",
        "key2": "value2",
    },
}

SYSTEM_SETTINGS = {
    "SOGoSMTPServer": "smtp.example.com",
    "SOGoIMAPServer": "imap.example.com",
}


def _make_collection_param(page=1, page_size=20, sort_by=None, sort_order=None, fields=None, fields_action=None):
    """Helper to build a CollectionPaginateArgs for tests."""
    return CollectionPaginateArgs(
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
        fields=fields,
        fields_action=fields_action,
    )


# ---------------------------------------------------------------------------
# Fake ClientSQL
# ---------------------------------------------------------------------------

class FakeClientSQL:
    """Fake ClientSQL for testing ModuleAdminConfig."""

    def __init__(self):
        # Configurable results
        self.select_result = []          # list of tuples returned by select_from_table
        self.insert_result = 1
        self.update_result = 1
        self.delete_result = 1
        self.count_result = 0

        # Track method calls
        self.connect_calls = 0
        self.select_calls = []
        self.insert_calls = []
        self.update_calls = []
        self.delete_calls = []
        self.count_calls = []

    def connect(self):
        self.connect_calls += 1

    def connect_if_needed(self):
        if not self.connect_calls:
            self.connect()

    def select_from_table(self, table, columns, condition=None, offset=None, limit=None, sort_by=None, order=None):
        self.select_calls.append({
            "table": table,
            "columns": columns,
            "condition": condition,
        })
        result = self.select_result
        if isinstance(result, BaseException):
            raise result
        return iter(result)

    def insert_in_table(self, table_name, column_tuple, values_tuple):
        self.insert_calls.append({
            "table_name": table_name,
            "column_tuple": column_tuple,
            "values_tuple": values_tuple,
        })
        result = self.insert_result
        if isinstance(result, BaseException):
            raise result
        return result

    def update_in_table(self, table_name, column_tuple, values_list, condition=None):
        self.update_calls.append({
            "table_name": table_name,
            "column_tuple": column_tuple,
            "values_list": values_list,
        })
        result = self.update_result
        if isinstance(result, BaseException):
            raise result
        return result

    def delete_row_in_table(self, table_name, condition, expected_row=1):
        self.delete_calls.append({
            "table_name": table_name,
            "condition": condition,
        })
        result = self.delete_result
        if isinstance(result, BaseException):
            raise result
        return result

    def count_row_in_table(self, table_name, condition=None):
        self.count_calls.append({"table_name": table_name})
        result = self.count_result
        if isinstance(result, BaseException):
            raise result
        return result


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def _make_module(monkeypatch, fake_db=None):
    """Create a ModuleAdminConfig with a patched sogo_db_manager."""
    if fake_db is None:
        fake_db = FakeClientSQL()

    mock_process_settings = MagicMock()
    mock_process_settings.SOGO_P_DB_TYPE = "MySQL"
    mock_process_settings.SOGO_AES_ENC_KEY = "0123456789abcdef0123456789abcdef"
    mock_process_settings.get_db_settings.return_value = {}

    with patch("app.module.admin.ModuleAdminConfig.get_sogo6_database", return_value=fake_db):
        module = ModuleAdminConfig(process_settings=mock_process_settings)

    return module, fake_db


# ===========================================================================
# Tests for _compute_diff (standalone function)
# ===========================================================================

def test_compute_diff_empty_dicts():
    """_compute_diff on two empty dicts returns empty dict."""
    assert _compute_diff({}, {}) == {}


def test_compute_diff_no_difference():
    """_compute_diff with identical dicts returns empty dict."""
    d = {"a": 1, "b": "x"}
    assert _compute_diff(d, d) == {}


def test_compute_diff_new_key():
    """Key present in merged but not in defaults is included in diff."""
    merged = {"a": 1, "b": 2}
    defaults = {"a": 1}
    diff = _compute_diff(merged, defaults)
    assert diff == {"b": 2}


def test_compute_diff_changed_value():
    """Key with different value from default is included in diff."""
    merged = {"a": 1, "b": "changed"}
    defaults = {"a": 1, "b": "original"}
    diff = _compute_diff(merged, defaults)
    assert diff == {"b": "changed"}


def test_compute_diff_nested_no_diff():
    """Identical nested dicts produce empty diff."""
    merged = {"nested": {"x": 1}}
    defaults = {"nested": {"x": 1}}
    assert _compute_diff(merged, defaults) == {}


def test_compute_diff_nested_with_diff():
    """Nested dicts: only diverging sub-keys are returned."""
    merged = {"nested": {"x": 1, "y": 99}}
    defaults = {"nested": {"x": 1, "y": 2}}
    diff = _compute_diff(merged, defaults)
    assert diff == {"nested": {"y": 99}}


def test_compute_diff_nested_new_key():
    """Nested dict with entirely new key."""
    merged = {"nested": {"x": 1, "new": "val"}}
    defaults = {"nested": {"x": 1}}
    diff = _compute_diff(merged, defaults)
    assert diff == {"nested": {"new": "val"}}


# ===========================================================================
# Tests for initialization
# ===========================================================================

def test_module_init_success(monkeypatch):
    """Test ModuleAdminConfig can be instantiated with valid mocked settings."""
    module, fake_db = _make_module(monkeypatch)
    assert isinstance(module, ModuleAdminConfig)
    assert module.sogo_db_manager is fake_db


def test_module_init_without_args_raises():
    """Test ModuleAdminConfig initialization without arguments raises TypeError."""
    with pytest.raises(TypeError):
        ModuleAdminConfig()


# ===========================================================================
# Tests for get_system_settings
# ===========================================================================

def test_get_system_settings_empty_table(monkeypatch):
    """get_system_settings returns empty dict when TABLE_SETTINGS is empty."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []

    result = module.get_system_settings()

    assert result == {}


def test_get_system_settings_with_data(monkeypatch):
    """get_system_settings returns the stored settings dict."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(SYSTEM_SETTINGS,)]

    result = module.get_system_settings()

    assert result == SYSTEM_SETTINGS


def test_get_system_settings_too_many_rows_raises(monkeypatch):
    """get_system_settings raises AggravatedException when TABLE_SETTINGS has more than 1 row."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(SYSTEM_SETTINGS,), (SYSTEM_SETTINGS,)]

    with pytest.raises(AggravatedException):
        module.get_system_settings()


# ===========================================================================
# Tests for get_default_domain_settings
# ===========================================================================

def test_get_default_domain_settings_empty_table(monkeypatch):
    """get_default_domain_settings returns empty dict when table is empty."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []

    result = module.get_default_domain_settings()

    assert result == {}


def test_get_default_domain_settings_with_data(monkeypatch):
    """get_default_domain_settings returns stored default domain settings."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(DEFAULT_DOMAIN_SETTINGS,)]

    result = module.get_default_domain_settings()

    assert result == DEFAULT_DOMAIN_SETTINGS


def test_get_default_domain_settings_too_many_rows_raises(monkeypatch):
    """get_default_domain_settings raises AggravatedException when table has more than 1 row."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(DEFAULT_DOMAIN_SETTINGS,), (DEFAULT_DOMAIN_SETTINGS,)]

    with pytest.raises(AggravatedException):
        module.get_default_domain_settings()


# ===========================================================================
# Tests for get_request_settings
# ===========================================================================

def test_get_request_settings_returns_tuple(monkeypatch):
    """get_request_settings returns the system, default domain and debug settings."""
    module, fake_db = _make_module(monkeypatch)
    debug = {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_IMAP": "DEBUG"}}
    fake_db.select_result = [(SYSTEM_SETTINGS, DEFAULT_DOMAIN_SETTINGS, debug)]

    result = module.get_request_settings()

    assert result == (SYSTEM_SETTINGS, DEFAULT_DOMAIN_SETTINGS, debug)


def test_get_request_settings_null_debug(monkeypatch):
    """get_request_settings returns {} for a NULL debug column."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(SYSTEM_SETTINGS, DEFAULT_DOMAIN_SETTINGS, None)]

    assert module.get_request_settings()[2] == {}


def test_get_request_settings_empty_table(monkeypatch):
    """get_request_settings returns three distinct empty dicts when table is empty."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []

    result = module.get_request_settings()

    assert result == ({}, {}, {})
    assert result[0] is not result[1]


# ===========================================================================
# Tests for get_one_domain_setting_diff
# ===========================================================================

def test_get_one_domain_setting_diff_no_domain(monkeypatch):
    """get_one_domain_setting_diff returns {} when domain not found."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []

    result = module.get_one_domain_setting_diff(DOMAIN_ID)

    assert result == {}


def test_get_one_domain_setting_diff_with_data(monkeypatch):
    """get_one_domain_setting_diff returns the stored diff dict."""
    module, fake_db = _make_module(monkeypatch)
    diff = {"SOGoTimeZone": "Europe/Paris"}
    fake_db.select_result = [(diff,)]

    result = module.get_one_domain_setting_diff(DOMAIN_ID)

    assert result == diff


def test_get_one_domain_setting_diff_none_value(monkeypatch):
    """get_one_domain_setting_diff returns {} when stored value is None."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(None,)]

    result = module.get_one_domain_setting_diff(DOMAIN_ID)

    assert result == {}


# ===========================================================================
# Tests for get_one_domain_setting
# ===========================================================================

def test_get_one_domain_setting_not_found_returns_default(monkeypatch):
    """get_one_domain_setting returns default settings when domain does not exist."""
    module, fake_db = _make_module(monkeypatch)

    # First call (domain lookup) returns nothing; second call (default settings) returns data
    call_count = [0]
    def select_side_effect(*args, **kwargs):
        call_count[0] += 1
        if call_count[0] == 1:
            return iter([])
        # second call is for default domain settings
        return iter([(DEFAULT_DOMAIN_SETTINGS,)])

    fake_db.select_from_table = lambda **kw: select_side_effect(**kw)

    # Patch to intercept positional calls too
    original_select = fake_db.select_from_table

    # Use monkeypatch on the method
    results_queue = [[], [(DEFAULT_DOMAIN_SETTINGS,)]]
    idx = [0]

    def queued_select(table, columns, condition=None, **kwargs):
        res = results_queue[idx[0]] if idx[0] < len(results_queue) else []
        idx[0] += 1
        return iter(res)

    fake_db.select_from_table = queued_select

    result = module.get_one_domain_setting("nonexistent.com")

    assert "settings" in result
    assert result["domain_name"] == "default"


def test_get_one_domain_setting_found_merges_with_defaults(monkeypatch):
    """get_one_domain_setting merges domain diff with default settings."""
    module, fake_db = _make_module(monkeypatch)

    domain_diff = {"SOGoTimeZone": "Europe/Paris"}
    default_settings = deepcopy(DEFAULT_DOMAIN_SETTINGS)

    # Queue: 1st select = domain row, 2nd select = default settings row
    from app.config.db import tables as tbl

    results_queue = [
        # domain select returns one row with all columns (id, hash, name, desc, info, settings, origin, user_defaults)
        [(
            1,
            "hash123",
            DOMAIN_ID,
            "Example description",
            {},
            domain_diff,
            {},
            {"USER_GENERAL": {"SOGO_U_LANGUAGE": "French"}},
        )],
        # default settings select
        [(default_settings,)],
    ]
    idx = [0]

    def queued_select(table, columns, condition=None, **kwargs):
        res = results_queue[idx[0]] if idx[0] < len(results_queue) else []
        idx[0] += 1
        return iter(res)

    fake_db.select_from_table = queued_select

    result = module.get_one_domain_setting(DOMAIN_ID)

    assert "settings" in result
    assert result["settings"]["SOGoTimeZone"] == "Europe/Paris"
    assert "origin" in result
    # The user defaults have their own resource and are not exposed with the domain settings
    assert tbl.COL_DOMAIN_USER_DEFAULTS.name not in result


def test_get_one_domain_setting_too_many_rows_raises(monkeypatch):
    """get_one_domain_setting raises AggravatedException when multiple rows found."""
    module, fake_db = _make_module(monkeypatch)

    row = (1, "hash", DOMAIN_ID, "desc", {}, {}, {})
    fake_db.select_result = [row, row]  # two identical rows => error
    with pytest.raises(AggravatedException):
        module.get_one_domain_setting(DOMAIN_ID)


# ===========================================================================
# Tests for create_domain_settings
# ===========================================================================

def test_create_domain_settings_success(monkeypatch):
    """create_domain_settings inserts a new domain and returns its data."""
    module, fake_db = _make_module(monkeypatch)

    # Queue: domain existence check returns empty; default settings returns data
    results_queue = [
        [],                               # domain does not exist yet
        [(DEFAULT_DOMAIN_SETTINGS,)],     # default domain settings
    ]
    idx = [0]

    def queued_select(table, columns, condition=None, **kwargs):
        res = results_queue[idx[0]] if idx[0] < len(results_queue) else []
        idx[0] += 1
        return iter(res)

    fake_db.select_from_table = queued_select

    new_param = {
        "domain_name": DOMAIN_ID,
        "domain_description": "A test domain",
        "domain_info": {},
        "settings": {},
    }

    # Patch check_data_for_sogo_schemas to avoid schema validation
    with patch("app.module.admin.ModuleAdminConfig.check_data_for_sogo_schemas", return_value={}):
        error_code, result = module.create_domain_settings(new_param)

    assert len(fake_db.insert_calls) == 1
    assert result["domain_name"] == DOMAIN_ID
    assert result["domain_description"] == "A test domain"
    assert "hash" in result
    assert "settings" in result
    assert "origin" in result
    # A new domain starts without any user defaults override
    row = dict(zip(fake_db.insert_calls[0]["column_tuple"], fake_db.insert_calls[0]["values_tuple"][0]))
    assert row[tbl.COL_DOMAIN_USER_DEFAULTS.name] == {}


def test_create_domain_settings_domain_already_exists_raises(monkeypatch):
    """create_domain_settings raises RequestException when domain name is already taken."""
    module, fake_db = _make_module(monkeypatch)

    # Domain already exists
    fake_db.select_result = [(DOMAIN_ID,)]

    new_param = {
        "domain_name": DOMAIN_ID,
        "domain_description": "desc",
    }

    with pytest.raises(RequestException) as exc_info:
        module.create_domain_settings(new_param)

    assert exc_info.value.error == err.ERROR_DOMAIN_NAME_TAKEN


def test_create_domain_settings_insert_fails_raises(monkeypatch):
    """create_domain_settings raises BugException when insert returns wrong count."""
    module, fake_db = _make_module(monkeypatch)

    results_queue = [
        [],
        [(DEFAULT_DOMAIN_SETTINGS,)],
    ]
    idx = [0]

    def queued_select(table, columns, condition=None, **kwargs):
        res = results_queue[idx[0]] if idx[0] < len(results_queue) else []
        idx[0] += 1
        return iter(res)

    fake_db.select_from_table = queued_select
    fake_db.insert_result = 0  # simulate insert failure

    new_param = {
        "domain_name": DOMAIN_ID,
        "domain_description": "desc",
        "settings": {},
    }

    with patch("app.module.admin.ModuleAdminConfig.check_data_for_sogo_schemas", return_value={}):
        with pytest.raises(BugException):
            module.create_domain_settings(new_param)


# ===========================================================================
# Tests for update_one_domain_settings
# ===========================================================================

def test_update_one_domain_settings_success(monkeypatch):
    """update_one_domain_settings updates an existing domain and returns new data."""
    module, fake_db = _make_module(monkeypatch)

    domain_diff = {"SOGoTimeZone": "UTC"}
    default_settings = deepcopy(DEFAULT_DOMAIN_SETTINGS)

    # Queue for all select calls:
    # 1. connect() + domain lookup in update_one_domain_settings
    # 2. domain lookup in get_one_domain_setting (called inside)
    # 3. default settings lookup
    results_queue = [
        [(1, "hash123", DOMAIN_ID, "desc", {}, domain_diff, {})],
        [(default_settings,)],
        [(default_settings,)],
    ]
    idx = [0]

    def queued_select(table, columns, condition=None, **kwargs):
        res = results_queue[idx[0]] if idx[0] < len(results_queue) else []
        idx[0] += 1
        return iter(res)

    fake_db.select_from_table = queued_select

    new_param = {"SOGoTimeZone": "America/New_York"}

    with patch("app.module.admin.ModuleAdminConfig.check_data_for_sogo_schemas", return_value={}):
        error_code, result = module.update_one_domain_settings(DOMAIN_ID, new_param)

    assert len(fake_db.update_calls) == 1
    assert result["domain_name"] == DOMAIN_ID
    assert "settings" in result
    assert "origin" in result


def test_update_one_domain_settings_update_fails_raises(monkeypatch):
    """update_one_domain_settings raises BugException when update returns wrong count."""
    module, fake_db = _make_module(monkeypatch)

    domain_diff = {}
    default_settings = deepcopy(DEFAULT_DOMAIN_SETTINGS)

    results_queue = [
        [(1, "hash123", DOMAIN_ID, "desc", {}, domain_diff, {})],
        [(default_settings,)],
        [(default_settings,)],
    ]
    idx = [0]

    def queued_select(table, columns, condition=None, **kwargs):
        res = results_queue[idx[0]] if idx[0] < len(results_queue) else []
        idx[0] += 1
        return iter(res)

    fake_db.select_from_table = queued_select
    fake_db.update_result = 0  # simulate failure

    with patch("app.module.admin.ModuleAdminConfig.check_data_for_sogo_schemas", return_value={}):
        with pytest.raises(BugException):
            module.update_one_domain_settings(DOMAIN_ID, {})


# ===========================================================================
# Tests for delete_one_domain_setting
# ===========================================================================

def test_delete_one_domain_setting_success(monkeypatch):
    """delete_one_domain_setting deletes the domain and returns count."""
    module, fake_db = _make_module(monkeypatch)

    results_queue = [
        [(1, "hash123", DOMAIN_ID, "desc", {}, {}, {})],
        [(DEFAULT_DOMAIN_SETTINGS,)],
    ]
    idx = [0]

    def queued_select(table, columns, condition=None, **kwargs):
        res = results_queue[idx[0]] if idx[0] < len(results_queue) else []
        idx[0] += 1
        return iter(res)

    fake_db.select_from_table = queued_select

    result = module.delete_one_domain_setting(DOMAIN_ID)

    assert result == 1
    assert len(fake_db.delete_calls) == 1


def test_delete_one_domain_setting_propagates_error(monkeypatch):
    """delete_one_domain_setting propagates exception from the db manager."""
    module, fake_db = _make_module(monkeypatch)

    results_queue = [
        [(1, "hash123", DOMAIN_ID, "desc", {}, {}, {})],
        [(DEFAULT_DOMAIN_SETTINGS,)],
    ]
    idx = [0]

    def queued_select(table, columns, condition=None, **kwargs):
        res = results_queue[idx[0]] if idx[0] < len(results_queue) else []
        idx[0] += 1
        return iter(res)

    fake_db.select_from_table = queued_select
    fake_db.delete_result = Exception("DB error")

    with pytest.raises(Exception, match="DB error"):
        module.delete_one_domain_setting(DOMAIN_ID)


# ===========================================================================
# Tests for update_system_settings
# ===========================================================================

def test_update_system_settings_insert_first_time(monkeypatch):
    """update_system_settings inserts when TABLE_SETTINGS is empty."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []  # no row yet

    with patch("app.module.admin.ModuleAdminConfig.check_data_for_sogo_schemas", return_value=SYSTEM_SETTINGS):
        error_code, result = module.update_system_settings(SYSTEM_SETTINGS)

    assert len(fake_db.insert_calls) == 1
    assert result == SYSTEM_SETTINGS


def test_update_system_settings_update_existing(monkeypatch):
    """update_system_settings updates when TABLE_SETTINGS already has a row."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(deepcopy(SYSTEM_SETTINGS),)]

    new_values = {"SOGoSMTPServer": "smtp2.example.com"}

    with patch("app.module.admin.ModuleAdminConfig.check_data_for_sogo_schemas", return_value={**SYSTEM_SETTINGS, **new_values}):
        error_code, result = module.update_system_settings(new_values)

    assert len(fake_db.update_calls) == 1


def test_update_system_settings_too_many_rows_raises(monkeypatch):
    """update_system_settings raises AggravatedException when TABLE_SETTINGS has >1 row."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(SYSTEM_SETTINGS,), (SYSTEM_SETTINGS,)]

    with pytest.raises(AggravatedException):
        module.update_system_settings({})


# ===========================================================================
# Tests for update_debug_settings
# ===========================================================================

def test_update_debug_settings_insert_first_time(monkeypatch):
    """update_debug_settings inserts a full row, the debug column last."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []

    _, result = module.update_debug_settings({"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_IMAP": "debug"}})

    assert result["DEBUG_LOG_LEVELS"]["SOGO_DBG_LOG_IMAP"] == "DEBUG"
    assert result["DEBUG_LOG_LEVELS"]["SOGO_DBG_LOG_SQL"] == "WARNING"
    row = fake_db.insert_calls[0]["values_tuple"][0]
    assert fake_db.insert_calls[0]["column_tuple"][-1] == "settings_debug"
    assert row[-1] == result


def test_update_debug_settings_null_column(monkeypatch):
    """update_debug_settings works on a NULL debug column and fills the trace uid and expiry."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(None,)]

    _, result = module.update_debug_settings({"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_LOGGERS": ["imap"]}}})

    trace = result["DEBUG_TRACES"]["jdoe"]
    assert trace["SOGO_DBG_TRACE_UID"] == "jdoe"
    assert trace["SOGO_DBG_TRACE_LEVEL"] == "DEBUG"
    assert trace["SOGO_DBG_TRACE_EXPIRES_AT"]
    assert fake_db.update_calls[0]["column_tuple"] == ("settings_debug",)


def test_update_debug_settings_removes_and_purges_traces(monkeypatch):
    """null removes a trace, expired traces are dropped, others are kept."""
    module, fake_db = _make_module(monkeypatch)
    current = {"DEBUG_TRACES": {
        "old": {"SOGO_DBG_TRACE_UID": "old", "SOGO_DBG_TRACE_EXPIRES_AT": "2020-01-01T00:00:00+00:00"},
        "gone": {"SOGO_DBG_TRACE_UID": "gone", "SOGO_DBG_TRACE_EXPIRES_AT": "2999-01-01T00:00:00+00:00"},
        "kept": {"SOGO_DBG_TRACE_UID": "kept", "SOGO_DBG_TRACE_EXPIRES_AT": "2999-01-01T00:00:00+00:00"},
    }}
    fake_db.select_result = [(current,)]

    _, result = module.update_debug_settings({"DEBUG_TRACES": {"gone": None}})

    assert list(result["DEBUG_TRACES"]) == ["kept"]


def _hours_ahead(value: str) -> float:
    from datetime import datetime, timezone
    return (datetime.fromisoformat(value) - datetime.now(timezone.utc)).total_seconds() / 3600


def test_update_debug_settings_level_change_sets_expiry(monkeypatch):
    """A level changed without expiry date lasts 24 h; no expiry is kept once all levels are WARNING or above."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [({},)]

    _, result = module.update_debug_settings({"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG"}})
    assert 23.9 < _hours_ahead(result["DEBUG_LOG_LEVELS"]["SOGO_DBG_LOG_EXPIRES_AT"]) <= 24

    fake_db.select_result = [(result,)]
    _, result = module.update_debug_settings({"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "WARNING"}})
    assert "SOGO_DBG_LOG_EXPIRES_AT" not in result["DEBUG_LOG_LEVELS"]


def test_update_debug_settings_ended_levels_back_to_warning(monkeypatch):
    """Stored levels whose expiry passed go back to WARNING at the next change."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [({"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG", "SOGO_DBG_LOG_IMAP": "ERROR",
                                                    "SOGO_DBG_LOG_EXPIRES_AT": "2020-01-01T00:00:00+00:00"}},)]

    _, result = module.update_debug_settings({"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_REASON": "ticket 42"}}})

    assert result["DEBUG_LOG_LEVELS"]["SOGO_DBG_LOG_SQL"] == "WARNING"
    assert result["DEBUG_LOG_LEVELS"]["SOGO_DBG_LOG_IMAP"] == "ERROR"
    assert "SOGO_DBG_LOG_EXPIRES_AT" not in result["DEBUG_LOG_LEVELS"]
    assert result["DEBUG_TRACES"]["jdoe"]["SOGO_DBG_TRACE_REASON"] == "ticket 42"


def test_update_debug_settings_max_hours(monkeypatch):
    """SOGO_P_DEBUG_MAX_HOURS caps the default expiry and the stored ones."""
    from app.config.settings.ProcessSetting import process_config
    monkeypatch.setattr(process_config, "SOGO_P_DEBUG_MAX_HOURS", 2)
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [({"DEBUG_TRACES": {"old": {"SOGO_DBG_TRACE_UID": "old",
                                                        "SOGO_DBG_TRACE_EXPIRES_AT": "2999-01-01T00:00:00+00:00"}}},)]

    _, result = module.update_debug_settings({"DEBUG_TRACES": {"jdoe": {}},
                                              "DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG"}})

    assert _hours_ahead(result["DEBUG_TRACES"]["jdoe"]["SOGO_DBG_TRACE_EXPIRES_AT"]) <= 2
    assert _hours_ahead(result["DEBUG_TRACES"]["old"]["SOGO_DBG_TRACE_EXPIRES_AT"]) <= 2
    assert _hours_ahead(result["DEBUG_LOG_LEVELS"]["SOGO_DBG_LOG_EXPIRES_AT"]) <= 2


def test_get_debug_settings_hides_ended(monkeypatch):
    """GET shows the settings in force: ended traces removed, ended levels back to WARNING."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [({
        "DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "DEBUG", "SOGO_DBG_LOG_EXPIRES_AT": "2020-01-01T00:00:00+00:00"},
        "DEBUG_TRACES": {"old": {"SOGO_DBG_TRACE_UID": "old", "SOGO_DBG_TRACE_EXPIRES_AT": "2020-01-01T00:00:00+00:00"}},
    },)]

    result = module.get_debug_settings()

    assert result == {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_SQL": "WARNING"}, "DEBUG_TRACES": {}}


@pytest.mark.parametrize("patch_data", [
    {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_IMAP": "VERBOSE"}},
    {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_IMAP": "DEBUG", "SOGO_DBG_LOG_EXPIRES_AT": "2020-01-01T00:00:00+00:00"}},
    {"DEBUG_LOG_LEVELS": {"SOGO_DBG_LOG_IMAP": "DEBUG", "SOGO_DBG_LOG_EXPIRES_AT": "2999-01-01T00:00:00+00:00"}},
    {"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_EXPIRES_AT": "2999-01-01T00:00:00+00:00"}}},
    {"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_EXPIRES_AT": "2020-01-01T00:00:00+00:00"}}},
    {"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_REASON": "x" * 501}}},
    {"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_LOGGERS": ["unknown"]}}},
    {"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_EXPIRES_AT": "tomorrow"}}},
    {"DEBUG_TRACES": {"jdoe": {"SOGO_DBG_TRACE_EXPIRES_AT": "2999-01-01T00:00:00"}}},
])
def test_update_debug_settings_invalid(monkeypatch, patch_data):
    """Unknown levels or loggers and expiry dates without time zone are rejected."""
    from marshmallow import ValidationError
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [({},)]

    with pytest.raises(ValidationError):
        module.update_debug_settings(patch_data)
    assert not fake_db.update_calls


# ===========================================================================
# Tests for update_domain_default_settings
# ===========================================================================

def test_update_domain_default_settings_insert_first_time(monkeypatch):
    """update_domain_default_settings inserts when TABLE_SETTINGS is empty."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []

    with patch("app.module.admin.ModuleAdminConfig.check_data_for_sogo_schemas", return_value=DEFAULT_DOMAIN_SETTINGS):
        error_code, result = module.update_domain_default_settings(DEFAULT_DOMAIN_SETTINGS)

    assert len(fake_db.insert_calls) == 1


def test_update_domain_default_settings_update_existing(monkeypatch):
    """update_domain_default_settings updates when TABLE_SETTINGS already has a row."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(deepcopy(DEFAULT_DOMAIN_SETTINGS),)]

    new_values = {"SOGoTimeZone": "America/New_York"}

    with patch("app.module.admin.ModuleAdminConfig.check_data_for_sogo_schemas", return_value={**DEFAULT_DOMAIN_SETTINGS, **new_values}):
        error_code, result = module.update_domain_default_settings(new_values)

    assert len(fake_db.update_calls) == 1


def test_update_domain_default_settings_too_many_rows_raises(monkeypatch):
    """update_domain_default_settings raises AggravatedException when TABLE_SETTINGS has >1 row."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(DEFAULT_DOMAIN_SETTINGS,), (DEFAULT_DOMAIN_SETTINGS,)]

    with pytest.raises(AggravatedException):
        module.update_domain_default_settings({})


# ===========================================================================
# Tests for get_all_domains_settings
# ===========================================================================

def test_get_all_domains_settings_empty(monkeypatch):
    """get_all_domains_settings returns (0, []) when there are no domains."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.count_result = 0
    fake_db.select_result = []

    count, domains = module.get_all_domains_settings(_make_collection_param())

    assert count == 0
    assert domains == []


def test_get_all_domains_settings_with_results(monkeypatch):
    """get_all_domains_settings returns paginated domain list."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.count_result = 2

    from app.config.db import tables as tbl
    col_names = [col.name for col in tbl.TABLE_DOMAIN.columns]

    # Build two fake rows matching the column order
    def make_row(domain_name):
        row = []
        for col in tbl.TABLE_DOMAIN.columns:
            if col.name == tbl.COL_DOMAIN_NAME.name:
                row.append(domain_name)
            elif col.name == tbl.COL_DOMAIN_SETTINGS.name:
                row.append({})
            else:
                row.append(None)
        return tuple(row)

    fake_db.select_result = [make_row("a.com"), make_row("b.com")]

    count, domains = module.get_all_domains_settings(_make_collection_param())

    assert count == 2
    assert len(domains) == 2
    assert any(d.get(tbl.COL_DOMAIN_NAME.name) == "a.com" for d in domains)


def test_get_all_domains_settings_pagination(monkeypatch):
    """get_all_domains_settings passes pagination parameters to the db."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.count_result = 50
    fake_db.select_result = []

    # page=3, page_size=10 => offset=20, limit=10
    module.get_all_domains_settings(_make_collection_param(page=3, page_size=10))

    assert len(fake_db.count_calls) == 1


# ===========================================================================
# Tests for the default user preferences (global and per domain)
# ===========================================================================

from app.config.db import tables as tbl  # pylint: disable=wrong-import-position
from app.config.settings.SogoSchema import check_data_for_sogo_schemas  # pylint: disable=wrong-import-position
from app.config.settings.UserSettings import get_all_user_settings_schema  # pylint: disable=wrong-import-position
from marshmallow import ValidationError  # pylint: disable=wrong-import-position


class SequencedFakeClientSQL(FakeClientSQL):
    """FakeClientSQL returning a different select result for each successive call."""

    def __init__(self, select_results):
        super().__init__()
        self.select_results = list(select_results)

    def select_from_table(self, table, columns, condition=None, offset=None, limit=None, sort_by=None, order=None):
        self.select_calls.append({"table": table, "columns": columns, "condition": condition})
        return iter(self.select_results.pop(0))


def _user_marshmallow_defaults() -> dict:
    """Complete default user preferences, as produced by marshmallow."""
    return check_data_for_sogo_schemas({}, get_all_user_settings_schema)


def test_get_user_default_settings_empty_table(monkeypatch):
    """get_user_default_settings returns {} when TABLE_SETTINGS is empty."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []
    assert module.get_user_default_settings() == {}


def test_get_user_default_settings_null_column(monkeypatch):
    """get_user_default_settings returns {} when the column is NULL (database older than the column)."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(None,)]
    assert module.get_user_default_settings() == {}


def test_update_user_default_settings_fills_marshmallow_defaults(monkeypatch):
    """Updating a NULL column with {} stores the complete marshmallow defaults."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(None,)]

    _, result = module.update_user_default_settings({})

    assert result == _user_marshmallow_defaults()
    assert fake_db.update_calls[0]["column_tuple"] == (tbl.COL_SETTINGS_USER_DEFAULT.name,)
    assert fake_db.update_calls[0]["values_list"] == [result]


def test_update_user_default_settings_merge_patch(monkeypatch):
    """The patch is merged on the stored values, the other values are kept."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(_user_marshmallow_defaults(),)]

    _, result = module.update_user_default_settings({"USER_GENERAL": {"SOGO_U_LANGUAGE": "French"}})

    assert result["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "French"
    assert result["USER_GENERAL"]["SOGO_U_TIMEZONE"] == _user_marshmallow_defaults()["USER_GENERAL"]["SOGO_U_TIMEZONE"]


def test_update_user_default_settings_invalid_raises(monkeypatch):
    """An invalid value raises ValidationError and nothing is written."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(_user_marshmallow_defaults(),)]

    with pytest.raises(ValidationError):
        module.update_user_default_settings({"USER_GENERAL": {"SOGO_U_TIMEZONE": "Not/A_Timezone"}})
    assert fake_db.update_calls == []


def test_update_user_default_settings_insert_first_time(monkeypatch):
    """On an empty TABLE_SETTINGS, the row is inserted with the user defaults in the right column."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []

    _, result = module.update_user_default_settings({})

    values_tuple = fake_db.insert_calls[0]["values_tuple"][0]
    column_tuple = fake_db.insert_calls[0]["column_tuple"]
    assert len(values_tuple) == len(column_tuple)
    row = dict(zip(column_tuple, values_tuple))
    assert row[tbl.COL_SETTINGS_USER_DEFAULT.name] == result
    assert row[tbl.COL_SETTINGS_SYSTEM.name] == {}
    assert row[tbl.COL_SETTINGS_DOMAIN_DEFAULT.name] == {}


def test_update_system_settings_insert_leaves_user_default_empty(monkeypatch):
    """Inserting the system settings creates the row with an empty user defaults column."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []

    with patch("app.module.admin.ModuleAdminConfig.check_data_for_sogo_schemas", return_value=SYSTEM_SETTINGS):
        module.update_system_settings(SYSTEM_SETTINGS)

    row = dict(zip(fake_db.insert_calls[0]["column_tuple"], fake_db.insert_calls[0]["values_tuple"][0]))
    assert row[tbl.COL_SETTINGS_SYSTEM.name] == SYSTEM_SETTINGS
    assert row[tbl.COL_SETTINGS_USER_DEFAULT.name] == {}


def test_get_user_default_settings_for_domain_merges_diff(monkeypatch):
    """The domain diff is applied on top of the global default user preferences."""
    global_settings = _user_marshmallow_defaults()
    domain_diff = {"USER_GENERAL": {"SOGO_U_LANGUAGE": "French"}}
    fake_db = SequencedFakeClientSQL([[(deepcopy(global_settings),)], [(domain_diff,)]])
    module, _ = _make_module(monkeypatch, fake_db)

    result = module.get_user_default_settings_for_domain(DOMAIN_ID)

    assert result["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "French"
    assert result["USER_GENERAL"]["SOGO_U_TIMEZONE"] == global_settings["USER_GENERAL"]["SOGO_U_TIMEZONE"]


def test_get_user_default_settings_for_domain_unknown_domain(monkeypatch):
    """An unknown domain gets the global default user preferences."""
    global_settings = _user_marshmallow_defaults()
    fake_db = SequencedFakeClientSQL([[(deepcopy(global_settings),)], []])
    module, _ = _make_module(monkeypatch, fake_db)

    assert module.get_user_default_settings_for_domain(DOMAIN_ID) == global_settings


def test_get_user_default_settings_for_domain_domainless(monkeypatch):
    """A user without domain gets the global settings, without querying the domain table."""
    global_settings = _user_marshmallow_defaults()
    fake_db = SequencedFakeClientSQL([[(deepcopy(global_settings),)]])
    module, _ = _make_module(monkeypatch, fake_db)

    assert module.get_user_default_settings_for_domain("") == global_settings
    assert len(fake_db.select_calls) == 1


def test_get_one_domain_user_default_settings_unknown_domain(monkeypatch):
    """An unknown domain returns the global settings, all marked as default."""
    global_settings = {"USER_GENERAL": {"SOGO_U_LANGUAGE": "English"}}
    fake_db = SequencedFakeClientSQL([[(global_settings,)], []])
    module, _ = _make_module(monkeypatch, fake_db)

    result = module.get_one_domain_user_default_settings(DOMAIN_ID)

    assert result["domain_name"] == "default"
    assert result["settings"] == global_settings
    assert result["origin"] == {"USER_GENERAL": {"SOGO_U_LANGUAGE": "default"}}


def test_get_one_domain_user_default_settings_with_diff(monkeypatch):
    """A known domain returns the merged settings and the origin of each value."""
    global_settings = {"USER_GENERAL": {"SOGO_U_LANGUAGE": "English", "SOGO_U_TIMEZONE": "UTC"}}
    domain_diff = {"USER_GENERAL": {"SOGO_U_LANGUAGE": "French"}}
    fake_db = SequencedFakeClientSQL([[(global_settings,)], [(domain_diff,)]])
    module, _ = _make_module(monkeypatch, fake_db)

    result = module.get_one_domain_user_default_settings(DOMAIN_ID)

    assert result["domain_name"] == DOMAIN_ID
    assert result["settings"] == {"USER_GENERAL": {"SOGO_U_LANGUAGE": "French", "SOGO_U_TIMEZONE": "UTC"}}
    assert result["origin"] == {"USER_GENERAL": {"SOGO_U_LANGUAGE": DOMAIN_ID, "SOGO_U_TIMEZONE": "default"}}


def test_update_one_domain_user_default_settings_unknown_domain_raises(monkeypatch):
    """Updating the user defaults of an unknown domain raises RequestException (404)."""
    fake_db = SequencedFakeClientSQL([[]])
    module, _ = _make_module(monkeypatch, fake_db)

    with pytest.raises(RequestException) as exc_info:
        module.update_one_domain_user_default_settings(DOMAIN_ID, {})
    assert exc_info.value.error == err.ERROR_DOMAIN_NAME_NOT_FOUND
    assert fake_db.update_calls == []


def test_update_one_domain_user_default_settings_stores_only_diff(monkeypatch):
    """Only the values different from the global ones are stored for the domain."""
    global_settings = _user_marshmallow_defaults()
    fake_db = SequencedFakeClientSQL([[({},)], [(deepcopy(global_settings),)]])
    module, _ = _make_module(monkeypatch, fake_db)

    patch_data = {"USER_GENERAL": {"SOGO_U_LANGUAGE": "French",
                                   "SOGO_U_TIMEZONE": global_settings["USER_GENERAL"]["SOGO_U_TIMEZONE"]}}
    _, result = module.update_one_domain_user_default_settings(DOMAIN_ID, patch_data)

    stored = fake_db.update_calls[0]
    assert stored["column_tuple"] == (tbl.COL_DOMAIN_USER_DEFAULTS.name,)
    assert stored["values_list"] == [{"USER_GENERAL": {"SOGO_U_LANGUAGE": "French"}}]
    assert result["settings"]["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "French"
    assert result["origin"]["USER_GENERAL"]["SOGO_U_LANGUAGE"] == DOMAIN_ID
    assert result["origin"]["USER_GENERAL"]["SOGO_U_TIMEZONE"] == "default"


def test_update_one_domain_user_default_settings_null_reverts_to_global(monkeypatch):
    """A null value removes the domain override: the global value applies again."""
    global_settings = _user_marshmallow_defaults()
    global_settings["USER_GENERAL"]["SOGO_U_LANGUAGE"] = "German"
    stored_diff = {"USER_GENERAL": {"SOGO_U_LANGUAGE": "French"}}
    fake_db = SequencedFakeClientSQL([[(stored_diff,)], [(deepcopy(global_settings),)]])
    module, _ = _make_module(monkeypatch, fake_db)

    _, result = module.update_one_domain_user_default_settings(DOMAIN_ID, {"USER_GENERAL": {"SOGO_U_LANGUAGE": None}})

    assert fake_db.update_calls[0]["values_list"] == [{}]
    assert result["settings"]["USER_GENERAL"]["SOGO_U_LANGUAGE"] == "German"


def test_update_one_domain_user_default_settings_invalid_raises(monkeypatch):
    """An invalid value raises ValidationError and nothing is written."""
    fake_db = SequencedFakeClientSQL([[({},)], [(_user_marshmallow_defaults(),)]])
    module, _ = _make_module(monkeypatch, fake_db)

    with pytest.raises(ValidationError):
        module.update_one_domain_user_default_settings(DOMAIN_ID, {"USER_GENERAL": {"SOGO_U_TIMEZONE": "Not/A_Timezone"}})
    assert fake_db.update_calls == []


def test_update_one_domain_user_default_settings_update_fails_raises(monkeypatch):
    """BugException is raised when the update does not touch exactly one row."""
    fake_db = SequencedFakeClientSQL([[({},)], [(_user_marshmallow_defaults(),)]])
    fake_db.update_result = 0
    module, _ = _make_module(monkeypatch, fake_db)

    with pytest.raises(BugException):
        module.update_one_domain_user_default_settings(DOMAIN_ID, {})


def test_get_dynamic_form_settings_includes_user(monkeypatch):
    """The dynamic form exposes the user settings schemas for the admin UI."""
    module, _ = _make_module(monkeypatch)
    form = module.get_dynamic_form_settings()
    assert len(form["user"]) == len(get_all_user_settings_schema())


def test_get_dynamic_form_settings_is_json(monkeypatch):
    """The whole dynamic form can be sent as JSON: callable defaults (dump_default=list) are called."""
    import json
    module, _ = _make_module(monkeypatch)
    form = module.get_dynamic_form_settings()
    json.dumps(form)
    assert len(form["debug"]) == 2


# ---------------------------------------------------------------------------
# Version
# ---------------------------------------------------------------------------

def test_set_version(monkeypatch):
    module, fake_db = _make_module(monkeypatch)
    module.set_version("6.1.0")
    assert fake_db.update_calls[0]["column_tuple"] == ("settings_version",)
    assert fake_db.update_calls[0]["values_list"] == ["6.1.0"]


def test_set_version_already_stored(monkeypatch):
    """MariaDB may count 0 updated row when the value is the same"""
    module, fake_db = _make_module(monkeypatch)
    fake_db.update_result = 0
    fake_db.select_result = [("6.1.0",)]
    module.set_version("6.1.0")


def test_set_version_keeps_the_connection(monkeypatch):
    """set_version and its check through get_version reuse the same connection"""
    module, fake_db = _make_module(monkeypatch)
    fake_db.update_result = 0
    fake_db.select_result = [("6.1.0",)]
    module.set_version("6.1.0")
    assert fake_db.connect_calls == 1


def test_get_version_not_configured(monkeypatch):
    """Empty table: no version"""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []
    assert module.get_version() is None


def test_set_version_not_stored(monkeypatch):
    module, fake_db = _make_module(monkeypatch)
    fake_db.update_result = 0
    fake_db.select_result = [("6.0.0",)]
    with pytest.raises(AggravatedException, match="Could not store the version 6.1.0"):
        module.set_version("6.1.0")


def test_get_domain_settings_selects_the_columns_by_name(monkeypatch):
    """The values are read by position: SELECT * would depend on the physical order of the table"""
    from app.config.db import tables as tbl
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = []
    module.get_one_domain_setting(DOMAIN_ID)
    assert fake_db.select_calls[0]["table"] is tbl.TABLE_DOMAIN
    assert fake_db.select_calls[0]["columns"] == tbl.TABLE_DOMAIN.columns


@pytest.mark.parametrize("current", [None, {}, {"DEBUG_TRACES": {}}])
def test_update_debug_settings_empty_trace_uses_defaults(monkeypatch, current):
    """{"jdoe": {}} creates a trace with the defaults, although merge patch drops empty objects."""
    module, fake_db = _make_module(monkeypatch)
    fake_db.select_result = [(current,)]

    _, result = module.update_debug_settings({"DEBUG_TRACES": {"jdoe": {}}})

    trace = result["DEBUG_TRACES"]["jdoe"]
    assert (trace["SOGO_DBG_TRACE_UID"], trace["SOGO_DBG_TRACE_LOGGERS"]) == ("jdoe", [])
    assert 23.9 < _hours_ahead(trace["SOGO_DBG_TRACE_EXPIRES_AT"]) <= 24

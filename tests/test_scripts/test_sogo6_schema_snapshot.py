"""
scripts/migration/sogo6_schema.json must match the SOGo 6 schemas (spec section 6.1).
"""

import dump_sogo6_schema


def test_snapshot_is_up_to_date():
    expected = dump_sogo6_schema.render(dump_sogo6_schema.build_snapshot())
    current = dump_sogo6_schema.SNAPSHOT_PATH.read_text(encoding="utf-8")
    assert current == expected, "run: poetry run python scripts/migration/dump_sogo6_schema.py"


def test_snapshot_describes_types_defaults_and_choices():
    snapshot = dump_sogo6_schema.build_snapshot()
    imap_port = snapshot["blocks"]["MAIL_SETTINGS"]["fields"]["SOGO_D_IMAP_PORT"]
    assert imap_port == {"type": "int", "default": 143, "range": [1, 65535]}
    assert snapshot["blocks"]["USER_SOURCE"]["duplicable"] is True
    assert snapshot["blocks"]["USER_SOURCE"]["uid"] == "US_UID"
    assert snapshot["blocks"]["SYSTEM_SETTINGS"]["file"] == "system"
    assert snapshot["blocks"]["USER_GENERAL"]["file"] == "user"
    assert snapshot["process"]["SOGO_P_REDIS_URL"]["required"] is True
    assert snapshot["process"]["SOGO_P_DB_TYPE"]["choices"] == ["postgresql", "mysql"]

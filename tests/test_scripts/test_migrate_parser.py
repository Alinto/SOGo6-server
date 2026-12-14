"""
Stage 1 of the SOGo 5 configuration migration: the OpenStep / GNUstep plist parser, and the value helpers.
"""

import pytest

import paramsEquivalence as pe
import sogo5_config_migrate as mig


def parse(text: str):
    return mig.PlistParser(text, "test.conf").parse()


def test_parse_all_syntax_elements():
    root = parse("""
    // line comment
    {
      /* block
         comment */
      Bare = YES;
      Number = 10;
      Path = /var/spool/sogo;
      Url = imaps://imap.example.com:993;
      Quoted = "a \\"b\\" \\\\ \\n\\t\\U00e9 \\101";
      Array = (one, "two", (nested),);
      Dict = { a = 1; b = { c = d; } };
      Int = <*I12>;
      Real = <*R1.5>;
      Bool = <*BYES>;
      Date = <*D2024-01-01 10:00:00 +0000>;
      Data = <0fbd 7a>;
      "key with spaces" = x
    }
    """)
    assert root["Bare"] == "YES"
    assert root["Number"] == "10"
    assert root["Path"] == "/var/spool/sogo"
    assert root["Url"] == "imaps://imap.example.com:993"
    assert root["Quoted"] == 'a "b" \\ \n\té A'
    assert root["Array"] == ["one", "two", ["nested"]]
    assert root["Dict"] == {"a": "1", "b": {"c": "d"}}
    assert root["Int"] == 12 and root["Real"] == 1.5 and root["Bool"] is True
    assert isinstance(root["Date"], mig.PlistDate)
    assert root["Data"] == mig.PlistData(bytes.fromhex("0fbd7a"))
    assert root["key with spaces"] == "x"


def test_lines_are_kept():
    root = parse("{\n  A = 1;\n  B = {\n    C = 2;\n  };\n}")
    assert root.lines["A"] == "test.conf:2"
    assert root.lines["B"] == "test.conf:3"
    assert root["B"].lines["C"] == "test.conf:4"


def test_duplicate_key_last_wins_with_warning():
    parser = mig.PlistParser("{\n A = 1;\n A = 2;\n}", "test.conf")
    root = parser.parse()
    assert root["A"] == "2"
    assert parser.warnings == ["duplicate key 'A' at test.conf:2 and test.conf:3: the last one wins"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("{ A = 1 B = 2; }", "test.conf:1:9: expected ; or }"),
        ("{ A = (1, 2; }", "test.conf:1:12: expected , or )"),
        ("(1, 2)", "test.conf:1:1: expected { (the root must be a dictionary)"),
        ('{ A = "open; }', 'expected closing "'),
        ("{ A = 1; } extra", "expected end of file"),
        ("{ /* never closed", "expected end of comment"),
    ],
)
def test_syntax_errors_give_file_line_column(text, expected):
    with pytest.raises(mig.InputError) as exc:
        parse(text)
    assert expected in str(exc.value)


def test_syntax_error_exit_code(tmp_path, capsys):
    conf = tmp_path / "sogo.conf"
    conf.write_text("{\n  SOGoLanguage = French\n  SOGoTimeZone = UTC;\n}", encoding="utf-8")
    assert mig.main(["--config", str(conf), "--dry-run"]) == mig.EXIT_INPUT
    assert f"{conf}:3:3: expected ; or }}" in capsys.readouterr().err


def test_missing_file_exit_code(tmp_path):
    assert mig.main(["--config", str(tmp_path / "nope.conf"), "--dry-run"]) == mig.EXIT_INPUT


@pytest.mark.parametrize(
    "value, expected",
    [
        ("YES", True),
        ("yes", True),
        ("Y", True),
        ("true", True),
        ("1", True),
        ("42", True),
        (" YES", True),
        ("0", False),
        ("NO", False),
        ("", False),
        ("false", False),
        ("nope", False),
        (True, True),
        (False, False),
        (1, True),
        (0, False),
    ],
)
def test_bool_value_like_nsstring(value, expected):
    assert pe.bool_value(value) is expected


def test_int_value():
    assert pe.int_value("10") == 10
    assert pe.int_value("300.0") == 300
    assert pe.int_value(7) == 7
    assert pe.int_value("abc") is None


def test_list_value_accepts_a_single_string():
    assert pe.list_value("Mail") == ["Mail"]
    assert pe.list_value(["Mail", "Calendar"]) == ["Mail", "Calendar"]
    assert pe.list_value(None) == []
    assert pe.str_list("uid, mail") == ["uid", "mail"]


@pytest.mark.parametrize(
    "value, scheme, host, port, query",
    [
        ("imap.example.com", "", "imap.example.com", 0, {}),
        ("imap.example.com:143", "", "imap.example.com", 143, {}),
        ("imaps://imap.example.com:993", "imaps", "imap.example.com", 993, {}),
        ("imap://imap.example.com/?tls=YES", "imap", "imap.example.com", 0, {"tls": "YES"}),
        ("smtp://[::1]:25", "smtp", "::1", 25, {}),
    ],
)
def test_parse_server(value, scheme, host, port, query):
    url = pe.parse_server(value)
    assert (url.scheme, url.host, url.port, url.query) == (scheme, host, port, query)


def test_parse_server_with_credentials_and_path():
    url = pe.parse_server("mysql://sogo:p%40ss@db:3306/sogo/sogo_view")
    assert (url.user, url.password, url.host, url.port, url.path) == ("sogo", "p@ss", "db", 3306, "sogo/sogo_view")


@pytest.mark.parametrize(
    "filter_in, filter_out",
    [
        ("(description!='location')", "(description != 'location')"),
        ("(description!='location' and active=1)", "(description != 'location' AND active == 1)"),
        ("active = 1 OR kind <> 'room'", "active == 1 OR kind != 'room'"),
        ('mail="john@example.com"', "mail == 'john@example.com'"),
        ("age >= 18", "age >= 18"),
    ],
)
def test_translate_filter(filter_in, filter_out):
    assert pe.translate_filter(filter_in) == (filter_out, "")


@pytest.mark.parametrize(
    "filter_in",
    [
        "mail = '*'",
        "cn like 'j%'",
        "NOT active = 1",
        "age > 18",
        "lower(cn) = 'x'",
        "uid IN (1, 2)",
        "(active = 1",
        "age >= 'x'",
    ],
)
def test_translate_filter_refuses_what_sogo6_cannot_do(filter_in):
    translated, reason = pe.translate_filter(filter_in)
    assert translated is None and reason


@pytest.mark.parametrize(
    "sogo5, sogo6",
    [
        ("md5", "md5.hex"),
        ("plain-md5", "md5.hex"),
        ("MD5", "md5.hex"),
        ("sha", "sha.hex"),
        ("SHA256.HEX", "sha256.hex"),
        ("sha256", "sha256"),
        ("ssha512.b64", "ssha512"),
        ("cleartext", "plain"),
        ("argon2", "argon2i"),
        ("blf-crypt", "blf-crypt"),
        ("sym-aes-128-cbc", "sym-aes-128-cbc"),
        ("crypt", "crypt"),
        ("ldap-md5", "ldap-md5"),
    ],
)
def test_password_algorithms(sogo5, sogo6):
    assert pe.convert_password_algorithm(sogo5) == (sogo6, "")


@pytest.mark.parametrize("sogo5", ["md4", "crypt.hex", "whirlpool"])
def test_password_algorithms_not_supported(sogo5):
    algo, error = pe.convert_password_algorithm(sogo5)
    assert algo is None and error


def test_normalize_color():
    assert pe.normalize_color("#FF00AA") == "#ff00aa"
    assert pe.normalize_color("#0F0") == "#00ff00"
    assert pe.normalize_color("red") is None


def test_key_without_value_is_dropped():
    parser = mig.PlistParser(
        "{\n  SOGoGlobalAddressBookFirstEntries = ;\n  A = 1;\n  B = { C = ; };\n  D =\n}", "test.conf"
    )
    root = parser.parse()
    assert root == {"A": "1", "B": {}}
    assert parser.empty == [
        ("SOGoGlobalAddressBookFirstEntries", "test.conf:2"),
        ("C", "test.conf:4"),
        ("D", "test.conf:5"),
    ]

import pytest

from app.utils import constants as cs
from app.utils.strings import (
    contains_nul,
    get_domain_from_mail,
    get_invitation_filename,
    get_sieve_config_from_url,
    like_match,
    lower_addresses,
    lower_login_domain,
    parse_url_str,
    quote,
    readable_size,
    same_address,
    sogo5_identifier,
    strip_accents,
    unquote,
)

def test_get_domain_from_mail():
    with pytest.raises(TypeError):
        get_domain_from_mail(1)
    assert get_domain_from_mail("aa") is None
    assert get_domain_from_mail("aa@bb.com") == "bb.com"
    assert get_domain_from_mail("aa@bb@cc") is None

def test_lower_login_domain():
    assert lower_login_domain("Alice@EXAMPLE.org") == "Alice@example.org"
    assert lower_login_domain("Alice") == "Alice"

def test_lower_addresses():
    assert lower_addresses("Alice@Example.org", "", None, "ALICE@example.org", "a.b@Example.org") == frozenset(
        {"alice@example.org", "a.b@example.org"}
    )
    assert lower_addresses() == frozenset()

def test_same_address():
    assert same_address("John.Doe@Example.org", "john.doe@example.org") is True
    assert same_address("john@example.org", "jane@example.org") is False
    assert same_address(None, None) is False
    assert same_address("", "") is False

def test_strip_accents_diacritics():
    assert strip_accents("Réunion Joël") == "reunion joel"
    assert strip_accents("naïve garçon Crêpe") == "naive garcon crepe"

def test_strip_accents_atomic_letters():
    assert strip_accents("Søren") == "soren"
    assert strip_accents("cœur Æther") == "coeur aether"
    assert strip_accents("Straße") == "strasse"
    assert strip_accents("Łódź") == "lodz"

def test_strip_accents_leaves_non_latin_untouched():
    assert strip_accents("Привет 你好 C++ jean@x.com") == "привет 你好 c++ jean@x.com"

def test_parse_url_str():
    ret1 = parse_url_str("https://username:password@example.com:8080/path?key1=value1&key1=value2&key2=value3")
    ret1_expected = {
        'protocol': 'https',
        'hostname': 'example.com',
        'port': 8080,
        'username': 'username',
        'password': 'password',
        'params': {'key1': ['value1', 'value2'], 'key2': 'value3'}
    }
    assert ret1 == ret1_expected

    ret1 = parse_url_str("https://example.com:8080/path?key1=value1&key1=value2&key2=value3")
    ret1_expected = {
        'protocol': 'https',
        'hostname': 'example.com',
        'port': 8080,
        'username': '',
        'password': '',
        'params': {'key1': ['value1', 'value2'], 'key2': 'value3'}
    }
    assert ret1 == ret1_expected

def test_unquote():
    assert unquote('"Junk"') == "Junk"
    assert unquote("Junk") == "Junk"
    assert unquote('"') == '"'
    for value in ("My Folder", 'With "quotes"', "Back\\slash"):
        assert unquote(quote(value)) == value


@pytest.mark.parametrize(
    "value, escaped",
    [
        ("bob@example.org", "bob_A_example_D_org"),
        ("first_last@example.org", "first_U_last_A_example_D_org"),
        ("4me@example.org", "_4me_A_example_D_org"),
        ("plain", "plain"),
        ("", ""),
        (
            "a b+c#d*e:f;g,h'i\"j(k)l[m]n{o}p&q$r",
            "a_SP_b_P_c_H_d_S_e_C_f_SC_g_CO_h_SQ_i_DQ_j_LP_k_RP_l_LS_m_RS_n_LC_o_RC_p_AM_q_DS_r",
        ),
    ],
)
def test_sogo5_identifier(value, escaped):
    assert sogo5_identifier(value) == escaped


@pytest.mark.parametrize("octets, text", [(512, "512 B"), (1536, "1.5 KB"), (5 * 1024 * 1024, "5.0 MB")])
def test_readable_size(octets, text):
    assert readable_size(octets) == text


@pytest.mark.parametrize(
    "value, found",
    [
        ("a\x00b", True),
        ({"title": "a\x00"}, True),
        ({"attendees": [{"name": "x\x00"}]}, True),
        ({"a\x00": 1}, True),
        ("abc", False),
        ({"title": "abc", "n": 3, "ok": True, "x": None}, False),
        ([], False),
        (None, False),
    ],
)
def test_contains_nul(value, found):
    assert contains_nul(value) is found


@pytest.mark.parametrize("found", [True, False])
def test_contains_nul_deeply_nested(found):
    value = "a\x00" if found else "a"
    for _ in range(5000):
        value = [value]
    assert contains_nul({"x": value}) is found


@pytest.mark.parametrize("value, expected", [
    ("", {}),
    ("sieve.example.org", {"server": "sieve.example.org"}),
    ("sieve://sieve.example.org", {"server": "sieve.example.org"}),
    ("sieve://sieve.example.org:2000", {"server": "sieve.example.org", "port": 2000}),
    ("sieve://sieve.example.org:4190/?tls=YES",
     {"server": "sieve.example.org", "port": 4190, "encryption": cs.SOCKET_ENC_EXPLICIT_TLS}),
    ("sieve://sieve.example.org/?tls=no", {"server": "sieve.example.org"}),
])
def test_get_sieve_config_from_url_returns_only_given_parts(value, expected):
    # Missing port / encryption must keep the domain values (SOGO_D_SIEVE_PORT, _ENCRYPTION)
    assert get_sieve_config_from_url(value) == expected


@pytest.mark.parametrize("value, pattern, expected", [
    ("employees", "employees", True),
    ("Employees", "EMPLOYEES", True),          # case ignored
    ("employees-paris", "employees", False),   # the whole value must match
    ("bob@sales.acme.org", "*@sales.acme.org", True),
    ("bob@acme.org", "*@sales.acme.org", False),
    ("team1", "team?", True),
    ("team12", "team?", False),
    ("a.b", "a.b", True),
    ("axb", "a.b", False),                     # regex characters are literal
])
def test_like_match(value, pattern, expected):
    assert like_match(value, pattern) is expected


class TestGetInvitationFilename:
    def test_uses_event_uid(self):
        assert get_invitation_filename(b"BEGIN:VEVENT\r\nUID:e34b3139-0bc6\r\nEND:VEVENT\r\n") == "e34b3139-0bc6.ics"

    def test_keeps_email_like_uid(self):
        assert get_invitation_filename(b"UID:abc123@google.com\n") == "abc123@google.com.ics"

    def test_unfolds_long_uid(self):
        assert get_invitation_filename(b"UID:e34b\r\n 3139\r\nEND:VEVENT\r\n") == "e34b3139.ics"

    def test_ignores_other_properties_ending_in_uid(self):
        assert get_invitation_filename(b"X-UID:wrong\r\nUID:right\r\n") == "right.ics"

    def test_sanitizes_path_characters(self):
        filename = get_invitation_filename(b'UID:../../etc/pa"ss\r\n')
        assert "/" not in filename and '"' not in filename

    def test_caps_length(self):
        assert len(get_invitation_filename(b"UID:" + b"a" * 5000 + b"\r\n")) == 204

    def test_falls_back_without_uid(self):
        assert get_invitation_filename(b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n") == "invitation.ics"

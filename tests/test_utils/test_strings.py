import pytest

from app.utils.strings import (
    contains_nul,
    get_domain_from_mail,
    lower_addresses,
    lower_login_domain,
    parse_url_str,
    quote,
    readable_size,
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

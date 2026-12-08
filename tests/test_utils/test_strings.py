import pytest

from app.utils import constants as cs
from app.utils.strings import get_domain_from_mail, like_match, get_sieve_config_from_url, strip_accents, parse_url_str, quote, unquote

def test_get_domain_from_mail():
    with pytest.raises(TypeError):
        get_domain_from_mail(1)
    assert get_domain_from_mail("aa") is None
    assert get_domain_from_mail("aa@bb.com") == "bb.com"
    assert get_domain_from_mail("aa@bb@cc") is None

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

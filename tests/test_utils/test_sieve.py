"""
Tests for app.utils.sieve (admin Sieve scripts: SOGO_D_SIEVE_HEADER / _FOOTER)
"""
import pytest

from app.utils.sieve import check_sieve_syntax, get_sieve_requires, strip_sieve_requires

SPAM_HEADER = '''require ["fileinto",
         "spamtest", "relational", "comparator-i;ascii-numeric"];
# Junk mails first, before the user rules
if spamtest :value "ge" :comparator "i;ascii-numeric" "6" {
    fileinto "Junk"; /* the user rules are skipped */
    stop;
}
'''


@pytest.mark.parametrize("script", [
    SPAM_HEADER,
    'require "include";\ninclude :global "spam";',
    'require ["vacation"];\nvacation :days 7 text:\nI am away.\n"Quoted" and { braces } inside.\n.\n;',
    'if header :contains "Subject" "a \\" quote { not a brace" { keep; }',
    '# only a comment',
    '',
])
def test_check_sieve_syntax_accepts(script):
    """Any extension is accepted: only the structure is checked"""
    assert check_sieve_syntax(script) is None


@pytest.mark.parametrize("script, expected", [
    ('if header :contains "Subject" "spam { keep; }', "line 1: string is never closed"),
    ('if true {\n  keep;\n', "line 1: '{' is never closed"),
    ('if true { keep; }}', "line 1: unexpected '}'"),
    ('require ["fileinto");', "line 1: unexpected ')'"),
    ('keep;\n/* comment', "line 2: comment /* is never closed"),
    ('vacation text:\nno end\n', "line 1: text: block is never closed (a line with only '.')"),
])
def test_check_sieve_syntax_rejects(script, expected):
    assert check_sieve_syntax(script) == expected


def test_requires_on_several_lines():
    assert get_sieve_requires(SPAM_HEADER) == {"fileinto", "spamtest", "relational", "comparator-i;ascii-numeric"}
    assert get_sieve_requires('require "include";\nkeep;') == {"include"}


def test_strip_requires_on_several_lines():
    """A multi-line require must go entirely, or its tail breaks the merged script"""
    stripped = strip_sieve_requires(SPAM_HEADER)
    assert "require" not in stripped
    assert '"spamtest"' not in stripped
    assert stripped.lstrip().startswith("# Junk mails first")
    assert check_sieve_syntax(stripped) is None

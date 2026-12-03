"""
Sieve helpers usable outside the Sieve client (settings validation, merging scripts).

They work on the tokens of sievelib's lexer (RFC 5228 lexical rules: strings, comments,
"text:" blocks...). The lexer does not know commands or extensions, so an admin script may
use any extension the server supports (spamtest, include...): unlike sievelib's parser,
which rejects the extensions it does not implement.
"""
from dataclasses import dataclass

from sievelib.parser import Lexer, ParseError, Parser

# Closing token -> its opening token
_CLOSING_TO_OPENING = {
    "right_bracket": "left_bracket",
    "right_parenthesis": "left_parenthesis",
    "right_cbracket": "left_cbracket",
}
_OPENING = frozenset(_CLOSING_TO_OPENING.values())
_COMMENTS = frozenset({"hash_comment", "bracket_comment"})
# Tokens after which a new command starts
_COMMAND_BOUNDARIES = frozenset({"semicolon", "left_cbracket", "right_cbracket"})


@dataclass(frozen=True)
class _Token:
    """A lexer token, with its position in the (UTF-8) script."""
    kind: str
    value: bytes
    start: int
    line: int

    @property
    def end(self) -> int:
        """Position just after the token"""
        return self.start + len(self.value)


@dataclass(frozen=True)
class _Require:
    """A "require" command: its extensions and its position, to strip it."""
    extensions: frozenset[str]
    start: int
    end: int


def _tokenize(script: bytes) -> list[_Token]:
    """
    Split a script into tokens.

    :raises ValueError: with "line <n>: <problem>" when the script cannot be split
                        (unterminated string, comment or text: block...)
    """
    lexer = Lexer(Parser.lrules)
    tokens: list[_Token] = []
    try:
        # scan() yields before moving past the token: lexer.pos is the token start
        for kind, value in lexer.scan(script):
            tokens.append(_Token(kind, value, lexer.pos, lexer.curlineno()))
    except ParseError as e:
        raise ValueError(f"line {lexer.curlineno()}: {_explain_lexer_error(script, lexer.pos, e)}") from e
    return tokens


def _explain_lexer_error(script: bytes, pos: int, error: ParseError) -> str:
    """
    sievelib reports any literal that is never closed as an "unknown token": say which one.
    """
    rest = script[pos:]
    if rest.startswith(b'"'):
        return "string is never closed"
    if rest.startswith(b"/*"):
        return "comment /* is never closed"
    if rest.startswith(b":") and script[:pos].endswith(b"text"):
        return "text: block is never closed (a line with only '.')"
    return error.msg  # str(error) adds a "parsing error: " prefix


def check_sieve_syntax(script: str) -> str | None:
    """
    Structural check of a Sieve script, for admin scripts (SOGO_D_SIEVE_HEADER / _FOOTER).

    It finds what breaks every script once merged: unterminated strings, comments or
    "text:" blocks, unknown characters, and unbalanced { } [ ] ( ). It does NOT check commands
    or extensions: the Sieve server does it when the script is uploaded.

    :param script: the Sieve script
    :type script: str
    :return: None if no problem was found, otherwise a message with the line number
    :rtype: str | None
    """
    try:
        tokens = _tokenize(script.encode())
    except ValueError as e:
        return str(e)

    opened: list[_Token] = []
    for token in tokens:
        if token.kind in _OPENING:
            opened.append(token)
        elif token.kind in _CLOSING_TO_OPENING:
            if not opened or opened[-1].kind != _CLOSING_TO_OPENING[token.kind]:
                return f"line {token.line}: unexpected '{token.value.decode()}'"
            opened.pop()
    if opened:
        return f"line {opened[-1].line}: '{opened[-1].value.decode()}' is never closed"
    return None


def sieve_quote(value: str) -> str:
    """
    Return value as a Sieve quoted string (RFC 5228 2.4.2): backslashes then double quotes are
    escaped. Line breaks are kept as they are: a quoted string may span several lines, and
    "\\n" is not an escape sequence in Sieve.

    :param value: text to put in a script (vacation message, subject, address...)
    :type value: str
    :return: the quoted string, quotes included, e.g. "I'm at the \\"Paris\\" office"
    :rtype: str
    """
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _unquote(string_token: bytes) -> str:
    """Value of a quoted-string token: without the quotes, \\" and \\\\ unescaped (RFC 5228 2.4.2)"""
    return string_token[1:-1].decode().replace('\\"', '"').replace("\\\\", "\\")


def _find_requires(tokens: list[_Token]) -> list[_Require]:
    """
    The "require" commands of a script: a "require" identifier starting a command, its
    string(s) up to the ";". A "require" inside a string or a text: block is a single
    string token, so it is never taken for a command.
    """
    requires: list[_Require] = []
    code = [token for token in tokens if token.kind not in _COMMENTS]
    command_start = True
    i = 0
    while i < len(code):
        token = code[i]
        if command_start and token.kind == "identifier" and token.value.lower() == b"require":
            end = i
            while end < len(code) and code[end].kind != "semicolon":
                end += 1
            if end < len(code):  # a require without ";" is left to the Sieve server to report
                extensions = frozenset(_unquote(t.value) for t in code[i:end] if t.kind == "string")
                requires.append(_Require(extensions, token.start, code[end].end))
                i = end
        command_start = code[i].kind in _COMMAND_BOUNDARIES
        i += 1
    return requires


def get_sieve_requires(script: str) -> set[str]:
    """
    Return the extensions listed by the "require" commands of a script (also when written on several lines).

    :param script: the Sieve script
    :type script: str
    :return: the extension names, e.g. {"fileinto", "spamtest"}
    :rtype: set[str]
    """
    try:
        tokens = _tokenize(script.encode())
    except ValueError:
        return set()
    return {extension for require in _find_requires(tokens) for extension in require.extensions}


def strip_sieve_requires(script: str) -> str:
    """
    Remove the "require" commands of a script (also when written on several lines),
    to merge them into a single require at the top of a merged script.
    A script the lexer cannot split is returned as is (the Sieve server reports the problem).

    :param script: the Sieve script
    :type script: str
    :return: the script without its require commands
    :rtype: str
    """
    data = script.encode()
    try:
        requires = _find_requires(_tokenize(data))
    except ValueError:
        return script

    kept: list[bytes] = []
    position = 0
    for require in requires:
        kept.append(data[position:require.start])
        position = require.end
        # Also remove the rest of the require's line when it is empty
        line_end = data.find(b"\n", position)
        line_end = len(data) if line_end == -1 else line_end + 1
        if not data[position:line_end].strip():
            position = line_end
    kept.append(data[position:])
    return b"".join(kept).decode()

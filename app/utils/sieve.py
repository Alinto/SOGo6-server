"""
Sieve helpers usable outside the Sieve client (settings validation).
"""
import re

_PAIRS = {"}": "{", "]": "[", ")": "("}

# A whole "require" command: require "ext"; or require ["ext1", "ext2"]; possibly on several lines
_REQUIRE_RE = re.compile(r'^[ \t]*require\s*(\[[^\]]*\]|"[^"]*")\s*;[ \t]*\r?\n?', re.IGNORECASE | re.MULTILINE)

_TEXT_END_RE = re.compile(r"\r?\n\.(\r?\n|$)")


def _skip_literal(script: str, i: int, line: int) -> tuple[int, int] | str | None:  # pylint: disable=too-many-return-statements  # one return per literal kind
    """
    If a comment, a string or a "text:" block starts at i, skip it.

    :return: None if no literal starts at i, (index after it, line after it) when skipped,
             or an error message when it is never closed
    """
    if script[i] == "#":  # hash comment: up to the end of the line
        end = script.find("\n", i)
        return (len(script) if end == -1 else end), line
    if script.startswith("/*", i):
        end = script.find("*/", i + 2)
        if end == -1:
            return f"line {line}: comment /* is never closed"
        return end + 2, line + script.count("\n", i, end)
    if script[i] == '"':
        j = i + 1
        while j < len(script) and script[j] != '"':
            j += 2 if script[j] == "\\" else 1
        if j >= len(script):
            return f"line {line}: string is never closed"
        return j + 1, line + script.count("\n", i, j)
    if script.startswith("text:", i):  # multi-line string: ends with a line holding only "."
        match = _TEXT_END_RE.search(script, i)
        if match is None:
            return f"line {line}: text: block is never closed (a line with only '.')"
        return match.start() + 1, line + script.count("\n", i, match.start() + 1)
    return None


def check_sieve_syntax(script: str) -> str | None:
    """
    Light structural check of a Sieve script (RFC 5228 lexical rules), for admin scripts.

    It finds what breaks every script once merged: unterminated strings, multi-line "text:"
    blocks or comments, and unbalanced { } [ ] ( ). It does NOT check commands or extensions:
    an admin script may use any extension the server supports (spamtest, include...), which
    no client-side parser fully knows. The Sieve server checks the rest when the script is
    uploaded.

    :param script: the Sieve script
    :type script: str
    :return: None if no problem was found, otherwise a message with the line number
    :rtype: str | None
    """
    stack: list[tuple[str, int]] = []
    i, line = 0, 1
    while i < len(script):
        skipped = _skip_literal(script, i, line)
        if isinstance(skipped, str):
            return skipped
        if skipped is not None:
            i, line = skipped
            continue
        char = script[i]
        if char == "\n":
            line += 1
        elif char in "{[(":
            stack.append((char, line))
        elif char in "}])":
            if not stack or stack[-1][0] != _PAIRS[char]:
                return f"line {line}: unexpected '{char}'"
            stack.pop()
        i += 1

    if stack:
        opening, opening_line = stack[-1]
        return f"line {opening_line}: '{opening}' is never closed"
    return None


def get_sieve_requires(script: str) -> set[str]:
    """
    Return the extensions listed by the "require" commands of a script (also when written on several lines).

    :param script: the Sieve script
    :type script: str
    :return: the extension names, e.g. {"fileinto", "spamtest"}
    :rtype: set[str]
    """
    requires: set[str] = set()
    for match in _REQUIRE_RE.finditer(script):
        requires.update(re.findall(r'"([^"]+)"', match.group(1)))
    return requires


def strip_sieve_requires(script: str) -> str:
    """
    Remove the "require" commands of a script (also when written on several lines),
    to merge them into a single require at the top of a merged script.

    :param script: the Sieve script
    :type script: str
    :return: the script without its require commands
    :rtype: str
    """
    return _REQUIRE_RE.sub("", script)

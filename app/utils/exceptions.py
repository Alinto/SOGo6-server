"""
List of sogo server expetions

SOGo server, being an API, should never raise any exceptions. Instead, it should handles them and
give a proper response to the client's API.
"""

from app.utils.errors import E, ERROR_UNKOWN

class SogoException(Exception):
    """
    Sogo exception with the error
    """
    def __init__(self, message: str = "", error: E = ERROR_UNKOWN) -> None:
        if not message and error is not None:
            message = error.m
        super().__init__(message)
        self.error = error
        self.http_status = error.h

    def err(self) -> str:
        """
        Return the code error of this Exception
        """
        return self.error.c

class AggravatedException(SogoException):
    """
    Exception serious enough to stop all operations.

    Example: SOGo can't reach its own database, making him useless.
    Meaning: Something is wrong with process_settings or the database itself
    Remediation: An admin should check the error and the conf
    """

class RequestException(SogoException):
    """
    Exception during a request, mostly unexpected but SOGo can continue to welcome other requests

    Example: Attempting to import an event wich malformed icalender format
    Meaning: Something was wrong with the file, but sogo is still operationnal
    Remediation: An admin should check the log, the input and may report a bug on github if necessary.
    """



class BugException(SogoException):
    """
    Those exceptions should never happen, but as still here in case of bug

    Example: A function was expected a string and got an integger instead.
    Meaning: SOGo miss some robustness 
    Remediation: An admin should report those on github 
    """


class PasswordChangeException(RequestException):
    """
    Password change refused or failed

    data gives the reason to the UI: {"violations": [...]} or {"ppolicy": "..."}. Never a password.
    """
    def __init__(self, error: E, data: dict | None = None, message: str = "") -> None:
        super().__init__(message, error)
        self.data = data

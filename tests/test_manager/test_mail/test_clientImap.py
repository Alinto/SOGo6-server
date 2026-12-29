"""
Tests unitaires pour ClientImap (Manager layer).
Ces tests utilisent des mock objects pour simuler les réponses IMAP.
"""
import pytest
import imaplib
import ssl
from unittest import mock
from email.message import EmailMessage
from app.manager.mail.ClientImap import (
    ClientImap, ImapFolder,
    _convert_rights_to_imap, _convert_imap_to_rights,
    parse_uids_from_bytes,
)
from app.utils.exceptions import RequestException, BugException
from app.utils import constants as cs
from app.utils import errors as err
from app.utils.strings import encode_imap_tag
from app.utils.constants import (
    USER_CAN_VIEW_FOLDER, USER_CAN_READ_MAILS, USER_CAN_MARK_MAILS_READ,
    USER_CAN_INSERT_MAILS, USER_CAN_POST_MAILS, USER_CAN_CREATE_SUBFOLDERS,
    USER_CAN_REMOVE_FOLDER, USER_CAN_ERASE_MAILS, USER_CAN_EXPUNGE_FOLDER,
    USER_CAN_ADMINISTRATOR,
)

# ---------------------------------------------------------------------------
# Default folders_map used to instantiate ClientImap in all tests
# ---------------------------------------------------------------------------
DEFAULT_FOLDERS_MAP = {
    cs.MAIL_FOLDER_INBOX:    "INBOX",
    cs.MAIL_FOLDER_SENT:     "Sent",
    cs.MAIL_FOLDER_DRAFT:    "Drafts",
    cs.MAIL_FOLDER_JUNK:     "Junk",
    cs.MAIL_FOLDER_TRASH:    "Trash",
    cs.MAIL_FOLDER_TEMPLATE: "Templates",
}


def make_client(server="imap.example.com", port=143,
                encryption=cs.SOCKET_ENC_PLAIN,
                auth_mech="login",
                folders_map=None) -> ClientImap:
    """Helper: build a ClientImap with sensible defaults."""
    if folders_map is None:
        folders_map = DEFAULT_FOLDERS_MAP
    return ClientImap(server=server, port=port, encryption=encryption,
                      auth_mech=auth_mech, folders_map=folders_map)


def authenticated_client(fake_conn) -> ClientImap:
    """Helper: return a ClientImap that looks already connected + authenticated."""
    client = make_client()
    client.connection = fake_conn
    client.authenticated = True
    client.default_delimiter = "."
    client.default_prefix = ""
    return client


# ---------------------------------------------------------------------------
# Fake IMAP connection
# ---------------------------------------------------------------------------

class FakeIMAPConnection:
    """Minimal fake that mimics imaplib.IMAP4 responses."""

    def __init__(self):
        self.state = "AUTH"
        self.logged_in = False
        self.selected_mailbox = None
        self.folders: dict = {}
        self.debug = 0

        # Configurable responses
        self.login_should_fail = False
        self.create_should_fail = False
        self.select_response      = ("OK", [b"10"])
        self.create_response      = ("OK", [b""])
        self.delete_response      = ("OK", [b""])
        self.rename_response      = ("OK", [b""])
        self.subscribe_response   = ("OK", [b""])
        self.unsubscribe_response = ("OK", [b""])
        self.lsub_response        = ("OK", [b'(\\HasNoChildren) "." "INBOX"'])
        self.list_response        = ("OK", [b'(\\HasNoChildren) "." "INBOX"',
                                             b'(\\HasNoChildren) "." "Sent"'])
        self.expunge_response     = ("OK", [b"1", b"2"])
        self.uid_response         = ("OK", [b""])
        self.uid_search_response  = ("OK", [b""])
        self.append_response      = ("OK", [b""])
        self.getacl_response      = ("OK", [b"INBOX user1 lrswipkxtea user2 lr"])
        self.myrights_response    = ("OK", [b"INBOX lrswipkxtea"])
        self.setacl_response      = ("OK", [b""])
        self.deleteacl_response   = ("OK", [b""])
        self.status_response      = ("OK", [b"INBOX (MESSAGES 10 UNSEEN 2)"])
        self.namespace_response   = ("OK", [b'(("" ".")) NIL NIL'])
        self.flags_response       = ("OK", [b'(\\Answered \\Flagged \\Deleted \\Seen \\Draft)'])
        self.fetch_response       = (
            "OK",
            [
                (b"1 (UID 100 FLAGS (\\Seen) BODY[] {20}", b"Subject: Test\r\n\r\nBody"),
                b")",
            ],
        )

    # --- auth ---
    def login(self, username, password):
        if self.login_should_fail:
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials")
        self.logged_in = True
        return ("OK", [b"Logged in"])

    def logout(self):
        self.logged_in = False
        return ("OK", [b"Bye"])

    def authenticate(self, mech, authobj):
        if self.login_should_fail:
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials")
        self.logged_in = True
        return ("OK", [b"Authenticated"])

    def namespace(self):
        return self.namespace_response

    def response(self, name):
        if name == "CAPABILITY":
            return ("OK", [b"IMAP4rev1 LIST-EXTENDED LIST-STATUS ACL"])
        if name == "FLAGS":
            return self.flags_response
        return ("OK", [None])

    # --- folders ---
    def select(self, mailbox="INBOX", readonly=False):
        self.selected_mailbox = mailbox
        return self.select_response

    def create(self, folder_name):
        if self.create_should_fail:
            return ("NO", [b"Folder already exists"])
        self.folders[folder_name] = True
        return self.create_response

    def delete(self, folder_name):
        self.folders.pop(folder_name, None)
        return self.delete_response

    def rename(self, old_name, new_name):
        if old_name in self.folders:
            self.folders.pop(old_name)
            self.folders[new_name] = True
        return self.rename_response

    def subscribe(self, folder_name):
        return self.subscribe_response

    def unsubscribe(self, folder_name):
        return self.unsubscribe_response

    def lsub(self, ref, pattern):
        return self.lsub_response

    def list(self, ref='""', pattern="*"):
        return self.list_response

    def status(self, folder_name, items):
        return self.status_response

    def xatom(self, *args):
        return ("OK", [b""])

    # --- mails ---
    def append(self, mailbox, flags, date_time, message):
        return self.append_response

    def expunge(self):
        return self.expunge_response

    def uid(self, command, *args):
        if command == 'SEARCH':
            return self.uid_search_response
        return self.uid_response

    def fetch(self, message_set, parts):
        return self.fetch_response

    # --- ACL ---
    def getacl(self, folder_name):
        return self.getacl_response

    def myrights(self, folder_name):
        return self.myrights_response

    def setacl(self, folder_name, identifier, rights):
        return self.setacl_response

    def deleteacl(self, folder_name, identifier):
        return self.deleteacl_response


# ===========================================================================
# Tests: rights conversion helpers
# ===========================================================================

class TestConvertRightsToImap:
    def test_all_rights_set(self):
        rights = {
            USER_CAN_VIEW_FOLDER: 1,
            USER_CAN_READ_MAILS: 1,
            USER_CAN_MARK_MAILS_READ: 1,
            USER_CAN_INSERT_MAILS: 1,
            USER_CAN_POST_MAILS: 1,
            USER_CAN_CREATE_SUBFOLDERS: 1,
            USER_CAN_REMOVE_FOLDER: 1,
            USER_CAN_ERASE_MAILS: 1,
            USER_CAN_EXPUNGE_FOLDER: 1,
            USER_CAN_ADMINISTRATOR: 1,
        }
        result = _convert_rights_to_imap(rights)
        for ch in ("l", "r", "s", "w", "i", "p", "k", "x", "t", "e", "a"):
            assert ch in result, f"Expected '{ch}' in '{result}'"

    def test_empty_dict_returns_empty_string(self):
        assert _convert_rights_to_imap({}) == ""

    def test_no_duplicates_for_w(self):
        # USER_CAN_MARK_MAILS_READ and USER_CAN_WRITE_EMAILS both map to 'w'
        rights = {USER_CAN_MARK_MAILS_READ: 1, cs.USER_CAN_WRITE_EMAILS: 1}
        result = _convert_rights_to_imap(rights)
        assert result.count("w") == 1

    def test_view_folder_produces_l_and_r(self):
        result = _convert_rights_to_imap({USER_CAN_VIEW_FOLDER: 1})
        assert "l" in result
        assert "r" in result

    def test_falsy_rights_not_included(self):
        rights = {USER_CAN_VIEW_FOLDER: 0, USER_CAN_READ_MAILS: 1}
        result = _convert_rights_to_imap(rights)
        assert "l" not in result
        assert "r" not in result
        assert "s" in result


class TestConvertImapToRights:
    def test_full_string(self):
        result = _convert_imap_to_rights("lrswipkxtea")
        assert result[USER_CAN_VIEW_FOLDER] == 1
        assert result[USER_CAN_READ_MAILS] == 1
        assert result[USER_CAN_MARK_MAILS_READ] == 1
        assert result[USER_CAN_INSERT_MAILS] == 1
        assert result[USER_CAN_POST_MAILS] == 1
        assert result[USER_CAN_CREATE_SUBFOLDERS] == 1
        assert result[USER_CAN_REMOVE_FOLDER] == 1
        assert result[USER_CAN_ERASE_MAILS] == 1
        assert result[USER_CAN_EXPUNGE_FOLDER] == 1
        assert result[USER_CAN_ADMINISTRATOR] == 1

    def test_empty_string_all_zeros(self):
        result = _convert_imap_to_rights("")
        for value in result.values():
            assert value == 0

    def test_view_folder_requires_both_l_and_r(self):
        # 'l' alone maps USER_CAN_VIEW_FOLDER via IMAP_TO_SOGO loop, so returns 1
        assert _convert_imap_to_rights("l")[USER_CAN_VIEW_FOLDER] == 1
        # 'r' alone similarly returns 1
        assert _convert_imap_to_rights("r")[USER_CAN_VIEW_FOLDER] == 1
        assert _convert_imap_to_rights("lr")[USER_CAN_VIEW_FOLDER] == 1

    def test_obsolete_d_expands_to_xte(self):
        result = _convert_imap_to_rights("d")
        assert result[USER_CAN_REMOVE_FOLDER] == 1
        assert result[USER_CAN_ERASE_MAILS] == 1
        assert result[USER_CAN_EXPUNGE_FOLDER] == 1

    def test_obsolete_c_maps_to_create_subfolders(self):
        result = _convert_imap_to_rights("c")
        assert result[USER_CAN_CREATE_SUBFOLDERS] == 1

    def test_unknown_char_raises_bug_exception(self):
        with pytest.raises(BugException):
            _convert_imap_to_rights("z")


# ===========================================================================
# Tests: parse_uids_from_bytes
# ===========================================================================

class TestParseUidsFromBytes:
    def test_single_uid(self):
        assert list(parse_uids_from_bytes(b"42")) == ["42"]

    def test_multiple_uids(self):
        assert list(parse_uids_from_bytes(b"1 2 3 4 5")) == ["1", "2", "3", "4", "5"]

    def test_trailing_space(self):
        assert list(parse_uids_from_bytes(b"10 20 ")) == ["10", "20"]

    def test_empty_bytes(self):
        assert list(parse_uids_from_bytes(b"")) == []


# ===========================================================================
# Tests: ImapFolder
# ===========================================================================

class TestImapFolder:
    def test_init_from_list_response_simple(self):
        folder = ImapFolder()
        folder.init_from_list_response('(\\HasNoChildren) "." INBOX', {})
        assert folder.name == "INBOX"
        assert folder.path == "INBOX"
        assert folder.parent == ""
        assert folder.delimiter == "."
        assert folder.has_subfolder is False

    def test_init_from_list_response_with_parent(self):
        folder = ImapFolder()
        folder.init_from_list_response('(\\HasNoChildren) "." INBOX.SubFolder', {})
        assert folder.name == "SubFolder"
        assert folder.path == "INBOX.SubFolder"
        assert folder.parent == "INBOX"

    def test_init_from_list_response_quoted_name(self):
        folder = ImapFolder()
        folder.init_from_list_response('(\\HasNoChildren) "." "Sent Items"', {})
        assert folder.path == "Sent Items"

    def test_init_from_list_response_subscribed_flag(self):
        folder = ImapFolder()
        folder.init_from_list_response('(\\Subscribed \\HasNoChildren) "." INBOX', {})
        assert folder.is_subscribed is True

    def test_init_from_list_response_type_from_map(self):
        folder = ImapFolder()
        folder_map = {"INBOX": cs.MAIL_FOLDER_INBOX}
        folder.init_from_list_response('(\\HasNoChildren) "." INBOX', folder_map)
        assert folder.type == cs.MAIL_FOLDER_INBOX

    def test_init_from_list_extended_response(self):
        folder = ImapFolder()
        folder.init_from_list_extended_response(
            '(\\HasNoChildren) "." INBOX',
            "INBOX (MESSAGES 25 UNSEEN 12)",
            {}
        )
        assert folder.nb_mails == 25
        assert folder.nb_unseen == 12

    def test_repr_contains_name(self):
        folder = ImapFolder()
        assert "name" in repr(folder)


# ===========================================================================
# Tests: ClientImap.__init__
# ===========================================================================

class TestClientImapInit:
    def test_init_sets_all_attributes(self):
        client = make_client()
        assert client.server == "imap.example.com"
        assert client.port == 143
        assert client.encryption == cs.SOCKET_ENC_PLAIN
        assert client.auth_mech == "login"
        assert client.connection is None
        assert client.authenticated is False
        assert client.connected is False

    def test_init_builds_reverse_folders_map(self):
        client = make_client()
        assert client.folders_map_name_to_type["INBOX"] == cs.MAIL_FOLDER_INBOX
        assert client.folders_map_name_to_type["Trash"] == cs.MAIL_FOLDER_TRASH

    def test_init_raises_if_duplicate_folder_names(self):
        bad_map = {
            cs.MAIL_FOLDER_INBOX: "INBOX",
            cs.MAIL_FOLDER_SENT:  "INBOX",  # duplicate name
        }
        with pytest.raises(BugException):
            ClientImap(server="s", port=143, encryption=cs.SOCKET_ENC_PLAIN,
                       auth_mech="login", folders_map=bad_map)


# ===========================================================================
# Tests: connect
# ===========================================================================

class TestConnect:
    def test_connect_plain(self):
        client = make_client(encryption=cs.SOCKET_ENC_PLAIN)
        mock_imap4 = mock.MagicMock()
        mock_imap4.error = imaplib.IMAP4.error
        with mock.patch("app.manager.mail.ClientImap.imaplib.IMAP4", mock_imap4):
            client.connect()
        assert client.connected is True

    def test_connect_implicit_tls(self):
        client = make_client(encryption=cs.SOCKET_ENC_IMPLICIT_TLS)
        mock_imap4_ssl = mock.MagicMock()
        mock_imap4_ssl.error = imaplib.IMAP4.error
        with mock.patch("app.manager.mail.ClientImap.imaplib.IMAP4_SSL", mock_imap4_ssl):
            client.connect()
        assert client.connected is True

    def test_connect_implicit_tls_verifies_by_default(self):
        """Default check_cert is trusted: IMAP4_SSL gets a context that checks cert and hostname"""
        client = make_client(encryption=cs.SOCKET_ENC_IMPLICIT_TLS)
        mock_imap4_ssl = mock.MagicMock()
        with mock.patch("app.manager.mail.ClientImap.imaplib.IMAP4_SSL", mock_imap4_ssl):
            client.connect()
        context = mock_imap4_ssl.call_args.kwargs["ssl_context"]
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True

    def test_connect_explicit_tls_check_cert_none(self):
        """check_cert none: STARTTLS gets a context that does not verify"""
        client = ClientImap(server="imap.example.com", port=143, encryption=cs.SOCKET_ENC_EXPLICIT_TLS,
                            auth_mech="login", folders_map=DEFAULT_FOLDERS_MAP, check_cert=cs.CERT_NONE)
        mock_imap4 = mock.MagicMock()
        with mock.patch("app.manager.mail.ClientImap.imaplib.IMAP4", mock_imap4):
            client.connect()
        context = mock_imap4.return_value.starttls.call_args.kwargs["ssl_context"]
        assert context.verify_mode == ssl.CERT_NONE
        assert context.check_hostname is False

    def test_connect_failure_raises_request_exception(self):
        from socket import gaierror
        client = make_client()
        mock_imap4 = mock.MagicMock(side_effect=gaierror("Name or service not known"))
        mock_imap4.error = imaplib.IMAP4.error
        with mock.patch("app.manager.mail.ClientImap.imaplib.IMAP4", mock_imap4):
            with pytest.raises(RequestException):
                client.connect()

    def test_connect_unknown_encryption_raises_bug_exception(self):
        client = make_client(encryption="UNKNOWN")
        with pytest.raises(BugException):
            client.connect()


# ===========================================================================
# Tests: login
# ===========================================================================

class TestLogin:
    def test_login_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.state = "NONAUTH"
        client = make_client()
        client.connection = fake_conn

        with mock.patch.object(client, "namespace"):
            client.login("user@example.com", "password")

        assert fake_conn.logged_in is True
        assert client.authenticated is True

    @pytest.mark.parametrize("auth_mech", ["LOGIN", "Login"])
    def test_login_auth_mech_case_insensitive(self, auth_mech):
        """A domain override can be stored with any case: LOGIN still uses the LOGIN command"""
        fake_conn = FakeIMAPConnection()
        fake_conn.state = "NONAUTH"
        client = make_client(auth_mech=auth_mech)
        client.connection = fake_conn

        with mock.patch.object(client, "namespace"):
            client.login("user@example.com", "password")

        assert client.auth_mech == "login"
        assert fake_conn.logged_in is True

    @pytest.mark.parametrize("password, mech", [("password", None), ("mot de passé", "PLAIN")])
    def test_login_non_ascii_password(self, password, mech):
        """The LOGIN command only takes ASCII: AUTHENTICATE PLAIN is used for the other passwords"""
        fake_conn = FakeIMAPConnection()
        fake_conn.state = "NONAUTH"
        client = make_client()
        client.connection = fake_conn

        with mock.patch.object(client, "namespace"), \
             mock.patch.object(fake_conn, "authenticate", wraps=fake_conn.authenticate) as authenticate:
            client.login("user@example.com", password)

        if mech is None:
            authenticate.assert_not_called()
        else:
            sent_mech, response = authenticate.call_args.args
            assert (sent_mech, response(b"")) == (mech, f"user@example.com\0user@example.com\0{password}")
        assert fake_conn.logged_in is True

    def test_login_reads_capabilities_from_login_response(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.state = "NONAUTH"
        client = make_client()
        client.connection = fake_conn

        with mock.patch.object(client, "namespace"):
            client.login("user@example.com", "password")

        assert client.capabilities == {"IMAP4rev1", "LIST-EXTENDED", "LIST-STATUS", "ACL"}
        assert client.supports_move is False

    def test_login_python_3_14_capabilities_workaround_gives_a_set(self):
        """CAPABILITY missing from response() but present in the login data (python 3.14.7 issue)."""
        fake_conn = FakeIMAPConnection()
        fake_conn.state = "NONAUTH"
        fake_conn.login = lambda u, p: ("OK", [b"[CAPABILITY IMAP4rev1 MOVE ACL] Logged in"])
        fake_conn.response = lambda name: ("OK", [None])
        client = make_client()
        client.connection = fake_conn

        with mock.patch.object(client, "namespace"):
            client.login("user@example.com", "password")

        assert client.capabilities == {"IMAP4rev1", "MOVE", "ACL"}
        assert client.supports_move is True

    def test_login_asks_capabilities_when_not_sent_with_login(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.state = "NONAUTH"
        fake_conn.response = lambda name: ("OK", [None])
        fake_conn.capability = lambda: ("OK", [b"IMAP4rev1 MOVE"])
        client = make_client()
        client.connection = fake_conn

        with mock.patch.object(client, "namespace"):
            client.login("user@example.com", "password")

        assert client.supports_move is True

    def test_login_invalid_credentials_raises(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.state = "NONAUTH"
        fake_conn.login_should_fail = True
        client = make_client()
        client.connection = fake_conn

        with pytest.raises((RequestException, BugException)):
            client.login("user@example.com", "wrong")

    def test_login_already_authenticated_marks_flag(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.state = "AUTH"  # already past NONAUTH
        client = make_client()
        client.connection = fake_conn

        client.login("user", "pass")
        assert client.authenticated is True

    def test_login_no_connection_raises_bug_exception(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.login("user", "pass")


# ===========================================================================
# Tests: logout
# ===========================================================================

class TestLogout:
    def test_logout_success(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)

        client.logout()
        assert fake_conn.logged_in is False
        assert client.authenticated is False
        assert client.connected is False

    def test_logout_no_connection_does_nothing(self):
        client = make_client()
        client.connection = None
        client.logout()  # must not raise


# ===========================================================================
# Tests: select_mailbox
# ===========================================================================

class TestSelectMailbox:
    def test_select_success_returns_count(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"42"])
        client = authenticated_client(fake_conn)

        count = client.select_mailbox("INBOX")
        assert count == 42

    def test_select_not_authenticated_raises_bug_exception(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.select_mailbox("INBOX")

    def test_select_non_ascii_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.select_mailbox("INBØX")

    def test_select_special_folder_creates_and_retries_for_write(self):
        """Selecting a missing special folder (Drafts) to write into it creates it then selects it again."""
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        select_responses = iter([
            ("NO", [b"[NONEXISTENT] Mailbox doesn't exist: Drafts"]),
            ("OK", [b"0"]),
        ])
        with mock.patch.object(fake_conn, "select", side_effect=lambda *a, **k: next(select_responses)):
            count = client.select_mailbox("Drafts", create_if_special=True)
        assert count == 0
        assert '"Drafts"' in fake_conn.folders

    def test_select_special_folder_not_created_for_read(self):
        """Selecting a missing special folder (Junk) without write intent raises and does not create it."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("NO", [b"[NONEXISTENT] Mailbox doesn't exist: Junk"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException) as exc_info:
            client.select_mailbox("Junk")
        assert exc_info.value.error is err.ERROR_FOLDER_NAME_NOT_FOUND
        assert fake_conn.folders == {}

    def test_select_normal_folder_does_not_create(self):
        """Selecting a missing NORMAL folder raises and does not create it."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("NO", [b"Mailbox doesn't exist: NoSuchFolder"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException) as exc_info:
            client.select_mailbox("NoSuchFolder", create_if_special=True)
        assert exc_info.value.error is err.ERROR_FOLDER_NAME_NOT_FOUND
        assert fake_conn.folders == {}


def test_logout_success():
    """Test successful logout."""
    fake_conn = FakeIMAPConnection()
    client = authenticated_client(fake_conn)

    client.logout()
    assert fake_conn.logged_in is False


# ========== Tests for mailbox operations ==========

def test_select_mailbox_success():
    """Test selecting a mailbox."""
    fake_conn = FakeIMAPConnection()
    fake_conn.select_response = ('OK', [b'42'])
    client = authenticated_client(fake_conn)

    count = client.select_mailbox('INBOX')
    assert count == 42
    assert fake_conn.selected_mailbox == '"INBOX"'


def test_select_mailbox_not_connected():
    """Test selecting mailbox when not connected."""
    client = make_client()
    client.connection = None

    with pytest.raises(BugException):
        client.select_mailbox('INBOX')


def test_create_folder_success():
    """Test creating a folder."""
    fake_conn = FakeIMAPConnection()
    client = authenticated_client(fake_conn)

    client.create_folder('TestFolder')
    assert '"TestFolder"' in fake_conn.folders


def test_create_folder_failure():
    """Test folder creation failure."""
    fake_conn = FakeIMAPConnection()
    fake_conn.create_should_fail = True
    client = authenticated_client(fake_conn)

    with pytest.raises(RequestException):
        client.create_folder('ExistingFolder')


def test_delete_folder_success():
    """Test deleting a folder (non-trash folders are moved/renamed to Trash)."""
    fake_conn = FakeIMAPConnection()
    # The implementation quotes folder paths before calling rename,
    # so the key stored in fake_conn.folders must be the quoted form
    fake_conn.folders = {'"TestFolder"': True}
    fake_conn.list_response = ('OK', [])  # no children to iterate
    client = authenticated_client(fake_conn)

    client.delete_folder('TestFolder')
    # Folder was renamed into Trash, not directly deleted
    assert '"TestFolder"' not in fake_conn.folders


def test_list_mailboxes_success():
    """Test listing mailboxes."""
    fake_conn = FakeIMAPConnection()
    client = authenticated_client(fake_conn)

    result = list(client._imap_list_folders())
    assert len(result) >= 1


# ========== Tests for mail operations ==========

def test_uid_copy_success():
    """Test copying a mail by UID."""
    fake_conn = FakeIMAPConnection()
    fake_conn.uid_response = ('OK', [b''])
    client = authenticated_client(fake_conn)

    client.uid_copy(100, 'Trash')
    # No exception means success


def test_uid_copy_with_invalid_uid():
    """Test copying mail with a non-ASCII destination raises RequestException."""
    fake_conn = FakeIMAPConnection()
    client = authenticated_client(fake_conn)

    with pytest.raises(RequestException):
        client.uid_copy("100", "Trøsh")


def test_uid_store_flags_success():
    """Test storing flags on a mail."""
    fake_conn = FakeIMAPConnection()
    fake_conn.uid_response = ('OK', [b''])
    client = authenticated_client(fake_conn)

    client.uid_store_flags(100, ['\\Seen', '\\Deleted'])
    # No exception means success


def test_fetch_mails_success():
    """Test fetching mails from a mailbox."""
    fake_conn = FakeIMAPConnection()
    fake_conn.select_response = ('OK', [b'10'])
    fake_conn.uid_search_response = ('OK', [b'100 101'])
    fake_conn.uid_response = ('OK', [
        (b'1 (UID 100 FLAGS (\\Seen))', b'Subject: Test\r\n\r\nBody'),
        (b'2 (UID 101 FLAGS ())', b'Subject: Test2\r\n\r\nBody2')
    ])
    client = authenticated_client(fake_conn)

    results = list(client.fetch_all_mails_with_content('INBOX', number_of_mails=2, offset=0))
    # First yielded item is the total count dict
    assert results[0] == {"nb_mails": 2}


def test_fetch_mail_success():
    """Test fetching a single mail by UID."""
    fake_conn = FakeIMAPConnection()
    fake_conn.select_response = ('OK', [b'10'])
    fake_conn.uid_response = ('OK', [(b'1 (UID 100)', b'Subject: Test\r\n\r\nBody')])
    client = authenticated_client(fake_conn)

    mail = client.fetch_mail('INBOX', '100')
    assert mail is not None


def test_delete_mail_by_uid_success():
    """Test deleting a mail by UID."""
    fake_conn = FakeIMAPConnection()
    fake_conn.select_response = ('OK', [b'10'])
    fake_conn.uid_response = ('OK', [b''])
    client = authenticated_client(fake_conn)

    client.delete_mails_by_uid('INBOX', '100')
    # No exception means success


def test_expunge_folder_success():
    """Test expunging a folder."""
    fake_conn = FakeIMAPConnection()
    fake_conn.select_response = ('OK', [b'10'])
    fake_conn.expunge_response = ('OK', [b'1', b'2', b'3'])
    fake_conn.list_response = ('OK', [])  # no children
    client = authenticated_client(fake_conn)

    count = client.expunge_folder('INBOX')
    assert count == 3


# ========== Tests for ACL operations ==========

def test_get_acl_success():
    """Test getting ACL for a folder."""
    fake_conn = FakeIMAPConnection()
    fake_conn.getacl_response = ('OK', [b'INBOX user1 lrswipkxtea user2 lr'])
    client = authenticated_client(fake_conn)

    acl_list = list(client.get_acl('INBOX'))
    assert len(acl_list) == 2
    assert acl_list[0][0] == 'user1'
    assert acl_list[1][0] == 'user2'


def test_set_acl_success():
    """Test setting ACL for a folder."""
    fake_conn = FakeIMAPConnection()
    fake_conn.setacl_response = ('OK', [b''])
    client = authenticated_client(fake_conn)

    rights = {USER_CAN_VIEW_FOLDER: 1, USER_CAN_READ_MAILS: 1}
    client.set_acl('INBOX', 'user@example.com', rights)
    # No exception means success


def test_delete_acl_success():
    """Test deleting ACL for a folder."""
    fake_conn = FakeIMAPConnection()
    fake_conn.deleteacl_response = ('OK', [b''])
    client = authenticated_client(fake_conn)

    client.delete_acl('INBOX', 'user@example.com')
    # No exception means success


# ========== Tests for folder details ==========

def test_get_one_folder_success():
    """Test getting folder details."""
    fake_conn = FakeIMAPConnection()
    fake_conn.list_response = ('OK', [b'(\\HasNoChildren) "." "INBOX"'])
    client = authenticated_client(fake_conn)

    details = client.get_one_folder('INBOX')
    assert details['name'] == 'INBOX'
    assert details['path'] == 'INBOX'


def test_rename_folder_success():
    """Test renaming a folder."""
    fake_conn = FakeIMAPConnection()
    client = authenticated_client(fake_conn)

    client.rename_folder('OldName', 'NewName')
    # No exception means success


def test_subscribe_folder_success():
    """Test subscribing to a folder."""
    fake_conn = FakeIMAPConnection()
    client = authenticated_client(fake_conn)

    client.subscribe_folder('INBOX')
    # No exception means success


def test_unsubscribe_folder_success():
    """Test unsubscribing from a folder."""
    fake_conn = FakeIMAPConnection()
    client = authenticated_client(fake_conn)

    client.unsubscribe_folder('INBOX')
    # No exception means success


def test_purge_folder_success():
    """Test purging a folder."""
    fake_conn = FakeIMAPConnection()
    fake_conn.select_response = ('OK', [b'10'])
    fake_conn.uid_response = ('OK', [b'1 2 3'])
    fake_conn.list_response = ('OK', [])  # no children
    client = authenticated_client(fake_conn)

    # Mock get_mail_uids_before_date to return some UIDs
    with mock.patch.object(client, 'get_mail_uids_before_date', return_value=iter(['1', '2', '3'])):
        with mock.patch.object(client, 'uid_store_flags', return_value=3):
            count = client.purge_folder('INBOX')
            assert count == 3


# ===========================================================================
# Tests: purge_folder
# ===========================================================================

class TestPurgeFolder:
    def test_purge_folder_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"10"])
        fake_conn.list_response   = ("OK", [])  # no children
        client = authenticated_client(fake_conn)

        with mock.patch.object(client, "get_mail_uids_before_date", return_value=iter(["1", "2", "3"])):
            with mock.patch.object(client, "uid_store_flags", return_value=3):
                count = client.purge_folder("INBOX")
        assert count == 3

    def test_purge_folder_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.purge_folder("INBOX")


# ===========================================================================
# Tests: ACL
# ===========================================================================

class TestAcl:
    def test_get_acl_yields_pairs(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.getacl_response = ("OK", [b"INBOX user1 lrswipkxtea user2 lr"])
        client = authenticated_client(fake_conn)

        acl_list = list(client.get_acl("INBOX"))
        assert len(acl_list) == 2
        assert acl_list[0][0] == "user1"
        assert acl_list[1][0] == "user2"
        # user1 has full rights
        assert acl_list[0][1][USER_CAN_VIEW_FOLDER] == 1
        # user2 only has lr → view folder, no read mails
        assert acl_list[1][1][USER_CAN_VIEW_FOLDER] == 1
        assert acl_list[1][1][USER_CAN_READ_MAILS] == 0

    def test_get_acl_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            list(client.get_acl("INBOX"))

    def test_get_acl_failure_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.getacl_response = ("NO", [b"Mailbox doesn't exist"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            list(client.get_acl("Ghost"))

    def test_set_acl_success(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        client.set_acl("INBOX", "user@example.com", {USER_CAN_VIEW_FOLDER: 1, USER_CAN_READ_MAILS: 1})

    def test_set_acl_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.set_acl("INBOX", "user", {})

    def test_delete_acl_success(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        client.delete_acl("INBOX", "user@example.com")

    def test_delete_acl_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.delete_acl("INBOX", "user")

    def test_get_acl_raw_yields_raw_pairs(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.getacl_response = ("OK", [b"INBOX user1 lrswipkxtea user2 lr"])
        client = authenticated_client(fake_conn)

        acl_list = list(client.get_acl_raw("INBOX"))
        assert acl_list == [("user1", "lrswipkxtea"), ("user2", "lr")]

    @pytest.mark.parametrize("raw, expected", [
        (b'"Mes projets" bob@x.org lr anyone l', [("bob@x.org", "lr"), ("anyone", "l")]),
        (b'"a \\"b\\" c" bob@x.org lr', [("bob@x.org", "lr")]),
        (b'INBOX "bob smith" "" anyone l', [("bob smith", ""), ("anyone", "l")]),
        (b'INBOX', []),
    ])
    def test_get_acl_raw_quoted_names(self, raw, expected):
        fake_conn = FakeIMAPConnection()
        fake_conn.getacl_response = ("OK", [raw])
        client = authenticated_client(fake_conn)
        assert list(client.get_acl_raw("folder")) == expected
        assert [identifier for identifier, _ in client.get_acl("folder")] == [identifier for identifier, _ in expected]

    def test_get_folder_owner(self):
        client = authenticated_client(FakeIMAPConnection())
        client.other_users = [("shared/", "/")]
        assert client.get_folder_owner("shared/bob@x.org/Projects/2026") == "bob@x.org"
        assert client.get_folder_owner("shared/bob@x.org") == "bob@x.org"
        assert client.get_folder_owner("INBOX") is None

    def test_get_acl_raw_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            list(client.get_acl_raw("INBOX"))

    def test_get_acl_raw_failure_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.getacl_response = ("NO", [b"Mailbox doesn't exist"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            list(client.get_acl_raw("Ghost"))

    def test_get_my_rights_raw_returns_rights(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.myrights_response = ("OK", [b'"shared/user1/My folder" lr'])
        client = authenticated_client(fake_conn)
        assert client.get_my_rights_raw("shared/user1/My folder") == "lr"

    def test_get_my_rights_raw_for_folders_one_request_per_distinct_folder(self):
        fake_conn = FakeIMAPConnection()
        calls = []
        fake_conn.myrights = lambda mb: calls.append(mb) or ("OK", [f"{mb} lr".encode()])
        client = authenticated_client(fake_conn)
        client.capabilities = {"IMAP4rev1", "ACL"}
        rights = client.get_my_rights_raw_for_folders(["INBOX", "shared/user2@example.org", "INBOX"])
        assert rights == {"INBOX": "lr", "shared/user2@example.org": "lr"}
        assert calls == ['"INBOX"', '"shared/user2@example.org"']

    def test_get_my_rights_raw_for_folders_failure_gives_no_rights(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.myrights_response = ("NO", [b"Permission denied"])
        client = authenticated_client(fake_conn)
        client.capabilities = {"IMAP4rev1", "ACL"}
        assert client.get_my_rights_raw_for_folders(["INBOX"]) == {"INBOX": ""}

    def test_get_my_rights_raw_for_folders_no_acl_capability_gives_all_rights(self):
        client = authenticated_client(FakeIMAPConnection())
        client.capabilities = {"IMAP4rev1"}
        assert client.get_my_rights_raw_for_folders(["INBOX"]) == {"INBOX": "lrswipkxtea"}

    def test_get_my_rights_raw_for_folders_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.get_my_rights_raw_for_folders(["INBOX"])

    def test_get_my_rights_raw_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.get_my_rights_raw("INBOX")

    def test_get_my_rights_raw_failure_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.myrights_response = ("NO", [b"Mailbox doesn't exist"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.get_my_rights_raw("Ghost")

    def test_set_acl_raw_success(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        client.set_acl_raw("INBOX", "anyone", "lr")

    def test_set_acl_raw_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.set_acl_raw("INBOX", "user", "lr")

    def test_set_acl_raw_failure_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.setacl_response = ("NO", [b"Mailbox doesn't exist"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.set_acl_raw("Ghost", "user", "lr")


# ===========================================================================
# Tests: uid_copy
# ===========================================================================

class TestUidCopy:
    def test_uid_copy_string_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("OK", [b""])
        client = authenticated_client(fake_conn)
        client.uid_copy("100", "Trash")

    def test_uid_copy_with_list(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("OK", [b""])
        client = authenticated_client(fake_conn)
        client.uid_copy(["100", "101"], "Trash")

    def test_uid_copy_dest_not_ascii_raises(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.uid_copy("100", "Trøsh")

    def test_uid_copy_dest_not_exist_raises(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("NO", [b"[TRYCREATE] No such mailbox"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.uid_copy("100", "NoSuchFolder")

    def test_uid_copy_special_folder_creates_and_retries(self):
        """Test that uid_copy creates a special folder (SENT) if it doesn't exist and retries."""
        fake_conn = FakeIMAPConnection()
        # First call to uid_copy fails with TRYCREATE, second succeeds
        fake_conn.uid_response = ("NO", [b"[TRYCREATE] No such mailbox"])
        client = authenticated_client(fake_conn)

        # Mock _imap_create_folder to track calls and change uid_response for the retry
        with mock.patch.object(client, "_imap_create_folder") as mock_create:
            # Setup: first uid call fails, second succeeds
            uid_responses = [
                ("NO", [b"[TRYCREATE] No such mailbox"]),
                ("OK", [b""])
            ]
            call_count = 0
            def uid_response_side_effect(*args, **kwargs):
                nonlocal call_count
                result = uid_responses[call_count % len(uid_responses)]
                call_count += 1
                return result

            with mock.patch.object(fake_conn, "uid", side_effect=uid_response_side_effect):
                # "Sent" is a MAIL_FOLDER_SENT which is special, not NORMAL
                client.uid_copy("100", "Sent")
                mock_create.assert_called_once()

    def test_uid_copy_quoted_special_folder_creates_and_retries(self):
        """A quoted special destination (as given by copy_mail_to_mailbox) is created too."""
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        uid_responses = iter([
            ("NO", [b"[TRYCREATE] Mailbox doesn't exist: Junk"]),
            ("OK", [b""]),
        ])
        with mock.patch.object(fake_conn, "uid", side_effect=lambda *a, **k: next(uid_responses)):
            client.uid_copy("100", '"Junk"')
        assert '"Junk"' in fake_conn.folders

    def test_uid_copy_normal_folder_does_not_create(self):
        """Test that uid_copy does NOT create a NORMAL folder if it doesn't exist."""
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("NO", [b"[TRYCREATE] No such mailbox"])
        client = authenticated_client(fake_conn)
        # "NoSuchFolder" is not in folders_map, so it will be NORMAL type
        with pytest.raises(RequestException):
            client.uid_copy("100", "NoSuchFolder")

    def test_uid_copy_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.uid_copy("100", "Trash")

    def test_uid_copy_with_list_sends_single_joined_command(self):
        """Test that copying a list of UIDs sends a single IMAP UID COPY command
        with a comma-joined UID set, instead of one command per mail."""
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("OK", [b""])
        client = authenticated_client(fake_conn)

        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid:
            client.uid_copy(["100", "101", "102"], "Trash")
            mock_uid.assert_called_once()
            args = mock_uid.call_args[0]
            assert args[0] == "COPY"
            assert args[1] == "100,101,102"


# ===========================================================================
# Tests: uid_store_flags
# ===========================================================================

class TestUidStoreFlags:
    def test_add_flags_returns_count(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("OK", [b"1 (UID 100 FLAGS (\\Seen))"])
        client = authenticated_client(fake_conn)
        count = client.uid_store_flags("100", ["\\Seen"], operation="+FLAGS")
        assert count == 1

    def test_remove_flags_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("OK", [b"1 (UID 100 FLAGS ())"])
        client = authenticated_client(fake_conn)
        count = client.uid_store_flags("100", ["\\Seen"], operation="-FLAGS")
        assert count == 1

    def test_set_flags_with_list_of_uids(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("OK", [
            b"1 (UID 1 FLAGS (\\Seen))",
            b"2 (UID 2 FLAGS (\\Seen))",
        ])
        client = authenticated_client(fake_conn)
        count = client.uid_store_flags(["1", "2"], ["\\Seen"], operation="FLAGS")
        assert count == 2

    def test_store_failure_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("NO", [b"Command failed"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.uid_store_flags("100", ["\\Seen"])

    def test_not_authenticated_raises_bug_exception(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.uid_store_flags("100", ["\\Seen"])

    def test_empty_uid_list_is_noop(self):
        """No mails to store flags on should skip the IMAP command entirely,
        instead of sending an empty uidset which the server rejects."""
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        count = client.uid_store_flags([], ["\\Deleted"])
        assert count == 0

    def test_empty_uid_iterator_is_noop(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        count = client.uid_store_flags(iter([]), ["\\Deleted"])
        assert count == 0

    def test_uid_store_flags_with_list_sends_single_joined_command(self):
        """Test that storing flags on a list of UIDs sends a single IMAP UID STORE command
        with a comma-joined UID set, instead of one command per mail."""
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("OK", [
            b"1 (UID 100 FLAGS (\\Seen))",
            b"2 (UID 101 FLAGS (\\Seen))",
            b"3 (UID 102 FLAGS (\\Seen))",
        ])
        client = authenticated_client(fake_conn)

        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid:
            count = client.uid_store_flags(["100", "101", "102"], ["\\Seen"], operation="+FLAGS")
            mock_uid.assert_called_once()
            args = mock_uid.call_args[0]
            assert args[0] == "STORE"
            assert args[1] == "100,101,102"
            assert count == 3


# ===========================================================================
# Tests: fetch_all_mails  (generator)
# ===========================================================================

class TestFetchAllMails:
    def test_yields_count_dict_first(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"2"])
        fake_conn.uid_search_response = ("OK", [b"100 101"])
        fake_conn.uid_response = (
            "OK",
            [
                (b"1 (UID 100 FLAGS (\\Seen) BODY[] {10}", b"Subject: A\r\n\r\nA"),
                b")",
                (b"2 (UID 101 FLAGS () BODY[] {10}", b"Subject: B\r\n\r\nB"),
                b")",
            ],
        )
        client = authenticated_client(fake_conn)

        results = list(client.fetch_all_mails_with_content("INBOX", number_of_mails=2, offset=0))
        assert results[0] == {"nb_mails": 2}
        mail_dicts = [r for r in results[1:] if isinstance(r, dict) and "uid" in r]
        assert len(mail_dicts) == 2

    def test_empty_mailbox_yields_only_count(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"0"])
        client = authenticated_client(fake_conn)

        results = list(client.fetch_all_mails_with_content("INBOX", number_of_mails=10, offset=0))
        assert results == [{"nb_mails": 0}]

    def test_deleted_true_uses_all_search_criteria(self):
        """When deleted=True, deleted and non-deleted mails are both fetched (no filter)."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        captured_criteria = []
        original_uid = fake_conn.uid

        def tracking_uid(command, *args):
            if command == "SEARCH":
                captured_criteria.append(args[0])
            return original_uid(command, *args)

        fake_conn.uid = tracking_uid
        fake_conn.uid_search_response = ("OK", [b"100"])
        fake_conn.uid_response = (
            "OK",
            [(b"1 (UID 100 FLAGS (\\Deleted) BODY[] {10}", b"Subject: A\r\n\r\nA"), b")"],
        )
        client = authenticated_client(fake_conn)

        results = list(client.fetch_all_mails_with_content("INBOX", number_of_mails=10, offset=0, deleted=True))
        assert captured_criteria == ["ALL"]
        assert results[0] == {"nb_mails": 1}

    def test_deleted_false_uses_not_deleted_search_criteria(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        captured_criteria = []
        original_uid = fake_conn.uid

        def tracking_uid(command, *args):
            if command == "SEARCH":
                captured_criteria.append(args[0])
            return original_uid(command, *args)

        fake_conn.uid = tracking_uid
        client = authenticated_client(fake_conn)

        list(client.fetch_all_mails_with_content("INBOX", number_of_mails=10, offset=0))
        assert captured_criteria == ["(NOT DELETED)"]

    def test_search_params_are_sent_as_search_criteria(self):
        """Filters (search_params) are part of the IMAP SEARCH, so the count and the page
        only hold matching mails."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        captured_criteria = []
        original_uid = fake_conn.uid

        def tracking_uid(command, *args):
            if command == "SEARCH":
                captured_criteria.append(args[0])
            return original_uid(command, *args)

        fake_conn.uid = tracking_uid
        client = authenticated_client(fake_conn)

        list(client.fetch_all_mails_with_content("INBOX", number_of_mails=10, offset=0,
                                                 search_params={"is_read": False, "has_attachment": True}))
        assert len(captured_criteria) == 1
        criteria = captured_criteria[0]
        assert criteria.startswith('(NOT DELETED UNSEEN ')
        for content_type in ("multipart/mixed", "text/calendar", "application/ics"):
            assert f'HEADER Content-Type "{content_type}"' in criteria

    def test_pagination_does_not_short_change_page_when_filtering(self):
        """A page must contain up to number_of_mails matching mails: the filter is
        applied by the IMAP SEARCH, not after fetching a fixed sequence-number window."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"3"])
        # Only 3 of, say, 10 mails in the mailbox are not deleted (already filtered by SEARCH)
        fake_conn.uid_search_response = ("OK", [b"10 20 30"])
        fake_conn.uid_response = (
            "OK",
            [
                (b"1 (UID 10 FLAGS () BODY[] {5}", b"Subject: A\r\n\r\nA"),
                b")",
                (b"2 (UID 20 FLAGS () BODY[] {5}", b"Subject: B\r\n\r\nB"),
                b")",
                (b"3 (UID 30 FLAGS () BODY[] {5}", b"Subject: C\r\n\r\nC"),
                b")",
            ],
        )
        client = authenticated_client(fake_conn)

        results = list(client.fetch_all_mails_with_content("INBOX", number_of_mails=3, offset=1))
        assert results[0] == {"nb_mails": 3}
        mail_dicts = [r for r in results[1:] if isinstance(r, dict) and "uid" in r]
        assert len(mail_dicts) == 3

    def test_not_authenticated_raises_bug_exception(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            list(client.fetch_all_mails_with_content("INBOX", number_of_mails=5, offset=0))

    def test_non_ascii_folder_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            list(client.fetch_all_mails_with_content("INBØX", number_of_mails=5, offset=0))


# ===========================================================================
# Tests: fetch_mail (single mail with metadata)
# ===========================================================================

class TestFetchMail:
    def test_fetch_mail_returns_dict_with_keys(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = (
            "OK",
            [(b"1 (UID 100 FLAGS (\\Seen) BODY[] {10}", b"Subject: T\r\n\r\nBody")],
        )
        client = authenticated_client(fake_conn)

        result = client.fetch_mail("INBOX", "100")
        assert isinstance(result, dict)
        for key in ("uid", "mail", "flags", "size"):
            assert key in result

    def test_fetch_mail_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.fetch_mail("INBOX", "100")

    def test_fetch_mail_not_found_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = ("OK", [None])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.fetch_mail("INBOX", "999")


# ===========================================================================
# Tests: fetch_mail_raw
# ===========================================================================

class TestFetchMailRaw:
    def test_fetch_mail_raw_returns_string(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = (
            "OK",
            [(b"1 (UID 100 RFC822 {10}", b"Subject: T\r\n\r\nBody")],
        )
        client = authenticated_client(fake_conn)

        result = client.fetch_mail_raw("INBOX", "100")
        assert isinstance(result, str)
        assert "Subject" in result

    def test_fetch_mail_raw_not_found_raises(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = ("OK", [None])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.fetch_mail_raw("INBOX", "999")

    def test_fetch_mails_raw_single_fetch(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"2"])
        fake_conn.uid_response = (
            "OK",
            [
                (b"1 (UID 100 BODY[] {10}", b"Subject: A\r\n\r\nBody"),
                b")",
                (b"2 (UID 101 BODY[] {10}", b"Subject: B\r\n\r\nBody"),
                b")",
            ],
        )
        uid_calls = []
        original_uid = fake_conn.uid
        fake_conn.uid = lambda command, *args: uid_calls.append((command, args)) or original_uid(command, *args)
        client = authenticated_client(fake_conn)

        result = client.fetch_mails_raw("INBOX", ["100", "101"])

        assert result == {"100": b"Subject: A\r\n\r\nBody", "101": b"Subject: B\r\n\r\nBody"}
        assert uid_calls == [("FETCH", ("100,101", "(UID BODY.PEEK[])"))]

    def test_fetch_mails_raw_missing_uid_raises(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = ("OK", [(b"1 (UID 100 BODY[] {10}", b"Subject: A\r\n\r\nBody"), b")"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException, match="101"):
            client.fetch_mails_raw("INBOX", ["100", "101"])

    def test_fetch_mails_raw_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.fetch_mails_raw("INBOX", ["100"])


# ===========================================================================
# Tests: delete_mails_by_uid
# ===========================================================================

class TestDeleteMailsByUid:
    def test_delete_mail_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = ("OK", [b""])
        client = authenticated_client(fake_conn)
        client.delete_mails_by_uid("INBOX", "100")

    def test_delete_mail_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.delete_mails_by_uid("INBOX", "100")

    def test_delete_mails_with_list_of_uids_success(self):
        """Test deleting multiple mails at once (batch), with move to trash and expunge."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"3"])
        fake_conn.uid_response = ("OK", [b""])
        fake_conn.expunge_response = ("OK", [b""])
        client = authenticated_client(fake_conn)

        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid:
            client.delete_mails_by_uid("INBOX", ["100", "101", "102"], move_to_trash=True, permanently=True)
            # First call is the COPY to Trash, second is the STORE +FLAGS \Deleted
            assert mock_uid.call_count == 2
            copy_call_args = mock_uid.call_args_list[0][0]
            assert copy_call_args[0] == "COPY"
            assert copy_call_args[1] == "100,101,102"
            store_call_args = mock_uid.call_args_list[1][0]
            assert store_call_args[0] == "STORE"
            assert store_call_args[1] == "100,101,102"


class TestDeleteMailsByUidMove:
    """Delete to Trash must use an atomic UID MOVE when the server supports it (RFC 6851).

    COPY + STORE \\Deleted + EXPUNGE is not atomic: on servers sharing one object (and one set
    of flags) between mailboxes (e.g. Stalwart), \\Deleted also lands on the Trash copy, and a
    client expunging Trash before the source is expunged makes the deleted mail come back.
    """

    @staticmethod
    def _client(capabilities):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"3"])
        fake_conn.uid_response = ("OK", [b""])
        fake_conn.expunge_response = ("OK", [b""])
        client = authenticated_client(fake_conn)
        client.capabilities = set(capabilities)
        return client, fake_conn

    def test_move_to_trash_uses_uid_move_when_supported(self):
        client, fake_conn = self._client({"IMAP4rev1", "MOVE"})
        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid, \
             mock.patch.object(fake_conn, "expunge", wraps=fake_conn.expunge) as mock_expunge:
            client.delete_mails_by_uid("INBOX", ["100", "101"], move_to_trash=True, permanently=True)
        mock_uid.assert_called_once()
        assert mock_uid.call_args[0] == ("MOVE", "100,101", '"Trash"')
        mock_expunge.assert_not_called()

    def test_move_to_trash_falls_back_to_copy_store_expunge(self):
        client, fake_conn = self._client({"IMAP4rev1"})
        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid, \
             mock.patch.object(fake_conn, "expunge", wraps=fake_conn.expunge) as mock_expunge:
            client.delete_mails_by_uid("INBOX", ["100", "101"], move_to_trash=True, permanently=True)
        assert [c[0][0] for c in mock_uid.call_args_list] == ["COPY", "STORE"]
        mock_expunge.assert_called_once()

    def test_move_to_trash_creates_missing_trash_and_retries(self):
        client, fake_conn = self._client({"IMAP4rev1", "MOVE"})
        responses = iter([("NO", [b"[TRYCREATE] Mailbox doesn't exist: Trash"]), ("OK", [b""])])
        with mock.patch.object(fake_conn, "uid", side_effect=lambda *a, **k: next(responses)) as mock_uid:
            client.delete_mails_by_uid("INBOX", "100", move_to_trash=True, permanently=True)
        assert [c[0][0] for c in mock_uid.call_args_list] == ["MOVE", "MOVE"]
        assert '"Trash"' in fake_conn.folders

    def test_move_to_trash_only_keeps_flagged_source_even_with_move(self):
        """MOVE_TO_TRASH_ONLY keeps the source mail flagged Deleted: no MOVE, no expunge."""
        client, fake_conn = self._client({"IMAP4rev1", "MOVE"})
        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid, \
             mock.patch.object(fake_conn, "expunge", wraps=fake_conn.expunge) as mock_expunge:
            client.delete_mails_by_uid("INBOX", "100", move_to_trash=True, permanently=False)
        assert [c[0][0] for c in mock_uid.call_args_list] == ["COPY", "STORE"]
        mock_expunge.assert_not_called()

    @pytest.mark.parametrize("capabilities", [{"IMAP4rev1", "MOVE"}, {"IMAP4rev1"}])
    def test_delete_inside_trash_does_not_move_to_itself(self, capabilities):
        client, fake_conn = self._client(capabilities)
        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid, \
             mock.patch.object(fake_conn, "expunge", wraps=fake_conn.expunge) as mock_expunge:
            client.delete_mails_by_uid("Trash", "100", move_to_trash=True, permanently=True)
        assert [c[0][0] for c in mock_uid.call_args_list] == ["STORE"]
        mock_expunge.assert_called_once()


# ===========================================================================
# Tests: move_mail_to_mailbox
# ===========================================================================

class TestMoveMailToMailbox:
    @staticmethod
    def _client(capabilities):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"3"])
        fake_conn.uid_response = ("OK", [b""])
        fake_conn.expunge_response = ("OK", [b""])
        client = authenticated_client(fake_conn)
        client.capabilities = set(capabilities)
        return client, fake_conn

    def test_uses_uid_move_when_supported(self):
        client, fake_conn = self._client({"IMAP4rev1", "MOVE"})
        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid, \
             mock.patch.object(fake_conn, "expunge", wraps=fake_conn.expunge) as mock_expunge:
            client.move_mail_to_mailbox("INBOX", "1:4391", "Archive")
        mock_uid.assert_called_once()
        assert mock_uid.call_args[0] == ("MOVE", "1:4391", '"Archive"')
        mock_expunge.assert_not_called()
        assert fake_conn.selected_mailbox == '"INBOX"'

    def test_falls_back_to_copy_store_expunge(self):
        client, fake_conn = self._client({"IMAP4rev1"})
        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid, \
             mock.patch.object(fake_conn, "expunge", wraps=fake_conn.expunge) as mock_expunge:
            client.move_mail_to_mailbox("INBOX", ["100", "101"], "Archive")
        calls = [c[0] for c in mock_uid.call_args_list]
        assert calls[0] == ("COPY", "100,101", '"Archive"')
        assert calls[1][0:2] == ("STORE", "100,101")
        mock_expunge.assert_called_once()

    def test_move_error_raises(self):
        client, fake_conn = self._client({"IMAP4rev1", "MOVE"})
        fake_conn.uid_response = ("NO", [b"Permission denied"])
        with pytest.raises(RequestException) as exc_info:
            client.move_mail_to_mailbox("INBOX", "100", "Archive")
        assert exc_info.value.error == err.ERROR_IMAP_FAILED

    def test_move_to_missing_normal_folder_raises_not_found(self):
        client, fake_conn = self._client({"IMAP4rev1", "MOVE"})
        fake_conn.uid_response = ("NO", [b"[TRYCREATE] Mailbox doesn't exist: Archive"])
        with pytest.raises(RequestException) as exc_info:
            client.move_mail_to_mailbox("INBOX", "100", "Archive")
        assert exc_info.value.error == err.ERROR_FOLDER_NAME_NOT_FOUND

    def test_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.move_mail_to_mailbox("INBOX", "100", "Archive")


# ===========================================================================
# Tests: add_flags_to_mail / remove_flags_to_mail
# ===========================================================================

class TestFlagWrappers:
    def test_add_flags_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = ("OK", [b"1 (UID 100 FLAGS (\\Seen))"])
        client = authenticated_client(fake_conn)
        client.add_flags_to_mail("INBOX", "100", ["\\Seen"])

    def test_remove_flags_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = ("OK", [b"1 (UID 100 FLAGS ())"])
        client = authenticated_client(fake_conn)
        client.remove_flags_to_mail("INBOX", "100", ["\\Seen"])

    def test_add_flags_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.add_flags_to_mail("INBOX", "100", ["\\Seen"])

    def test_add_flags_with_list_of_uids_success(self):
        """Test adding flags to multiple mails at once (batch)."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"3"])
        fake_conn.uid_response = ("OK", [
            b"1 (UID 100 FLAGS (\\Seen))",
            b"2 (UID 101 FLAGS (\\Seen))",
        ])
        client = authenticated_client(fake_conn)
        client.add_flags_to_mail("INBOX", ["100", "101"], ["\\Seen"])

    def test_remove_flags_with_list_of_uids_success(self):
        """Test removing flags from multiple mails at once (batch)."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"3"])
        fake_conn.uid_response = ("OK", [
            b"1 (UID 100 FLAGS ())",
            b"2 (UID 101 FLAGS ())",
        ])
        client = authenticated_client(fake_conn)
        client.remove_flags_to_mail("INBOX", ["100", "101"], ["\\Seen"])


# ===========================================================================
# Tests: get_mail_uids_before_date
# ===========================================================================

class TestGetMailUidsBeforeDate:
    def test_returns_uids(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        fake_conn.uid_search_response = ("OK", [b"1 2 3"])
        client = authenticated_client(fake_conn)

        uids = list(client.get_mail_uids_before_date("INBOX"))
        assert uids == ["1", "2", "3"]

    def test_with_before_date(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        fake_conn.uid_search_response = ("OK", [b"1"])
        client = authenticated_client(fake_conn)

        uids = list(client.get_mail_uids_before_date("INBOX", before_date="2024-01-01"))
        assert uids == ["1"]

    def test_invalid_date_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            list(client.get_mail_uids_before_date("INBOX", before_date="not-a-date"))

    def test_not_authenticated_raises_bug_exception(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            list(client.get_mail_uids_before_date("INBOX"))


# ===========================================================================
# Tests: _get_folder_message_counts
# ===========================================================================

class TestGetFolderMessageCounts:
    def test_returns_messages_and_unseen(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.status_response = ("OK", [b"INBOX (MESSAGES 42 UNSEEN 5)"])
        client = authenticated_client(fake_conn)

        total, unseen = client._get_folder_message_counts("INBOX")
        assert total == 42
        assert unseen == 5

    def test_not_found_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.status_response = ("NO", [b"Mailbox doesn't exist"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client._get_folder_message_counts("Ghost")


# ===========================================================================
# Tests: get_folder_uid_range
# ===========================================================================

class TestGetFolderUidRange:
    def test_returns_range_below_uidnext(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.status_response = ("OK", [b"INBOX (MESSAGES 42 UIDNEXT 4392)"])
        client = authenticated_client(fake_conn)

        assert client.get_folder_uid_range("INBOX") == "1:4391"

    def test_empty_folder_returns_none(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.status_response = ("OK", [b"INBOX (MESSAGES 0 UIDNEXT 4392)"])
        client = authenticated_client(fake_conn)

        assert client.get_folder_uid_range("INBOX") is None

    def test_not_found_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.status_response = ("NO", [b"Mailbox doesn't exist"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.get_folder_uid_range("Ghost")

    def test_unexpected_response_raises_request_exception(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.status_response = ("OK", [b"INBOX (MESSAGES 42)"])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.get_folder_uid_range("INBOX")


# ===========================================================================
# Tests: copy_mail_to_mailbox
# ===========================================================================

class TestCopyMailToMailbox:
    def test_copy_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = ("OK", [b""])
        client = authenticated_client(fake_conn)
        client.copy_mail_to_mailbox("INBOX", "100", "Sent")

    def test_copy_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.copy_mail_to_mailbox("INBOX", "100", "Sent")

    def test_copy_with_list_of_uids_success(self):
        """Test copying multiple mails at once (batch) to another folder."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1"])
        fake_conn.uid_response = ("OK", [b""])
        client = authenticated_client(fake_conn)

        with mock.patch.object(fake_conn, "uid", wraps=fake_conn.uid) as mock_uid:
            client.copy_mail_to_mailbox("INBOX", ["100", "101", "102"], "Sent")
            mock_uid.assert_called_once()
            args = mock_uid.call_args[0]
            assert args[0] == "COPY"
            assert args[1] == "100,101,102"


# ===========================================================================
# Tests: save_mail_to_folder
# ===========================================================================

class TestSaveMailToFolder:
    def test_save_mail_to_sent_folder_success(self):
        """Test saving a mail to SENT folder successfully."""
        from email.message import EmailMessage
        fake_conn = FakeIMAPConnection()
        fake_conn.uid_response = ("OK", [b""])
        client = authenticated_client(fake_conn)

        msg = EmailMessage()
        msg["Subject"] = "Test"
        msg.set_content("Test body")

        client.save_mail_to_folder(msg, cs.MAIL_FOLDER_SENT)
        # No exception means success

    def test_save_mail_special_folder_creates_and_retries(self):
        """Test that save_mail_to_folder creates a special folder (SENT) if it doesn't exist and retries."""
        from email.message import EmailMessage
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)

        msg = EmailMessage()
        msg["Subject"] = "Test"
        msg.set_content("Test body")

        # Setup: first append call fails, second succeeds
        append_responses = [
            ("NO", [b"[TRYCREATE] No such mailbox"]),
            ("OK", [b""])
        ]
        call_count = 0
        def append_response_side_effect(*args, **kwargs):
            nonlocal call_count
            result = append_responses[call_count % len(append_responses)]
            call_count += 1
            return result

        with mock.patch.object(client, "_imap_create_folder") as mock_create:
            with mock.patch.object(fake_conn, "append", side_effect=append_response_side_effect):
                # MAIL_FOLDER_SENT is a special folder, not NORMAL
                client.save_mail_to_folder(msg, cs.MAIL_FOLDER_SENT)
                mock_create.assert_called_once()

    def test_save_mail_normal_folder_does_not_create(self):
        """Test that save_mail_to_folder does NOT create a NORMAL folder if it doesn't exist."""
        from email.message import EmailMessage
        fake_conn = FakeIMAPConnection()
        # Setup folders_map with a NORMAL folder
        folders_map = {
            cs.MAIL_FOLDER_INBOX: "INBOX",
            cs.MAIL_FOLDER_SENT: "Sent",
            cs.MAIL_FOLDER_NORMAL: "CustomFolder",  # This is a NORMAL folder type
        }
        client = make_client(folders_map=folders_map)
        client.connection = fake_conn
        client.authenticated = True

        msg = EmailMessage()
        msg["Subject"] = "Test"
        msg.set_content("Test body")

        fake_conn.append_response = ("NO", [b"Mailbox does not exist"])
        
        with pytest.raises(RequestException):
            client.save_mail_to_folder(msg, cs.MAIL_FOLDER_NORMAL)

    def test_save_mail_to_folder_not_authenticated_raises(self):
        """Test that save_mail_to_folder raises BugException if not authenticated."""
        from email.message import EmailMessage
        client = make_client()
        client.connection = None

        msg = EmailMessage()
        msg["Subject"] = "Test"
        msg.set_content("Test body")

        with pytest.raises(BugException):
            client.save_mail_to_folder(msg, cs.MAIL_FOLDER_SENT)

    def test_save_mail_to_draft_folder_creates_if_missing(self):
        """Test that save_mail_to_folder creates DRAFT folder if it doesn't exist."""
        from email.message import EmailMessage
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)

        msg = EmailMessage()
        msg["Subject"] = "Test"
        msg.set_content("Test body")

        # Setup: first append call fails, second succeeds
        append_responses = [
            ("NO", [b"Mailbox does not exist"]),
            ("OK", [b""])
        ]
        call_count = 0
        def append_response_side_effect(*args, **kwargs):
            nonlocal call_count
            result = append_responses[call_count % len(append_responses)]
            call_count += 1
            return result

        with mock.patch.object(client, "_imap_create_folder") as mock_create:
            with mock.patch.object(fake_conn, "append", side_effect=append_response_side_effect):
                # MAIL_FOLDER_DRAFT is a special folder, not NORMAL
                client.save_mail_to_folder(msg, cs.MAIL_FOLDER_DRAFT)
                mock_create.assert_called_once()
# Tests: namespace
# ===========================================================================

class TestNamespace:
    def test_namespace_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.namespace_response = ("OK", [b'(("" ".")) NIL NIL'])
        client = authenticated_client(fake_conn)
        client.namespace()
        assert client.default_delimiter == "."
        assert client.default_prefix == ""

    def test_namespace_all_groups(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.namespace_response = ("OK", [b'(("" "/") ("#mbox/" "/")) NIL (("Shared." "." "X-EXT" ("v")))'])
        client = authenticated_client(fake_conn)
        client.namespace()
        assert client.default_delimiter == "/"
        assert client.default_prefix == ""
        assert client.others_prefixes == {"#mbox/": "/", "Shared.": "."}
        assert client.personal == [("", "/"), ("#mbox/", "/")]
        assert client.other_users == []
        assert client.shared == [("Shared.", ".")]

    def test_namespace_nil_delimiter_falls_back_to_default(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.namespace_response = ("OK", [b'(("INBOX." ".")) (("flat" NIL)) NIL'])
        client = authenticated_client(fake_conn)
        client.namespace()
        assert client.default_prefix == "INBOX."
        assert client.others_prefixes == {"flat": "."}

    def test_namespace_malformed_raises(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.namespace_response = ("OK", [b'(("" "/")) NIL'])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.namespace()

    def test_namespace_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.namespace()


# ===========================================================================
# Tests: _fix_folder_path
# ===========================================================================

class TestFixFolderPath:
    def test_fix_folder_path_no_change_needed(self):
        client = make_client()
        client.default_delimiter = "."
        result = client._fix_folder_path("INBOX.Folder")
        assert result == "INBOX.Folder"

    def test_fix_folder_path_non_ascii(self):
        client = make_client()
        client.default_delimiter = "."
        result = client._fix_folder_path("Cédric")
        assert result == "C&AOk-dric"


# ===========================================================================
# Tests: _imap_list_folders
# ===========================================================================

class TestImapListFolders:
    def test_imap_list_folders_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [
            b'(\\HasNoChildren) "." "INBOX"',
            b'(\\HasNoChildren) "." "Sent"'
        ])
        fake_conn.uid_response = ("OK", [b""])
        client = authenticated_client(fake_conn)
        folders = list(client._imap_list_folders())
        assert len(folders) >= 1
        assert isinstance(folders[0], ImapFolder)

    def test_imap_list_folders_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            list(client._imap_list_folders())

    def test_extended_empty_match_returns_no_folders(self):
        """LIST-EXTENDED/LIST-STATUS matching zero mailboxes (e.g. a folder with no
        children, or a nonexistent base folder) must yield an empty result, not raise.

        Regression test: this used to raise RequestException(ERROR_IMAP_FAILED),
        which surfaced as a 500 when searching folders that don't exist.
        """
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        client.capabilities = {"LIST-EXTENDED", "LIST-STATUS"}
        fake_conn.response = lambda name: ("OK", [None])

        folders = list(client._imap_list_folders('"NonExistent.*"'))
        assert folders == []

    def test_extended_non_empty_match_is_parsed(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        client.capabilities = {"LIST-EXTENDED", "LIST-STATUS"}
        responses = {
            "LIST": ("OK", [b'(\\HasNoChildren) "." INBOX.Sent']),
            "STATUS": ("OK", [b"INBOX.Sent (MESSAGES 3 UNSEEN 1)"]),
        }
        fake_conn.response = lambda name: responses[name]

        folders = list(client._imap_list_folders('"INBOX.*"'))
        assert len(folders) == 1
        assert folders[0].path == "INBOX.Sent"


# ===========================================================================
# Tests: list_folders
# ===========================================================================

class TestListFolders:
    def test_list_folders_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\HasNoChildren) "." "INBOX"'])
        fake_conn.uid_response = ("OK", [b""])
        client = authenticated_client(fake_conn)
        folders = client.list_folders()
        assert isinstance(folders, list)
        assert len(folders) >= 0

    def test_list_folders_with_rights(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\HasNoChildren) "." "INBOX"', b'(\\Noselect \\HasChildren) "." "shared"'])
        fake_conn.myrights_response = ("OK", [b"INBOX lrs"])
        client = authenticated_client(fake_conn)
        client.capabilities = {"IMAP4rev1", "ACL"}
        folders = {f["path"]: f for f in client.list_folders(with_rights=True)}
        assert folders["INBOX"]["rights"] == "lrs"
        assert folders["shared"]["rights"] == ""

    def test_list_folders_keeps_deep_children(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [
            b'(\\Noselect \\HasChildren) "/" shared',
            b'(\\HasChildren) "/" shared/user2@example.org',
            b'(\\HasNoChildren) "/" shared/user2@example.org/Folder',
        ])
        client = authenticated_client(fake_conn)
        folders = client.list_folders()
        assert len(folders) == 1
        owner = folders[0]["children"][0]
        assert owner["path"] == "shared/user2@example.org"
        assert [c["path"] for c in owner["children"]] == ["shared/user2@example.org/Folder"]

    def test_list_folders_keeps_deep_children_listed_before_parents(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [
            b'(\\HasNoChildren) "/" a/b/c',
            b'(\\HasChildren) "/" a/b',
            b'(\\HasChildren) "/" a',
        ])
        client = authenticated_client(fake_conn)
        folders = client.list_folders()
        assert folders[0]["children"][0]["children"][0]["path"] == "a/b/c"

    def test_list_folders_with_rights_uses_real_path_with_dots(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\Noselect \\HasChildren) "/" shared',
                                          b'(\\HasNoChildren) "/" shared/user2@example.org'])
        calls = []
        fake_conn.myrights = lambda mb: calls.append(mb) or ("OK", [b"shared/user2@example.org lrwsipxc"])
        client = authenticated_client(fake_conn)
        client.default_delimiter = "/"
        client.capabilities = {"IMAP4rev1", "ACL"}
        assert client.list_folders(with_rights=True)[0]["children"][0]["rights"] == "lrwsipxc"
        assert calls == ['"shared/user2@example.org"']

    def test_list_folders_with_rights_myrights_failure_gives_no_rights(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\HasNoChildren) "." "INBOX"'])
        fake_conn.myrights_response = ("NO", [b"Permission denied"])
        client = authenticated_client(fake_conn)
        client.capabilities = {"IMAP4rev1", "ACL"}
        assert client.list_folders(with_rights=True)[0]["rights"] == ""

    def test_list_folders_with_rights_no_acl_capability_gives_all_rights(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\HasNoChildren) "." "INBOX"'])
        client = authenticated_client(fake_conn)
        client.capabilities = {"IMAP4rev1"}
        assert client.list_folders(with_rights=True)[0]["rights"] == "lrswipkxtea"

    def test_list_folders_without_rights_has_no_rights_key(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\HasNoChildren) "." "INBOX"'])
        client = authenticated_client(fake_conn)
        client.capabilities = {"IMAP4rev1", "ACL"}
        assert "rights" not in client.list_folders()[0]

    def test_list_folders_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.list_folders()


# ===========================================================================
# Tests: get_all_tags
# ===========================================================================

class TestGetAllTags:
    def test_get_all_tags_excludes_system_flags(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\HasNoChildren) "." "INBOX"'])
        fake_conn.flags_response = ("OK", [b'(\\Answered \\Flagged \\Deleted \\Seen \\Draft Urgent Projet-X)'])
        client = authenticated_client(fake_conn)

        tags = client.get_all_tags()
        assert tags == {"Urgent", "Projet-X"}

    def test_get_all_tags_excludes_system_flags_case_insensitively(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\HasNoChildren) "." "INBOX"'])
        fake_conn.flags_response = ("OK", [b'(\\seen \\FLAGGED \\deleted Urgent)'])
        client = authenticated_client(fake_conn)

        tags = client.get_all_tags()
        assert tags == {"Urgent"}

    def test_get_all_tags_keeps_other_backslash_flags(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\HasNoChildren) "." "INBOX"'])
        fake_conn.flags_response = ("OK", [b'(\\Seen $Forwarded Urgent)'])
        client = authenticated_client(fake_conn)

        tags = client.get_all_tags()
        assert tags == {"$Forwarded", "Urgent"}

    def test_get_all_tags_unions_across_folders(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [
            b'(\\HasNoChildren) "." "INBOX"',
            b'(\\HasNoChildren) "." "Sent"',
        ])
        fake_conn.flags_response = ("OK", [b'(\\Seen Urgent)'])
        client = authenticated_client(fake_conn)

        tags = client.get_all_tags()
        assert tags == {"Urgent"}

    def test_get_all_tags_skips_unselectable_folders(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\Noselect) "." "AllMail"'])
        fake_conn.flags_response = ("OK", [b'(\\Seen Urgent)'])
        client = authenticated_client(fake_conn)

        tags = client.get_all_tags()
        assert tags == set()

    def test_get_all_tags_not_authenticated_raises_bug_exception(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.get_all_tags()


# ===========================================================================
# Tests: _imap_create_folder
# ===========================================================================

class TestImapCreateFolder:
    def test_imap_create_folder_success(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        client._imap_create_folder('"NewFolder"')
        assert '"NewFolder"' in fake_conn.folders

    def test_imap_create_folder_failure_raises(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.create_should_fail = True
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client._imap_create_folder('"ExistingFolder"')

    def test_imap_create_folder_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client._imap_create_folder('"NewFolder"')


# ===========================================================================
# Tests: get_one_folder
# ===========================================================================

class TestGetOneFolder:
    def test_get_one_folder_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [b'(\\HasNoChildren) "." "INBOX"'])
        client = authenticated_client(fake_conn)
        folder_dict = client.get_one_folder("INBOX")
        assert isinstance(folder_dict, dict)
        assert "name" in folder_dict

    def test_get_one_folder_special_folder_not_created(self):
        """Getting a missing special folder (Trash) is a read action: it raises and does not create it."""
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [None])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.get_one_folder("Trash")
        assert fake_conn.folders == {}

    def test_get_one_folder_normal_folder_not_created(self):
        """Getting a missing NORMAL folder raises and does not create it."""
        fake_conn = FakeIMAPConnection()
        fake_conn.list_response = ("OK", [None])
        client = authenticated_client(fake_conn)
        with pytest.raises(RequestException):
            client.get_one_folder("NoSuchFolder")
        assert fake_conn.folders == {}

    def test_get_one_folder_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.get_one_folder("INBOX")


# ===========================================================================
# Tests: _imap_delete
# ===========================================================================

class TestImapDelete:
    def test_imap_delete_success(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        client._imap_delete('"TestFolder"', ".")
        # No exception means success

    def test_imap_delete_not_authenticated_does_nothing(self):
        client = make_client()
        client.connection = None
        # _imap_delete is a private method that does nothing when not authenticated
        client._imap_delete('"TestFolder"', ".")  # Should not raise


# ===========================================================================
# Tests: _imap_move_folder_to_trash
# ===========================================================================

class TestImapMoveFolderToTrash:
    def test_move_folder_to_trash_success(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        client._imap_move_folder_to_trash('"TestFolder"', ".")
        # No exception means success

    def test_move_folder_to_trash_not_authenticated_does_nothing(self):
        client = make_client()
        client.connection = None
        # _imap_move_folder_to_trash is a private method that does nothing when not authenticated
        client._imap_move_folder_to_trash('"TestFolder"', ".")  # Should not raise


# ===========================================================================
# Tests: fetch_all_mails_without_content
# ===========================================================================

class TestFetchAllMailsWithoutContent:
    def test_fetch_all_mails_without_content_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"2"])
        fake_conn.uid_search_response = ("OK", [b"100 101"])
        fake_conn.uid_response = ("OK", [
            (b"1 (UID 100 FLAGS (\\Seen) RFC822.SIZE 1000 BODY[HEADER] {20}", b"Subject: A\r\n\r\n"),
            b'BODYSTRUCTURE ("TEXT" "PLAIN" NIL NIL NIL "7BIT" 5 1 NIL NIL NIL)',
            (b"2 (UID 101 FLAGS () RFC822.SIZE 2000 BODY[HEADER] {20}", b"Subject: B\r\n\r\n"),
            b'BODYSTRUCTURE ("TEXT" "PLAIN" NIL NIL NIL "7BIT" 5 1 NIL NIL NIL)',
        ])
        client = authenticated_client(fake_conn)
        results = list(client.fetch_all_mails_without_content("INBOX", number_of_mails=2, offset=0))
        assert results[0] == {"nb_mails": 2}
        mail_dicts = [r for r in results[1:] if isinstance(r, dict) and "uid" in r]
        assert len(mail_dicts) == 2

    def test_fetch_all_mails_without_content_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            list(client.fetch_all_mails_without_content("INBOX", number_of_mails=5, offset=0))

    def test_deleted_true_uses_all_search_criteria(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        captured_criteria = []
        original_uid = fake_conn.uid

        def tracking_uid(command, *args):
            if command == "SEARCH":
                captured_criteria.append(args[0])
            return original_uid(command, *args)

        fake_conn.uid = tracking_uid
        fake_conn.uid_search_response = ("OK", [b"100"])
        fake_conn.uid_response = ("OK", [
            (b"1 (UID 100 FLAGS (\\Deleted) RFC822.SIZE 1000 BODY[HEADER] {20}", b"Subject: A\r\n\r\n"),
            b'BODYSTRUCTURE ("TEXT" "PLAIN" NIL NIL NIL "7BIT" 5 1 NIL NIL NIL)',
        ])
        client = authenticated_client(fake_conn)

        results = list(client.fetch_all_mails_without_content("INBOX", number_of_mails=10, offset=0, deleted=True))
        assert captured_criteria == ["ALL"]
        assert results[0] == {"nb_mails": 1}

    def test_search_params_with_deleted_true_are_sent_as_search_criteria(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        captured_criteria = []
        original_uid = fake_conn.uid

        def tracking_uid(command, *args):
            if command == "SEARCH":
                captured_criteria.append(args[0])
            return original_uid(command, *args)

        fake_conn.uid = tracking_uid
        client = authenticated_client(fake_conn)

        list(client.fetch_all_mails_without_content("INBOX", number_of_mails=10, offset=0, deleted=True,
                                                    search_params={"is_read": True, "is_flagged": True}))
        assert captured_criteria == ["(SEEN FLAGGED)"]

    def test_empty_search_result_yields_only_count(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"0"])
        client = authenticated_client(fake_conn)

        results = list(client.fetch_all_mails_without_content("INBOX", number_of_mails=10, offset=0))
        assert results == [{"nb_mails": 0}]


# ===========================================================================
# Tests: fetch_mails_by_uids
# ===========================================================================

class TestFetchMailsByUids:
    def test_fetch_mails_by_uids_success(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"10"])
        fake_conn.uid_response = ("OK", [
            (b"1 (UID 100 FLAGS (\\Seen) BODY[] {10}", b"Subject: T\r\n\r\nBody"),
            (b"2 (UID 101 FLAGS () BODY[] {10}", b"Subject: T\r\n\r\nBody"),
        ])
        client = authenticated_client(fake_conn)
        mails = client.fetch_mails_by_uids("INBOX", ["100", "101"])
        assert isinstance(mails, list)

    def test_fetch_mails_by_uids_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.fetch_mails_by_uids("INBOX", ["100"])


# ===========================================================================
# Tests: fetch_attachment
# ===========================================================================

class TestFetchAttachment:
    def test_fetch_attachment_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.fetch_attachment("INBOX", "100", "file.txt")

    @staticmethod
    def _client_returning(raw_mail: bytes) -> ClientImap:
        client = authenticated_client(mock.MagicMock())
        client.select_mailbox = mock.MagicMock()
        client._exec_imap4_method = mock.MagicMock(return_value=(True, [(b"1 (RFC822 {1}", raw_mail)]))
        return client

    def test_fetch_attachment_invitation_without_filename(self):
        raw_mail = (b"Subject: Invitation\r\nContent-Type: text/calendar; method=REQUEST\r\n\r\n"
                    b"BEGIN:VCALENDAR\r\nUID:e34b3139-0bc6\r\nEND:VCALENDAR\r\n")
        payload, content_type = self._client_returning(raw_mail).fetch_attachment("INBOX", "148", "e34b3139-0bc6.ics")
        assert payload.startswith(b"BEGIN:VCALENDAR")
        assert content_type == "text/calendar"

    def test_fetch_attachment_invitation_name_on_mail_without_calendar_raises(self):
        raw_mail = b"Subject: Hello\r\nContent-Type: text/plain\r\n\r\nHello\r\n"
        with pytest.raises(RequestException):
            self._client_returning(raw_mail).fetch_attachment("INBOX", "148", "e34b3139-0bc6.ics")

    def test_fetch_attachment_other_uid_on_invitation_raises(self):
        raw_mail = (b"Subject: Invitation\r\nContent-Type: text/calendar; method=REQUEST\r\n\r\n"
                    b"BEGIN:VCALENDAR\r\nUID:e34b3139-0bc6\r\nEND:VCALENDAR\r\n")
        with pytest.raises(RequestException):
            self._client_returning(raw_mail).fetch_attachment("INBOX", "148", "other-uid.ics")


# ===========================================================================
# Tests: _parse_body_structure_for_attachment
# ===========================================================================

class TestParseBodyStructureForAttachment:
    def test_parse_body_structure_with_attachment(self):
        client = make_client()
        result = client._parse_body_structure_for_attachment(b'("text" "plain")')
        assert isinstance(result, dict)

    SMIME_SIGNED = (b'(("text" "plain" ("charset" "utf-8") NIL NIL "7bit" 236 10 NIL NIL NIL NIL)'
                    b'("application" "pkcs7-signature" ("name" "smime.p7s") NIL NIL "base64" 2270 NIL '
                    b'("attachment" ("filename" "smime.p7s")) NIL NIL) "signed" ("protocol" "application/pkcs7-signature" '
                    b'"micalg" "sha-256" "boundary" "----95EC") NIL NIL NIL)')
    SMIME_SIGNED_WITH_FILE = (b'((("text" "plain" ("charset" "utf-8") NIL NIL "7bit" 20 1 NIL NIL NIL NIL)'
                              b'("application" "pdf" ("name" "invoice.pdf") NIL NIL "base64" 5000 NIL '
                              b'("attachment" ("filename" "invoice.pdf")) NIL NIL) "mixed" ("boundary" "in") NIL NIL NIL)'
                              b'("application" "x-pkcs7-signature" ("name" "smime.p7s") NIL NIL "base64" 2270 NIL '
                              b'("attachment" ("filename" "smime.p7s")) NIL NIL) "signed" ("boundary" "out") NIL NIL NIL)')
    SMIME_ENCRYPTED = (b'("application" "pkcs7-mime" ("smime-type" "enveloped-data" "name" "smime.p7m") NIL NIL '
                       b'"base64" 5196 NIL ("attachment" ("filename" "smime.p7m")) NIL NIL)')
    PGP_SIGNED_WITH_KEY = (b'((("text" "plain" ("charset" "utf-8") NIL NIL "7bit" 334 9 NIL NIL NIL NIL)'
                           b'("application" "pgp-keys" ("name" "carol-public.asc") NIL NIL "7bit" 659 NIL '
                           b'("attachment" ("filename" "carol-public.asc")) NIL NIL) "mixed" ("boundary" "in") NIL NIL NIL)'
                           b'("application" "pgp-signature" ("name" "signature.asc") NIL "OpenPGP digital signature" "7bit" 257 NIL '
                           b'("attachment" ("filename" "signature.asc")) NIL NIL) "signed" ("boundary" "out") NIL NIL NIL)')

    @pytest.mark.parametrize("bodystructure, has_attachment, is_signed, is_encrypted", [
        (SMIME_SIGNED, False, True, False),
        (SMIME_SIGNED_WITH_FILE, True, True, False),
        (SMIME_ENCRYPTED, False, False, True),
        (PGP_SIGNED_WITH_KEY, True, True, False),
    ], ids=["smime-signed-only", "smime-signed-with-file", "smime-encrypted", "pgp-signed-with-key"])
    def test_signature_and_encrypted_parts_are_not_attachments(self, bodystructure, has_attachment, is_signed, is_encrypted):
        """smime.p7s, signature.asc and smime.p7m are sent as attachments but are not files of the user."""
        result = make_client()._parse_body_structure_for_attachment(bodystructure)
        assert result["has_attachment"] is has_attachment
        assert result["is_signed"] is is_signed
        assert result["is_encrypted"] is is_encrypted


# ===========================================================================
# Tests: get_quota (additional)
# ===========================================================================

class TestGetQuotaFull:
    def test_get_quota_not_supported_returns_none(self):
        fake_conn = FakeIMAPConnection()
        client = authenticated_client(fake_conn)
        client.capabilities = set()
        result = client.get_quota()
        assert result is None

    def test_get_quota_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.get_quota()


# ===========================================================================
# Tests: save_draft (additional)
# ===========================================================================

class TestSaveDraftFull:
    def test_save_draft_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        message = EmailMessage()
        with pytest.raises(BugException):
            client.save_draft(message)

    def test_save_draft_creates_missing_draft_folder(self):
        """Saving a draft when the Drafts folder does not exist creates it."""
        fake_conn = FakeIMAPConnection()
        fake_conn.append_response = ("OK", [b"[APPENDUID 1 42] Append completed."])
        client = authenticated_client(fake_conn)
        select_responses = iter([
            ("NO", [b"[NONEXISTENT] Mailbox doesn't exist: Drafts"]),
            ("OK", [b"0"]),
        ])
        message = EmailMessage()
        message["Subject"] = "Draft"
        with mock.patch.object(fake_conn, "select", side_effect=lambda *a, **k: next(select_responses)), \
             mock.patch.object(client, "fetch_mail", return_value={}) as mock_fetch:
            client.save_draft(message)
        assert '"Drafts"' in fake_conn.folders
        mock_fetch.assert_called_once_with("Drafts", "42")




# ===========================================================================
# Tests: delete_mail_permanently_from_folder_type (additional)
# ===========================================================================

class TestDeleteMailPermanentlyFromFolderTypeFull:
    def test_delete_mail_permanently_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client.delete_mail_permanently_from_folder_type(cs.MAIL_FOLDER_DRAFT, "100")


# ===========================================================================
# Tests: _is_folder_subscribed
# ===========================================================================

class TestIsFolderSubscribed:
    def test_is_folder_subscribed_true(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.lsub_response = ("OK", [b'(\\Subscribed) "." "INBOX"'])
        client = authenticated_client(fake_conn)
        result = client._is_folder_subscribed("INBOX")
        assert result is True

    def test_is_folder_subscribed_false(self):
        fake_conn = FakeIMAPConnection()
        fake_conn.lsub_response = ("OK", [])  # no subscribed folders
        client = authenticated_client(fake_conn)
        result = client._is_folder_subscribed("INBOX")
        assert result is False

    def test_is_folder_subscribed_not_authenticated_raises(self):
        client = make_client()
        client.connection = None
        with pytest.raises(BugException):
            client._is_folder_subscribed("INBOX")


class TestBuildSearchCriteria:
    """Tests for ClientImap.build_search_criteria, in particular the AND/OR operator."""

    def test_default_operator_is_and(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"subject": "Projet X", "from_": ["a@b.com"]}, deleted=False
        )
        assert criteria == '(NOT DELETED FROM "a@b.com" SUBJECT "Projet X")'

    def test_explicit_and_operator_same_as_default(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"operator": "AND", "subject": "Projet X", "from_": ["a@b.com"]}, deleted=False
        )
        assert criteria == '(NOT DELETED FROM "a@b.com" SUBJECT "Projet X")'

    def test_or_operator_combines_two_fields(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"operator": "OR", "subject": "Projet X", "from_": ["a@b.com"]}, deleted=False
        )
        assert criteria == '(NOT DELETED OR FROM "a@b.com" SUBJECT "Projet X")'

    def test_or_operator_combines_more_than_two_fields(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"operator": "OR", "subject": "Projet X", "from_": ["a@b.com"], "is_read": False},
            deleted=False,
        )
        assert criteria == '(NOT DELETED OR FROM "a@b.com" (OR SUBJECT "Projet X" UNSEEN))'

    def test_or_operator_with_single_field_has_no_or_keyword(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"operator": "OR", "subject": "Projet X"}, deleted=False
        )
        assert criteria == '(NOT DELETED SUBJECT "Projet X")'

    def test_deleted_true_applies_no_deleted_filter_regardless_of_operator(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"operator": "OR", "subject": "Projet X", "from_": ["a@b.com"]}, deleted=True
        )
        assert criteria == '(OR FROM "a@b.com" SUBJECT "Projet X")'

    def test_or_operator_combines_to_with_another_field(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"operator": "OR", "to": ["x@y.com"], "subject": "Projet X"},
            deleted=False,
        )
        assert criteria == (
            '(NOT DELETED OR (OR TO "x@y.com" CC "x@y.com") SUBJECT "Projet X")'
        )

    def test_to_field_matches_to_or_cc_header(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"to": ["x@y.com"]}, deleted=False
        )
        assert criteria == '(NOT DELETED (OR TO "x@y.com" CC "x@y.com"))'

    def test_bcc_field(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"bcc": ["x@y.com"]}, deleted=False
        )
        assert criteria == '(NOT DELETED BCC "x@y.com")'

    def test_from_field_multiple_addresses_are_ored(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"from_": ["a@b.com", "c@d.com"]}, deleted=False
        )
        assert criteria == '(NOT DELETED (OR FROM "a@b.com" FROM "c@d.com"))'

    def test_from_field_more_than_two_addresses_are_ored(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"from_": ["a@b.com", "c@d.com", "e@f.com"]}, deleted=False
        )
        assert criteria == (
            '(NOT DELETED (OR FROM "a@b.com" (OR FROM "c@d.com" FROM "e@f.com")))'
        )

    def test_to_field_multiple_addresses_are_ored(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"to": ["a@b.com", "c@d.com"]}, deleted=False
        )
        assert criteria == (
            '(NOT DELETED (OR (OR TO "a@b.com" CC "a@b.com") (OR TO "c@d.com" CC "c@d.com")))'
        )

    def test_bcc_field_multiple_addresses_are_ored(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"bcc": ["a@b.com", "c@d.com"]}, deleted=False
        )
        assert criteria == '(NOT DELETED (OR BCC "a@b.com" BCC "c@d.com"))'

    def test_labels_with_and_operator_require_every_label(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"labels": ["tutu", "toto", "tata"]}, deleted=False
        )
        assert criteria == '(NOT DELETED (KEYWORD "tutu" KEYWORD "toto" KEYWORD "tata"))'

    def test_labels_with_or_operator_match_any_label(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"operator": "OR", "labels": ["tutu", "toto", "tata"]}, deleted=False
        )
        assert criteria == (
            '(NOT DELETED (OR KEYWORD "tutu" (OR KEYWORD "toto" KEYWORD "tata")))'
        )

    def test_labels_with_or_operator_and_text_match_any_criterion(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"operator": "OR", "labels": ["tutu", "toto", "tata"], "text": "contrat urgent"},
            deleted=False,
        )
        assert criteria == (
            '(NOT DELETED OR TEXT "contrat urgent" '
            '(OR KEYWORD "tutu" (OR KEYWORD "toto" KEYWORD "tata")))'
        )

    def test_single_label_has_no_group(self):
        client = make_client()
        for operator in ("AND", "OR"):
            criteria = client.build_search_criteria(
                {"operator": operator, "labels": ["tutu"]}, deleted=False
            )
            assert criteria == '(NOT DELETED KEYWORD "tutu")'

    def test_labels_are_encoded_like_stored_tags(self):
        client = make_client()
        criteria = client.build_search_criteria(
            {"labels": ["très urgent"]}, deleted=False
        )
        assert criteria == f'(NOT DELETED KEYWORD "{encode_imap_tag("très urgent")}")'
        assert "très urgent" not in criteria

    def test_no_user_criteria_and_deleted_true_returns_all(self):
        client = make_client()
        assert client.build_search_criteria({}, deleted=True) == "ALL"

    def test_no_user_criteria_still_applies_not_deleted(self):
        client = make_client()
        assert client.build_search_criteria({}, deleted=False) == "(NOT DELETED)"


# ===========================================================================
# Tests: empty_folder
# ===========================================================================

class TestEmptyFolder:
    """Tests for the empty_folder method which permanently deletes all mails from a folder."""

    def test_empty_folder_success_with_mails(self):
        """Test successfully emptying a folder with mails."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])  # 5 mails in folder
        fake_conn.uid_response = ("OK", [b""])  # UID STORE success
        fake_conn.expunge_response = ("OK", [b"1", b"2", b"3", b"4", b"5"])  # 5 mails expunged
        fake_conn.list_response = ("OK", [])  # No subfolders

        client = authenticated_client(fake_conn)
        result = client.empty_folder("INBOX")

        assert result == 5
        # select_mailbox uses quote() so the stored mailbox will have quotes
        assert fake_conn.selected_mailbox == '"INBOX"'

    def test_empty_folder_success_empty_folder(self):
        """Test emptying a folder that is already empty."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"0"])  # 0 mails in folder
        fake_conn.list_response = ("OK", [])  # No subfolders

        client = authenticated_client(fake_conn)
        result = client.empty_folder("INBOX")

        assert result == 0
        # select_mailbox uses quote() so the stored mailbox will have quotes
        assert fake_conn.selected_mailbox == '"INBOX"'

    def test_empty_folder_with_subfolders(self):
        """Test emptying a folder also deletes its subfolders."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"10"])
        fake_conn.uid_response = ("OK", [b""])
        fake_conn.expunge_response = ("OK", [b"1", b"2", b"3", b"4", b"5"])
        # Simulate subfolders in the response
        fake_conn.list_response = ("OK", [
            b'(\\HasChildren) "." "INBOX.Subfolder1"',
            b'(\\HasNoChildren) "." "INBOX.Subfolder2"'
        ])

        client = authenticated_client(fake_conn)
        result = client.empty_folder("INBOX")

        assert result >= 5  # At least the expunged count

    def test_empty_folder_uid_store_fails(self):
        """Test empty_folder raises exception when UID STORE fails."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        fake_conn.uid_response = ("NO", [b""])  # UID STORE fails

        client = authenticated_client(fake_conn)

        with pytest.raises(RequestException, match="Failed to mark mails as deleted"):
            client.empty_folder("INBOX")

    def test_empty_folder_expunge_fails(self):
        """Test empty_folder raises exception when EXPUNGE fails."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"5"])
        fake_conn.uid_response = ("OK", [b""])  # UID STORE succeeds
        # Make expunge return something that will fail the 'if not success' check
        # The code at line 906 checks 'if not success' where success is the first element of tuple
        # Since imaplib returns ("OK", data) or ("NO", data), we need to ensure
        # that the code properly detects failure. Looking at empty_folder:905,
        # it calls self.connection.expunge() directly (not via _exec_imap4_method)
        # So it gets a raw tuple. The check 'if not success' means success must be falsy.
        # But "NO" is a truthy string. The code must handle it differently.
        # Actually, looking closer, the issue is that connection.expunge() directly 
        # returns the tuple, so we need to make the response tuple fail that check.
        # Since "if not success" will be "if not 'NO'" = False (because "NO" is truthy),
        # the exception won't be raised. This is a bug in the implementation or the test.
        # Let's check if maybe the code should use _exec_imap4_method instead.
        # For now, let's just verify that when expunge returns False-like value, it raises.
        fake_conn.expunge_response = ("NO", [b"Expunge failed"])

        client = authenticated_client(fake_conn)

        with pytest.raises(RequestException, match="Failed to expunge mailbox"):
            client.empty_folder("INBOX")

    def test_empty_folder_not_authenticated_raises(self):
        """Test empty_folder raises BugException when not authenticated."""
        client = make_client()
        client.connection = None
        client.authenticated = False

        with pytest.raises(BugException, match="Not authenticated"):
            client.empty_folder("INBOX")

    def test_empty_folder_with_special_characters_in_path(self):
        """Test emptying a folder with special characters in path."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"3"])
        fake_conn.uid_response = ("OK", [b""])
        fake_conn.expunge_response = ("OK", [b"1", b"2", b"3"])
        fake_conn.list_response = ("OK", [])

        client = authenticated_client(fake_conn)
        result = client.empty_folder("Folder.With.Dots")

        assert result == 3

    def test_empty_folder_with_large_number_of_mails(self):
        """Test emptying a folder with many mails."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"1000"])
        fake_conn.uid_response = ("OK", [b""])
        # Create many expunge responses
        expunge_responses = [str(i).encode() for i in range(1, 101)]  # Simulate 100 expunged
        fake_conn.expunge_response = ("OK", expunge_responses)
        fake_conn.list_response = ("OK", [])

        client = authenticated_client(fake_conn)
        result = client.empty_folder("INBOX")

        assert result == len(expunge_responses)

    def test_empty_folder_integration_with_delimiter(self):
        """Test empty_folder correctly handles folder paths with delimiters."""
        fake_conn = FakeIMAPConnection()
        fake_conn.select_response = ("OK", [b"2"])
        fake_conn.uid_response = ("OK", [b""])
        fake_conn.expunge_response = ("OK", [b"1", b"2"])
        fake_conn.list_response = ("OK", [])

        client = authenticated_client(fake_conn)
        client.default_delimiter = "/"
        result = client.empty_folder("parent/child")

        assert result == 2

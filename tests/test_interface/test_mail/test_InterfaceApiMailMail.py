# pylint: disable=invalid-sequence-index
from types import SimpleNamespace

import pytest

from app.auth.User import User
from app.interface.mail import InterfaceApiMailMail as interface_module
from app.interface.mail.InterfaceApiMailMail import InterfaceApiMailMail
from app.utils.exceptions import RequestException
from app.utils import errors as err
from app.utils.api.paginate_sort_filter import CollectionPaginateArgs


class InterfaceApiMailMailWithInjectedConf(InterfaceApiMailMail):
    """Subclass of InterfaceApiMailMail that allows injecting a mail_module directly for testing."""
    def __init__(self, mail_module):
        """Initialize with an injected mail_module for testing.
        
        Does not call the parent __init__ to avoid requiring all the parameters it needs.
        The mail_module is set directly so tests can inject a fake/mock module.
        """
        self.mail_module = mail_module  # noqa: SLF001


class FakeModuleMail:
    """
    Fake ModuleMail for testing InterfaceApiMailMail.
    All methods mirror the new ModuleMail signature where account_id is the first argument.
    """
    def __init__(self):
        # --- Memorisation des args pour vérification ---
        self.get_folder_mails_args = None
        self.get_mail_detail_args = None
        self.delete_mails_args = None
        self.get_mail_raw_args = None
        self.reply_mail_args = None
        self.forward_mail_args = None
        self.perform_mail_action_args = None

        # --- Résultats configurables par test ---
        self.get_folder_mails_result = ([{"uid": 1, "subject": "Test"}], 100)
        self.get_mail_detail_result = {
            "uid": 42,
            "subject": "Test Subject",
            "from": "john@example.com",
            "body": "Test body"
        }
        self.get_mail_raw_result = {"raw": "Raw email content"}
        self.reply_mail_result = {"reply": "Reply draft created"}
        self.forward_mail_result = {"forward": "Forward draft created"}
        self.perform_mail_action_result = {"action": "tag", "mail_uid": 42, "tags_added": ["Important"]}
        self.perform_mail_batch_action_args = None
        self.perform_mail_batch_action_result = {"action": "tag", "mail_uid": [42, 43], "tags_added": ["Important"]}

    def get_folder_mails(self, account_id, folder_name, collection_param, deleted=False, filters=None):
        """Fetch a list of mails from a folder."""
        self.get_folder_mails_args = (account_id, folder_name, collection_param.first_item, collection_param.last_item, deleted, filters)
        return self.get_folder_mails_result

    def get_mail_detail(self, account_id, folder_name, mail_uid, with_rights=False):
        """Fetch the details of a specific mail."""
        self.get_mail_detail_args = (account_id, folder_name, mail_uid)
        self.get_mail_detail_with_rights = with_rights
        return self.get_mail_detail_result

    def delete_mails(self, account_id, folder_name, mail_uid):
        """Delete a specific mail."""
        self.delete_mails_args = (account_id, folder_name, mail_uid)

    def get_mail_raw(self, account_id, folder_name, mail_uid):
        """Get raw mail content."""
        self.get_mail_raw_args = (account_id, folder_name, mail_uid)
        return self.get_mail_raw_result

    def reply_mail(self, account_id, folder_name, mail_uid):
        """Reply to a mail."""
        self.reply_mail_args = (account_id, folder_name, mail_uid)
        return self.reply_mail_result

    def forward_mail(self, account_id, folder_name, mail_uid):
        """Forward a mail."""
        self.forward_mail_args = (account_id, folder_name, mail_uid)
        return self.forward_mail_result

    def perform_mail_action(self, account_id, folder_name, mail_uid, action_data):
        """Perform an action on a mail."""
        self.perform_mail_action_args = (account_id, folder_name, mail_uid, action_data)
        return self.perform_mail_action_result

    def perform_mail_batch_action(self, account_id, folder_name, batch_action_data):
        """Perform an action on multiple mails at once."""
        self.perform_mail_batch_action_args = (account_id, folder_name, batch_action_data)
        return self.perform_mail_batch_action_result


def make_interface(fake_module):
    """
    Create an InterfaceApiMailMailWithInjectedConf with the given fake module.
    """
    return InterfaceApiMailMailWithInjectedConf(fake_module)

# ========== Tests for get_mail_list ==========

def test_get_mail_list_success():
    """Test fetching mail list for a valid account."""
    fake_module = FakeModuleMail()
    interface = make_interface(fake_module)

    total, result, status_code = interface.get_mail_list(account_id=0, folder_name="INBOX", collection_param=CollectionPaginateArgs(page=1, page_size=11))

    assert status_code == 200
    assert total == 100
    assert result["data"] == [{"uid": 1, "subject": "Test"}]
    assert fake_module.get_folder_mails_args == (0, "INBOX", 0, 10, False, None)


def test_get_mail_list_passes_filters_to_module():
    """Filters are passed as is to the module."""
    fake_module = FakeModuleMail()
    interface = make_interface(fake_module)

    interface.get_mail_list(account_id=0, folder_name="INBOX", collection_param=CollectionPaginateArgs(page=1, page_size=11),
                            deleted=True, filters=["unread", "attachments"])

    assert fake_module.get_folder_mails_args == (0, "INBOX", 0, 10, True, ["unread", "attachments"])

def test_get_mail_list_module_exception():
    """Test error handling when module raises RequestException."""
    fake_module = FakeModuleMail()
    fake_module.get_folder_mails = lambda *args: (_ for _ in ()).throw(RequestException("Connection failed", err.ERROR_IMAP_CONNECTION_FAILED))
    interface = make_interface(fake_module)

    total, result, status_code = interface.get_mail_list(account_id=0, folder_name="INBOX", collection_param=CollectionPaginateArgs(page=1, page_size=11))

    assert result["error_code"] == "S000311"
    assert status_code >= 500
    assert total == 0

# ========== Tests for get_mail_detail ==========

def test_get_mail_detail_success():
    """Test fetching mail details for a valid account."""
    fake_module = FakeModuleMail()
    interface = make_interface(fake_module)

    result, status_code = interface.get_mail_detail(account_id=0, folder_name="INBOX", mail_uid=42)

    assert status_code == 200
    assert result["data"]["uid"] == 42
    assert result["data"]["subject"] == "Test Subject"
    assert fake_module.get_mail_detail_args == (0, "INBOX", 42)
    assert fake_module.get_mail_detail_with_rights is True

def test_get_mail_detail_module_error():
    """Test error handling when mail detail fetch fails."""
    fake_module = FakeModuleMail()
    fake_module.get_mail_detail = lambda *args, **kwargs: (_ for _ in ()).throw(RequestException("Mail not found", err.ERROR_MAIL_UID_NOT_FOUND))
    interface = make_interface(fake_module)

    result, status_code = interface.get_mail_detail(account_id=0, folder_name="INBOX", mail_uid=999)

    assert result["error_code"] == "S000303"
    assert status_code == 404

# ========== Tests for the invitations of an opened mail ==========

def _open_invitation(monkeypatch, is_folder_owned, account_id="0", folder_name="INBOX", method="REQUEST"):
    """Open a mail holding an iMIP message; return the API answer and the payloads given to the calendar."""
    processed = []

    class FakeModuleCalendar:
        """Record the iMIP messages to process."""
        def __init__(self, _process_setting):
            pass

        def process_imip(self, calendar_user, ical_bytes, from_email):
            """Record the call."""
            processed.append((calendar_user.owner.uid, ical_bytes, from_email))

    monkeypatch.setattr(interface_module, "ModuleCalendar", FakeModuleCalendar)
    fake_module = FakeModuleMail()
    fake_module.is_folder_owned = is_folder_owned
    fake_module.get_mail_detail_result = {
        "uid": 42,
        "from": {"email": "client@example.com"},
        "mail_type": ["event"],
        "mail_type_data": [{"ics_content": f"METHOD:{method}"}],
    }
    interface = make_interface(fake_module)
    interface.process_setting = None
    interface.user = SimpleNamespace(uid="me")
    # A user source giving no alias (see InterfaceApiMailMail._user_with_aliases)
    interface.user_domain_settings = {}
    monkeypatch.setattr(
        interface_module.ModuleUserSource,
        "init_from_domain_settings",
        lambda settings: SimpleNamespace(get_contact_info_for_user=lambda user_auth, user_to_find: None),
    )
    return interface.get_mail_detail(account_id, folder_name, "42"), processed


@pytest.mark.parametrize("account_id", ["0", "external"])
def test_invitation_in_own_folder_is_processed(monkeypatch, account_id):
    """A mail of the user's own folders (main or external account) updates their calendar."""
    checked = []

    def is_folder_owned(*args):
        checked.append(args)
        return True

    (_, status_code), processed = _open_invitation(monkeypatch, is_folder_owned, account_id)

    assert status_code == 200
    assert checked == [(account_id, "INBOX")]
    assert processed == [("me", b"METHOD:REQUEST", "client@example.com")]


@pytest.mark.parametrize("method", ["REQUEST", "REPLY", "CANCEL"])
def test_invitation_in_shared_folder_is_not_processed(monkeypatch, method):
    """Reading a mail in a colleague's folder changes no calendar, the mail is still displayed."""
    (result, status_code), processed = _open_invitation(
        monkeypatch, lambda *_args: False, folder_name="shared/alice@example.org", method=method)

    assert status_code == 200
    assert result["data"]["uid"] == 42
    assert not processed


def test_invitation_folder_check_failure_still_displays_the_mail(monkeypatch):
    """If the folder's owner cannot be read, nothing is processed and the mail is displayed."""
    def is_folder_owned(*_args):
        raise RequestException("IMAP down", err.ERROR_IMAP_FAILED)

    (result, status_code), processed = _open_invitation(monkeypatch, is_folder_owned)

    assert status_code == 200
    assert result["data"]["uid"] == 42
    assert not processed


# ========== Tests for delete_mail ==========

def test_delete_mail_success():
    """Test deleting a mail for a valid account."""
    fake_module = FakeModuleMail()
    interface = make_interface(fake_module)

    result, status_code = interface.delete_mail(account_id=0, folder_name="INBOX", mail_uid=42)

    assert result == ""
    assert status_code == 204
    assert fake_module.delete_mails_args == (0, "INBOX", 42)

def test_delete_mail_module_error():
    """Test error handling when mail deletion fails."""
    fake_module = FakeModuleMail()
    fake_module.delete_mails = lambda *args: (_ for _ in ()).throw(RequestException("Cannot delete", err.ERROR_VALIDATION_ERROR))
    interface = make_interface(fake_module)

    result, status_code = interface.delete_mail(account_id=0, folder_name="INBOX", mail_uid=42)

    assert status_code == 400
    assert result["error_code"] == "S000300"

# ========== Tests for get_mail_raw ==========

def test_get_mail_raw_success():
    """Test fetching raw mail content for a valid account."""
    fake_module = FakeModuleMail()
    interface = make_interface(fake_module)

    result, status_code = interface.get_mail_raw(account_id=0, folder_name="INBOX", mail_uid=42)

    assert status_code == 200
    assert result["data"]["raw"] == "Raw email content"
    assert fake_module.get_mail_raw_args == (0, "INBOX", 42)

def test_get_mail_raw_module_error():
    """Test error handling when raw mail fetch fails."""
    fake_module = FakeModuleMail()
    fake_module.get_mail_raw = lambda *args: (_ for _ in ()).throw(RequestException("Cannot fetch raw", err.ERROR_VALIDATION_ERROR))
    interface = make_interface(fake_module)

    result, status_code = interface.get_mail_raw(account_id=0, folder_name="INBOX", mail_uid=42)

    assert result["error_code"] == "S000300"
    assert status_code == 400

# ========== Tests for reply_mail ==========

def test_reply_mail_success():
    """Test replying to a mail for a valid account."""
    fake_module = FakeModuleMail()
    interface = make_interface(fake_module)

    result, status_code = interface.reply_mail(account_id=0, folder_name="INBOX", mail_uid=42)

    assert status_code == 200
    assert result["data"]["reply"] == "Reply draft created"
    assert fake_module.reply_mail_args == (0, "INBOX", 42)


def test_reply_mail_module_error():
    """Test error handling when replying to mail fails."""
    fake_module = FakeModuleMail()
    fake_module.reply_mail = lambda *args: (_ for _ in ()).throw(RequestException("Cannot reply", err.ERROR_VALIDATION_ERROR))
    interface = make_interface(fake_module)

    result, status_code = interface.reply_mail(account_id=0, folder_name="INBOX", mail_uid=42)

    assert result["error_code"] == "S000300"
    assert status_code == 400


# ========== Tests for mail_action ==========

def test_mail_action_tag_success():
    """Test tagging a mail for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_action_result = {"action": "tag", "mail_uid": 42, "tags_added": ["Important"]}
    interface = make_interface(fake_module)

    action_data = {"action": "tag", "data": ["Important"]}
    result, status_code = interface.mail_action(account_id=0, folder_name="INBOX", mail_uid=42, action_data=action_data)

    assert status_code == 200
    assert result["data"]["action"] == "tag"
    assert result["data"]["mail_uid"] == 42
    assert result["data"]["tags_added"] == ["Important"]
    assert fake_module.perform_mail_action_args == (0, "INBOX", 42, action_data)


def test_mail_action_untag_success():
    """Test untagging a mail for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_action_result = {"action": "untag", "mail_uid": 42, "tags_removed": ["Important"]}
    interface = make_interface(fake_module)

    action_data = {"action": "untag", "data": ["Important"]}
    result, status_code = interface.mail_action(account_id=0, folder_name="INBOX", mail_uid=42, action_data=action_data)

    assert status_code == 200
    assert result["data"]["action"] == "untag"
    assert result["data"]["tags_removed"] == ["Important"]


def test_mail_action_move_success():
    """Test moving a mail for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_action_result = {"action": "move", "mail_uid": 42, "from_folder": "INBOX", "to_folder": "Archive"}
    interface = make_interface(fake_module)

    action_data = {"action": "move", "data": "Archive"}
    result, status_code = interface.mail_action(account_id=0, folder_name="INBOX", mail_uid=42, action_data=action_data)

    assert status_code == 200
    assert result["data"]["action"] == "move"
    assert result["data"]["to_folder"] == "Archive"


def test_mail_action_spam_success():
    """Test marking a mail as spam for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_action_result = {"action": "spam", "mail_uid": 42, "moved_to": "Junk"}
    interface = make_interface(fake_module)

    action_data = {"action": "spam"}
    result, status_code = interface.mail_action(account_id=0, folder_name="INBOX", mail_uid=42, action_data=action_data)

    assert status_code == 200
    assert result["data"]["action"] == "spam"
    assert result["data"]["moved_to"] == "Junk"


def test_mail_action_ham_success():
    """Test marking a mail as ham for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_action_result = {"action": "ham", "mail_uid": 42, "moved_to": "INBOX"}
    interface = make_interface(fake_module)

    action_data = {"action": "ham"}
    result, status_code = interface.mail_action(account_id=0, folder_name="Junk", mail_uid=42, action_data=action_data)

    assert status_code == 200
    assert result["data"]["action"] == "ham"
    assert result["data"]["moved_to"] == "INBOX"


def test_mail_action_copy_success():
    """Test copying a mail for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_action_result = {"action": "copy", "mail_uid": 42, "from_folder": "INBOX", "to_folder": "Archive"}
    interface = make_interface(fake_module)

    action_data = {"action": "copy", "data": "Archive"}
    result, status_code = interface.mail_action(account_id=0, folder_name="INBOX", mail_uid=42, action_data=action_data)

    assert status_code == 200
    assert result["data"]["action"] == "copy"
    assert result["data"]["to_folder"] == "Archive"


def test_mail_action_invalid_action():
    """Test error handling for invalid action."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_action = lambda *args: (_ for _ in ()).throw(
        RequestException("Invalid action: unknown", err.ERROR_INVALID_ACTION)
    )
    interface = make_interface(fake_module)

    action_data = {"action": "unknown"}
    result, status_code = interface.mail_action(account_id=0, folder_name="INBOX", mail_uid=42, action_data=action_data)

    assert status_code == 400
    assert result["error_code"] == "S000309"


def test_mail_action_module_error():
    """Test error handling when module raises RequestException."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_action = lambda *args: (_ for _ in ()).throw(
        RequestException("Action failed", err.ERROR_VALIDATION_ERROR)
    )
    interface = make_interface(fake_module)

    action_data = {"action": "tag", "data": ["Important"]}
    result, status_code = interface.mail_action(account_id=0, folder_name="INBOX", mail_uid=42, action_data=action_data)

    assert status_code == 400
    assert result["error_code"] == "S000300"

# ========== Tests for mail_batch_action ==========

def test_mail_batch_action_tag_success():
    """Test batch-tagging multiple mails for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_batch_action_result = {"action": "tag", "mail_uid": [42, 43], "tags_added": ["Important"]}
    interface = make_interface(fake_module)

    batch_action_data = {"uids": [42, 43], "action": "tag", "data": ["Important"]}
    result, status_code = interface.mail_batch_action(account_id=0, folder_name="INBOX", batch_action_data=batch_action_data)

    assert status_code == 200
    assert result["data"]["action"] == "tag"
    assert result["data"]["mail_uid"] == [42, 43]
    assert result["data"]["tags_added"] == ["Important"]
    assert fake_module.perform_mail_batch_action_args == (0, "INBOX", batch_action_data)


def test_mail_batch_action_untag_success():
    """Test batch-untagging multiple mails for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_batch_action_result = {"action": "untag", "mail_uid": [42, 43], "tags_removed": ["Important"]}
    interface = make_interface(fake_module)

    batch_action_data = {"uids": [42, 43], "action": "untag", "data": ["Important"]}
    result, status_code = interface.mail_batch_action(account_id=0, folder_name="INBOX", batch_action_data=batch_action_data)

    assert status_code == 200
    assert result["data"]["action"] == "untag"
    assert result["data"]["tags_removed"] == ["Important"]


def test_mail_batch_action_move_success():
    """Test batch-moving multiple mails for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_batch_action_result = {
        "action": "move", "mail_uid": [42, 43], "from_folder": "INBOX", "to_folder": "Archive"
    }
    interface = make_interface(fake_module)

    batch_action_data = {"uids": [42, 43], "action": "move", "data": "Archive"}
    result, status_code = interface.mail_batch_action(account_id=0, folder_name="INBOX", batch_action_data=batch_action_data)

    assert status_code == 200
    assert result["data"]["action"] == "move"
    assert result["data"]["to_folder"] == "Archive"


def test_mail_batch_action_spam_success():
    """Test batch-marking multiple mails as spam for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_batch_action_result = {"action": "spam", "mail_uid": [42, 43], "moved_to": "Junk"}
    interface = make_interface(fake_module)

    batch_action_data = {"uids": [42, 43], "action": "spam"}
    result, status_code = interface.mail_batch_action(account_id=0, folder_name="INBOX", batch_action_data=batch_action_data)

    assert status_code == 200
    assert result["data"]["action"] == "spam"
    assert result["data"]["moved_to"] == "Junk"


def test_mail_batch_action_ham_success():
    """Test batch-marking multiple mails as ham for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_batch_action_result = {"action": "ham", "mail_uid": [42, 43], "moved_to": "INBOX"}
    interface = make_interface(fake_module)

    batch_action_data = {"uids": [42, 43], "action": "ham"}
    result, status_code = interface.mail_batch_action(account_id=0, folder_name="Junk", batch_action_data=batch_action_data)

    assert status_code == 200
    assert result["data"]["action"] == "ham"
    assert result["data"]["moved_to"] == "INBOX"


def test_mail_batch_action_copy_success():
    """Test batch-copying multiple mails for a valid account."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_batch_action_result = {
        "action": "copy", "mail_uid": [42, 43], "from_folder": "INBOX", "to_folder": "Archive"
    }
    interface = make_interface(fake_module)

    batch_action_data = {"uids": [42, 43], "action": "copy", "data": "Archive"}
    result, status_code = interface.mail_batch_action(account_id=0, folder_name="INBOX", batch_action_data=batch_action_data)

    assert status_code == 200
    assert result["data"]["action"] == "copy"
    assert result["data"]["to_folder"] == "Archive"


def test_mail_batch_action_invalid_action():
    """Test error handling for invalid batch action."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_batch_action = lambda *args: (_ for _ in ()).throw(
        RequestException("Invalid action: unknown", err.ERROR_INVALID_ACTION)
    )
    interface = make_interface(fake_module)

    batch_action_data = {"uids": [42, 43], "action": "unknown"}
    result, status_code = interface.mail_batch_action(account_id=0, folder_name="INBOX", batch_action_data=batch_action_data)

    assert status_code == 400
    assert result["error_code"] == "S000309"


def test_mail_batch_action_module_error():
    """Test error handling when module raises RequestException."""
    fake_module = FakeModuleMail()
    fake_module.perform_mail_batch_action = lambda *args: (_ for _ in ()).throw(
        RequestException("Action failed", err.ERROR_VALIDATION_ERROR)
    )
    interface = make_interface(fake_module)

    batch_action_data = {"uids": [42, 43], "action": "tag", "data": ["Important"]}
    result, status_code = interface.mail_batch_action(account_id=0, folder_name="INBOX", batch_action_data=batch_action_data)

    assert status_code == 400
    assert result["error_code"] == "S000300"



def test_download_mail_success():
    """Test downloading a mail as .eml format."""
    from io import BytesIO
    fake_module = FakeModuleMail()
    mail_content = BytesIO(b"From: test@example.com\nTo: user@example.com\nSubject: Test")
    fake_module.download_mail = lambda *args: mail_content
    interface = make_interface(fake_module)

    result = interface.download_mail(account_id=0, folder_name="INBOX", mail_uid=42, download_format="eml")

    assert isinstance(result, BytesIO)
    assert result.getvalue() == b"From: test@example.com\nTo: user@example.com\nSubject: Test"


def test_download_mail_zip_format():
    """Test downloading a mail as .zip format."""
    from io import BytesIO
    fake_module = FakeModuleMail()
    mail_content = BytesIO(b"PK\x03\x04")  # ZIP file signature
    fake_module.download_mail = lambda *args: mail_content
    interface = make_interface(fake_module)

    result = interface.download_mail(account_id=0, folder_name="INBOX", mail_uid=42, download_format="zip")

    assert isinstance(result, BytesIO)


def test_download_mail_module_error():
    """Test error handling when mail download fails."""
    fake_module = FakeModuleMail()
    fake_module.download_mail = lambda *args: (_ for _ in ()).throw(
        RequestException("Cannot download", err.ERROR_VALIDATION_ERROR)
    )
    interface = make_interface(fake_module)

    result = interface.download_mail(account_id=0, folder_name="INBOX", mail_uid=42, download_format="eml")

    assert isinstance(result, tuple)
    assert result[1] == 400
    assert result[0]["error_code"] == "S000300"


def test_download_mails_success():
    """Test downloading several mails of a folder as a zip."""
    from io import BytesIO
    fake_module = FakeModuleMail()
    calls = []
    zip_content = BytesIO(b"PK\x03\x04")
    fake_module.download_mails = lambda *args, **kwargs: calls.append((args, kwargs)) or zip_content
    interface = make_interface(fake_module)

    result = interface.download_mails(account_id=0, folder_name="INBOX", mail_uids=[42, 43])

    assert result is zip_content
    assert calls == [((0, {"INBOX": [42, 43]}), {"folder_subdirs": False})]


def test_download_mails_module_error():
    """Test error handling when the batch mail download fails."""
    fake_module = FakeModuleMail()
    fake_module.download_mails = lambda *args, **kwargs: (_ for _ in ()).throw(
        RequestException("Cannot download", err.ERROR_VALIDATION_ERROR)
    )
    interface = make_interface(fake_module)

    result = interface.download_mails(account_id=0, folder_name="INBOX", mail_uids=[42, 43])

    assert isinstance(result, tuple)
    assert result[1] == 400
    assert result[0]["error_code"] == "S000300"

# ========== Tests for download_attachment ==========

def test_download_attachment_success():
    """Test downloading an attachment from a mail."""
    fake_module = FakeModuleMail()
    fake_module.download_attachment = lambda *args: (b"attachment_content", "application/pdf")
    interface = make_interface(fake_module)

    result = interface.download_attachment(account_id=0, folder_name="INBOX", mail_uid=42, filename="document.pdf")

    assert isinstance(result, tuple)
    assert result[0] == b"attachment_content"
    assert result[1] == "application/pdf"


def test_download_attachment_not_found():
    """Test error handling when attachment is not found."""
    fake_module = FakeModuleMail()
    fake_module.download_attachment = lambda *args: (_ for _ in ()).throw(
        RequestException("Attachment not found", err.ERROR_VALIDATION_ERROR)
    )
    interface = make_interface(fake_module)

    result = interface.download_attachment(account_id=0, folder_name="INBOX", mail_uid=42, filename="missing.pdf")

    assert isinstance(result, tuple)
    assert result[1] == 400
    assert result[0]["error_code"] == "S000300"


def test_download_attachment_module_error():
    """Test error handling when download fails."""
    fake_module = FakeModuleMail()
    fake_module.download_attachment = lambda *args: (_ for _ in ()).throw(
        RequestException("Download failed", err.ERROR_VALIDATION_ERROR)
    )
    interface = make_interface(fake_module)

    result = interface.download_attachment(account_id=0, folder_name="INBOX", mail_uid=42, filename="file.txt")

    assert isinstance(result, tuple)
    assert result[1] == 400


# ========== Tests for open_mail_for_edit ==========

def test_open_mail_for_edit_success():
    """Test opening a mail for editing."""
    fake_module = FakeModuleMail()
    fake_module.open_mail_for_edit = lambda *args: {"draft_key": "draft_123", "subject": "Test", "body": "Test body"}
    interface = make_interface(fake_module)

    result, status_code = interface.open_mail_for_edit(account_id=0, folder_name="INBOX", mail_uid=42)

    assert status_code == 200
    assert result["data"]["draft_key"] == "draft_123"
    assert result["data"]["subject"] == "Test"


def test_open_mail_for_edit_not_found():
    """Test error handling when mail is not found."""
    fake_module = FakeModuleMail()
    fake_module.open_mail_for_edit = lambda *args: (_ for _ in ()).throw(
        RequestException("Mail not found", err.ERROR_MAIL_UID_NOT_FOUND)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.open_mail_for_edit(account_id=0, folder_name="INBOX", mail_uid=999)

    assert status_code == 404
    assert result["error_code"] == "S000303"


def test_open_mail_for_edit_module_error():
    """Test error handling when opening mail for edit fails."""
    fake_module = FakeModuleMail()
    fake_module.open_mail_for_edit = lambda *args: (_ for _ in ()).throw(
        RequestException("Cannot open", err.ERROR_VALIDATION_ERROR)
    )
    interface = make_interface(fake_module)

    result, status_code = interface.open_mail_for_edit(account_id=0, folder_name="INBOX", mail_uid=42)

    assert status_code == 400
    assert result["error_code"] == "S000300"


# ========== Tests for the calendar part of an opened mail ==========

class FakeUserSource:
    """Finds the user in its user source with an alias."""
    def get_contact_info_for_user(self, user_auth, user_to_find):
        user_to_find.source_id = "users"
        user_to_find.mail = user_auth.mail
        user_to_find.extra_mail = ["alias@example.org"]


class RecordingCalendar:
    calendar_users = []

    def __init__(self, process_setting):
        pass

    def process_imip(self, calendar_user, ical_bytes, from_email):
        RecordingCalendar.calendar_users.append(calendar_user)


def test_get_mail_detail_gives_the_aliases_to_the_calendar(monkeypatch):
    # The session keeps no alias, and the organizer of an event answered may be one of them
    fake_module = FakeModuleMail()
    fake_module.is_folder_owned = lambda *_args: True
    fake_module.get_mail_detail_result = {
        "uid": 42, "mail_type": ["event"], "mail_type_data": [{"ics_content": "BEGIN:VCALENDAR"}],
        "from": {"email": "attendee@example.org"},
    }
    interface = make_interface(fake_module)
    interface.user = User("user@example.org", "secret")
    interface.user.mail = "user@example.org"
    interface.user_domain_settings = {}
    interface.process_setting = None
    monkeypatch.setattr(
        interface_module.ModuleUserSource, "init_from_domain_settings", lambda settings: FakeUserSource()
    )
    monkeypatch.setattr(interface_module, "ModuleCalendar", RecordingCalendar)
    RecordingCalendar.calendar_users = []

    interface.get_mail_detail(account_id=0, folder_name="INBOX", mail_uid=42)

    owner = RecordingCalendar.calendar_users[0].owner
    assert (owner.mail, owner.extra_mail, owner.password) == ("user@example.org", ["alias@example.org"], "secret")
    assert interface.user.extra_mail == []

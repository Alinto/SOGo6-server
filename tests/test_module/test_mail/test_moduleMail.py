"""
Tests unitaires pour ModuleMail (Module layer).
Ces tests utilisent un fake ClientMailServer pour tester la logique mtier du module.
"""
import pytest
from email import message_from_bytes
from email.policy import default as default_policy
from io import BytesIO
from unittest.mock import MagicMock
from app.module.mail.ModuleMail import ModuleMail
from app.utils import errors as err
from app.utils.exceptions import RequestException
from app.utils.api.paginate_sort_filter import CollectionPaginateArgs
from app.factory.share.shareMailFolder import FOLDER_PERMISSION_CODE_TO_RIGHT


ACCOUNT_ID = "default"
MAIN_ACCOUNT_ID = "0"


class FakeClientMailServer:
    """Fake ClientMailServer for testing ModuleMail."""

    def __init__(self):
        # Configurable results
        self.list_folders_result = [
            {'name': 'INBOX', 'path': 'INBOX'},
            {'name': 'Sent', 'path': 'Sent'}
        ]
        self.get_one_folder_result = {
            'name': 'INBOX',
            'path': 'INBOX',
            'type': 'inbox',
            'subscribed': 1,
            'children': []
        }
        self.create_folder_result = None   # None = success, Exception instance = raises
        self.delete_folder_result = None
        self.expunge_folder_result = 5
        self.purge_folder_result = 10
        self.empty_folder_result = 0
        self.fetch_mail_result = None   # set per test
        self.fetch_mail_raw_result = 'Subject: Test\r\n\r\nBody'
        self.get_acl_result = [('user1@example.com', {'userCanViewFolder': 1})]
        self.get_acl_raw_result = [('user1@example.com', 'lr')]
        self.folder_owner = None  # login of the user who shared the folder
        self.folder_owned = True   # False = the folder was shared with the user (other users namespace)

        # Call tracking
        self.create_folder_calls = []
        self.delete_folder_calls = []
        self.copy_mail_to_mailbox_calls = []
        self.move_mail_to_mailbox_calls = []
        self.add_flags_calls = []
        self.remove_flags_calls = []
        self.delete_mails_by_uid_calls = []
        self.expunge_folder_calls = []
        self.set_acl_calls = []
        self.delete_acl_calls = []
        self.set_acl_raw_calls = []
        self.fetch_mails_raw_calls = []

    # ---- folder methods ----

    def list_folders(self, with_rights=False):
        self.list_folders_with_rights = with_rights
        return self.list_folders_result

    def get_one_folder(self, folder_path):
        return self.get_one_folder_result

    def is_folder_owned(self, folder_path):
        return self.folder_owned

    def get_folder_owner(self, folder_path):
        return self.folder_owner

    def get_folder_with_subfolders(self, folder_path, include_subfolders=True):
        """Return the given folder path, optionally followed by the paths of all its subfolders.
        
        For the fake client, this just returns [folder_path] unless specific subfolders
        are configured in the test via get_folder_with_subfolders_result.
        
        :param folder_path: The folder to start from
        :type folder_path: str
        :param include_subfolders: If True, also list every subfolder below folder_path
        :type include_subfolders: bool
        :return: List of folder paths
        :rtype: list[str]
        """
        if hasattr(self, 'get_folder_with_subfolders_result'):
            return self.get_folder_with_subfolders_result
        # Default: just return the folder itself
        return [folder_path]

    def create_folder(self, folder_name, parent_path=None):
        self.create_folder_calls.append((folder_name, parent_path))
        if self.create_folder_result is not None:
            raise self.create_folder_result
        return folder_name  # returns the new folder path

    def delete_folder(self, folder_path, do_children=True):
        self.delete_folder_calls.append((folder_path, do_children))
        if self.delete_folder_result is not None:
            raise self.delete_folder_result

    def expunge_folder(self, folder_path, do_children=True):
        self.expunge_folder_calls.append((folder_path, do_children))
        return self.expunge_folder_result

    def purge_folder(self, folder_path, before_date=None, do_children=False, permanently=False):
        return self.purge_folder_result

    # ---- mail methods ----

    def fetch_all_mails_with_content(self, folder_name, number_of_mails, offset=0, deleted=False):
        """Returns an iterator: first item has {'nb_mails': int}, then mail dicts."""
        yield {'nb_mails': 0}

    def fetch_mail(self, folder_name, mail_uid):
        if self.fetch_mail_result is not None:
            return self.fetch_mail_result
        return {
            'uid': str(mail_uid),
            'mail': _make_email_message(),
            'flags': {
                'seen': False,
                'flagged': False,
                'answered': False,
                'forwarded': False,
                'deleted': False,
                'all': []
            },
            'size': 100
        }

    def fetch_mail_raw(self, folder_name, mail_uid):
        return self.fetch_mail_raw_result

    def fetch_mails_raw(self, folder_name, mail_uids):
        self.fetch_mails_raw_calls.append((folder_name, mail_uids))
        return {uid: self.fetch_mail_raw_result.encode() for uid in mail_uids}

    def delete_mails_by_uid(self, folder_path, mail_uids, move_to_trash=True, permanently=True):
        self.delete_mails_by_uid_calls.append((folder_path, mail_uids))

    def copy_mail_to_mailbox(self, src_folder, mail_uid, dest_folder, create_dest=False):
        self.copy_mail_to_mailbox_calls.append((src_folder, mail_uid, dest_folder))

    def move_mail_to_mailbox(self, src_folder, mail_uid, dest_folder, create_dest=False):
        self.move_mail_to_mailbox_calls.append((src_folder, mail_uid, dest_folder))

    def add_flags_to_mail(self, folder_name, mail_uid, flags):
        self.add_flags_calls.append((folder_name, mail_uid, flags))

    def remove_flags_to_mail(self, folder_name, mail_uid, flags):
        self.remove_flags_calls.append((folder_name, mail_uid, flags))

    def get_folder_uid_range(self, folder_path):
        return getattr(self, 'get_folder_uid_range_result', "1:4391")

    # ---- ACL methods ----

    def get_acl(self, folder_path):
        return self.get_acl_result

    def set_acl(self, folder_path, identifier, rights):
        self.set_acl_calls.append((folder_path, identifier, rights))

    def delete_acl(self, folder_name, identifier):
        """Delete ACL for a folder."""
        self.delete_acl_calls.append((folder_name, identifier))
        self.get_acl_raw_result = [(ident, rights) for ident, rights in self.get_acl_raw_result if ident != identifier]

    def get_acl_raw(self, folder_path):
        """Get the raw IMAP ACL for a folder (no SOGo rights conversion)."""
        return self.get_acl_raw_result

    def set_acl_raw(self, folder_path, identifier, imap_rights):
        """Set the raw IMAP ACL rights string for identifier on folder (no SOGo rights conversion)."""
        self.set_acl_raw_calls.append((folder_path, identifier, imap_rights))
        self.get_acl_raw_result = [(ident, rights) for ident, rights in self.get_acl_raw_result if ident != identifier]
        self.get_acl_raw_result.append((identifier, imap_rights))

    def get_mail_uids_before_date(self, mailbox, before_date=None, exclude_deleted=True):
        """Get mail UIDs in a mailbox before a certain date."""
        if before_date:
            return [1, 2, 3]
        return [1, 2, 3, 4, 5]

    def delete_mail_by_uid(self, mailbox, mail_uid):
        """Delete a mail by its UID."""
        self.delete_mails_by_uid_calls.append((mailbox, mail_uid))

    def is_folder_in_trash(self, folder_name):
        """Check if a folder is within the Trash folder hierarchy."""
        if not folder_name:
            return False
        folder_lower = folder_name.lower()
        return folder_lower == 'trash' or folder_lower.startswith('trash/')

    def list_mailboxes_detailed(self):
        """Return detailed mailbox list."""
        return [
            {'name': 'INBOX', 'path': 'INBOX'},
            {'name': 'Sent', 'path': 'Sent'}
        ]

    def fetch_all_mails_without_content(self, mailbox, number_of_mails, offset=0, deleted=False, sort_by=None, sort_order=None, search_params=None):
        """Fetch all mails from a mailbox without content (used by get_folder_mails)."""
        yield {'nb_mails': 0}

    def fetch_attachment(self, folder_name, mail_uid, filename):
        """Fetch an attachment from a mail."""
        return (b"attachment data", "application/octet-stream")

    def delete_mail_permanently_from_folder_type(self, folder_type, uid):
        """Delete a mail permanently from a folder type."""
        pass

    def get_my_rights_raw_for_folders(self, folder_paths):
        """Return the raw rights per folder, from my_rights_by_folder (default: owner of all)."""
        self.get_my_rights_raw_for_folders_calls = getattr(self, 'get_my_rights_raw_for_folders_calls', [])
        self.get_my_rights_raw_for_folders_calls.append(list(folder_paths))
        rights = getattr(self, 'my_rights_by_folder', {})
        return {path: rights.get(path, "lrswipkxtea") for path in dict.fromkeys(folder_paths)}

    def search_mails_with_content(self, folders, criteria):
        """Search mails with full content across folders. Yields (folder_path, mail_dict)."""
        return iter(self.search_mails_result if hasattr(self, 'search_mails_result') else [])

    def search_mails_without_content(self, folders, criteria):
        """Search mails without body content across folders. Yields (folder_path, mail_dict)."""
        return iter(self.search_mails_result if hasattr(self, 'search_mails_result') else [])

    def build_search_criteria(self, search_params, deleted):
        """Build search criteria from params (simplified for fake client).

        This is called by ModuleMail to convert generic search params into
        protocol-specific criteria. The fake implementation just returns
        a simple string representation.
        """
        from datetime import datetime

        # For the fake client, we just build a simple string
        # In reality, this would be IMAP-specific syntax
        criteria_parts = []

        if search_params.get("text"):
            criteria_parts.append(f"TEXT:{search_params['text']}")

        if search_params.get("from"):
            criteria_parts.append(f"FROM:{search_params['from']}")

        if search_params.get("to"):
            criteria_parts.append(f"TO:{search_params['to']}")

        if search_params.get("subject"):
            criteria_parts.append(f"SUBJECT:{search_params['subject']}")

        if search_params.get("date_range"):
            dr = search_params["date_range"]
            if dr.get("start"):
                # Validate start date format (YYYY-MM-DD)
                try:
                    datetime.strptime(dr['start'], '%Y-%m-%d')
                except ValueError:
                    raise RequestException(f"Invalid start date format: {dr['start']}, expected YYYY-MM-DD")
                criteria_parts.append(f"SINCE:{dr['start']}")
            if dr.get("end"):
                # Validate end date format (YYYY-MM-DD)
                try:
                    datetime.strptime(dr['end'], '%Y-%m-%d')
                except ValueError:
                    raise RequestException(f"Invalid end date format: {dr['end']}, expected YYYY-MM-DD")
                criteria_parts.append(f"BEFORE:{dr['end']}")
        
        if not deleted:
            criteria_parts.append("NOT_DELETED")

        return " ".join(criteria_parts) if criteria_parts else "ALL"

    @staticmethod
    def parse_fields_param(fields, fields_action):
        """Parse the generic "fields"/"fields_action" query params into flags.

        This is a static method from ClientMailServer base class that handles:
        - "contents": whether to fetch mail content (heavy operation)
        """
        from app.utils import constants as cs

        requested = set(fields.split(",")) if fields else set()

        if not requested:
            return {"with_content": True}

        if fields_action == "include":
            with_content = cs.MAIL_FIELD_CONTENTS in requested
        else:
            with_content = cs.MAIL_FIELD_CONTENTS not in requested

        return {"with_content": with_content}

    def empty_folder(self, folder_path):
        """Empty a folder by permanently deleting all mails."""
        return self.empty_folder_result


def _make_email_message(subject='Test', from_='sender@example.com',
                         to='recipient@example.com',
                         date='Mon, 1 Jan 2024 10:00:00 +0000',
                         body='Body content'):
    """Build a minimal email.message.Message for parsing."""
    from email.message import Message
    msg = Message()
    msg['Subject'] = subject
    msg['From'] = from_
    msg['To'] = to
    msg['Date'] = date
    msg.set_payload(body)
    msg.set_type('text/plain')
    return msg


def _make_module(monkeypatch, fake_client=None):
    """Create a ModuleMail with mocked User/MailSettings and patched _open_client_for."""
    if fake_client is None:
        fake_client = FakeClientMailServer()

    mock_user = MagicMock()
    mock_user.login_mail_server = 'user@example.com'
    mock_user.uid = 'test_user_123'
    mock_user.profile.preferences.get.return_value = {}
    mock_mail_settings = MagicMock()
    mock_process_setting = MagicMock()

    module = ModuleMail(user=mock_user, mail_settings=mock_mail_settings, process_setting=mock_process_setting)
    # Patch _open_client_for to always return our fake client
    monkeypatch.setattr(module, '_open_client_for', lambda account_id, do_login=True: fake_client)
    # Patch _get_db to return a mock DB client
    mock_db = MagicMock()
    monkeypatch.setattr(module, '_get_db', lambda: mock_db)
    return module, fake_client


class FakeShare:
    """Fake ShareMailFolder for testing ModuleMail's sogo6_acl (type='folder') mirror."""

    def __init__(self):
        self.entries = {}  # (key, to_user) -> AclEntry
        self.add_permissions_calls = []
        self.remove_permissions_calls = []

    def get_permissions(self, key):
        return [entry for (stored_key, _), entry in self.entries.items() if stored_key == key]

    def add_permissions(self, for_user, on_key, owner, rights):
        self.add_permissions_calls.append((for_user, on_key, owner, rights))
        self.entries[(on_key, for_user)] = AclEntry(
            resource_type="folder", key=on_key, owner=owner, to_user=for_user, rights=rights,
        )

    def remove_permissions(self, for_user, on_key):
        self.remove_permissions_calls.append((for_user, on_key))
        self.entries.pop((on_key, for_user), None)


def _make_share(monkeypatch, module):
    """Patch module._get_share to return a fresh FakeShare, and return it for assertions."""
    fake_share = FakeShare()
    monkeypatch.setattr(module, '_get_share', lambda: fake_share)
    return fake_share


# ========== Tests for initialization ==========

def test_module_init_success():
    """Test ModuleMail initialization with valid mocked objects."""
    mock_user = MagicMock()
    mock_mail_settings = MagicMock()
    module = ModuleMail(user=mock_user, mail_settings=mock_mail_settings, process_setting=MagicMock())
    assert module.user is mock_user
    assert module.mail_settings is mock_mail_settings


def test_module_init_without_user_raises():
    """Test ModuleMail initialization without arguments raises TypeError."""
    with pytest.raises(TypeError):
        ModuleMail()


# ========== Tests for get_folder_list ==========

def test_get_folder_list_success(monkeypatch):
    """Test getting folder list."""
    module, fake_client = _make_module(monkeypatch)

    result = module.get_folder_list(ACCOUNT_ID)
    assert len(result) == 2
    assert result[0]['name'] == 'INBOX'
    assert result[1]['name'] == 'Sent'


def test_get_folder_list_with_client_error(monkeypatch):
    """Test folder list retrieval with client error."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.list_folders = lambda with_rights=False: (_ for _ in ()).throw(RequestException("Connection failed"))

    with pytest.raises(RequestException, match="Connection failed"):
        module.get_folder_list(ACCOUNT_ID)


def test_get_folder_list_converts_rights_recursively(monkeypatch):
    """Test the raw IMAP rights of each folder (children included) are converted to the API shape."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.list_folders_result = [
        {'name': 'INBOX', 'path': 'INBOX', 'rights': 'lrswipkxtea', 'children': [
            {'name': 'sub', 'path': 'INBOX/sub', 'rights': 'lr', 'children': []},
        ]},
        {'name': 'shared', 'path': 'shared', 'rights': '', 'children': []},
    ]

    result = module.get_folder_list(ACCOUNT_ID)

    assert fake_client.list_folders_with_rights is True
    assert len(result[0]['rights']) == 11
    assert result[0]['rights']['userIsAdministrator'] == 1
    assert result[0]['children'][0]['rights'] == {'userCanViewFolder': 1, 'userCanReadMails': 1}
    assert result[1]['rights'] == {}


# ========== Tests for create_folder ==========

def test_create_folder_success(monkeypatch):
    """Test creating a folder."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'NewFolder',
        'path': 'NewFolder',
        'type': 'folder',
        'subscribed': 1,
        'children': []
    }

    result = module.create_folder(ACCOUNT_ID, "NewFolder", parent_path=None)
    assert result['name'] == "NewFolder"
    assert any(call[0] == "NewFolder" for call in fake_client.create_folder_calls)


def test_create_folder_with_client_error(monkeypatch):
    """Test folder creation with client error."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.create_folder_result = RequestException("Folder already exists")

    with pytest.raises(RequestException, match="Folder already exists"):
        module.create_folder(ACCOUNT_ID, "ExistingFolder", parent_path=None)


# ========== Tests for delete_folder ==========

def test_delete_folder_success(monkeypatch):
    """Test deleting a folder succeeds (delegates to client)."""
    module, fake_client = _make_module(monkeypatch)

    module.delete_folder(ACCOUNT_ID, "OldFolder")

    assert any(call[0] == "OldFolder" for call in fake_client.delete_folder_calls)


def test_delete_folder_with_client_error(monkeypatch):
    """Test deleting a folder propagates client error."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.delete_folder_result = RequestException("Folder not found")

    with pytest.raises(RequestException, match="Folder not found"):
        module.delete_folder(ACCOUNT_ID, "NonExistent")


def test_delete_folder_shared_with_user_is_refused(monkeypatch):
    """A folder shared with the user is never deleted, whatever its IMAP ACL grants."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.folder_owned = False

    with pytest.raises(RequestException) as exc:
        module.delete_folder(ACCOUNT_ID, "Other Users/bob/Projects")

    assert exc.value.error == err.ERROR_FOLDER_NOT_OWNER
    assert not fake_client.delete_folder_calls


# ========== Tests for get_folder_mails ==========

def test_get_folder_mails_success(monkeypatch):
    """Test getting mails from a folder."""
    module, fake_client = _make_module(monkeypatch)

    mail1 = _make_email_message(subject='Test1')
    mail2 = _make_email_message(subject='Test2')

    def fetch_all(folder_name, number_of_mails, offset=0, deleted=False, sort_by=None, sort_order=None, search_params=None):
        yield {'nb_mails': 100}
        yield {'uid': '1', 'mail': mail1, 'flags': {'seen': True, 'flagged': False, 'answered': False, 'forwarded': False, 'deleted': False, 'all': ['\\Seen']}, 'size': 120}
        yield {'uid': '2', 'mail': mail2, 'flags': {'seen': False, 'flagged': False, 'answered': False, 'forwarded': False, 'deleted': False, 'all': []}, 'size': 120}

    fake_client.fetch_all_mails_with_content = fetch_all

    result, total = module.get_folder_mails(ACCOUNT_ID, "INBOX", CollectionPaginateArgs(page=1, page_size=10))
    assert total == 100
    assert len(result) == 2
    assert result[0]['subject'] == 'Test1'
    assert result[0]['seen'] is True
    assert result[1]['seen'] is False


def test_get_folder_mails_empty_folder(monkeypatch):
    """Test getting mails from empty folder."""
    module, fake_client = _make_module(monkeypatch)

    def fetch_all(folder_name, number_of_mails, offset=0, deleted=False, sort_by=None, sort_order=None, search_params=None):
        yield {'nb_mails': 0}

    fake_client.fetch_all_mails_with_content = fetch_all

    result, total = module.get_folder_mails(ACCOUNT_ID, "INBOX", CollectionPaginateArgs(page=1, page_size=10))
    assert total == 0
    assert len(result) == 0


def test_get_folder_mails_adds_folder_rights_fetched_once(monkeypatch):
    """Each mail gets the user's granted rights on the folder, fetched once for all mails."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.my_rights_by_folder = {'shared/user2@example.org': 'lrs'}

    def fetch_all(folder_name, number_of_mails, offset=0, deleted=False, sort_by=None, sort_order=None, search_params=None):
        yield {'nb_mails': 3}
        for uid in ('1', '2', '3'):
            yield {'uid': uid, 'mail': _make_email_message(), 'flags': {'seen': False, 'flagged': False, 'answered': False, 'forwarded': False, 'deleted': False, 'all': []}, 'size': 120}

    fake_client.fetch_all_mails_with_content = fetch_all

    result, _ = module.get_folder_mails(ACCOUNT_ID, "shared/user2@example.org", CollectionPaginateArgs(page=1, page_size=10))

    expected = {'user_can_view_folder': 1, 'user_can_read_mails': 1, 'user_can_mark_mails_read': 1}
    assert [mail['rights'] for mail in result] == [expected, expected, expected]
    assert fake_client.get_my_rights_raw_for_folders_calls == [['shared/user2@example.org']]


# ========== Tests for delete_mails ==========

def test_delete_mails_success(monkeypatch):
    """Test deleting multiple mails."""
    module, fake_client = _make_module(monkeypatch)

    module.delete_mails(ACCOUNT_ID, "INBOX", [1, 2, 3])
    assert len(fake_client.delete_mails_by_uid_calls) == 1
    assert fake_client.delete_mails_by_uid_calls[0] == ("INBOX", [1, 2, 3])


def test_delete_mails_client_error(monkeypatch):
    """Test deleting mails propagates client error."""
    module, fake_client = _make_module(monkeypatch)

    def raise_error(folder_path, mail_uids, move_to_trash=True, permanently=True):
        raise RequestException("Delete failed")

    fake_client.delete_mails_by_uid = raise_error

    with pytest.raises(RequestException, match="Delete failed"):
        module.delete_mails(ACCOUNT_ID, "INBOX", [1, 2, 3])


# ========== Tests for expunge_folder ==========

def test_expunge_folder_success(monkeypatch):
    """Test expunging a folder."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.expunge_folder_result = 5

    result = module.expunge_folder(ACCOUNT_ID, "INBOX")
    assert result['mail_deleted'] == 5


# ========== Tests for purge_folder_mails ==========

def test_purge_folder_mails_success(monkeypatch):
    """Test purging folder mails."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.purge_folder_result = 10

    purge_data = {"do_subfolders": False, "permanently_delete": False, "date": None}
    result = module.purge_folder_mails(ACCOUNT_ID, "INBOX", purge_data)
    assert result['mails_deleted'] == 10


def test_purge_folder_mails_with_subfolders(monkeypatch):
    """Test purging folder mails including subfolders."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.purge_folder_result = 15

    purge_data = {"do_subfolders": True, "permanently_delete": False, "date": None}
    result = module.purge_folder_mails(ACCOUNT_ID, "INBOX", purge_data)
    assert result['mails_deleted'] == 15


def test_purge_folder_mails_with_date_filter(monkeypatch):
    """Test purging folder mails with date filter."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.purge_folder_result = 3

    purge_data = {"do_subfolders": False, "permanently_delete": False, "date": "2024-01-01"}
    result = module.purge_folder_mails(ACCOUNT_ID, "INBOX", purge_data)
    assert result['mails_deleted'] == 3


def test_purge_folder_mails_with_permanent_delete(monkeypatch):
    """Test purging folder mails with permanent deletion."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.purge_folder_result = 10

    purge_data = {"do_subfolders": False, "permanently_delete": True, "date": None}
    result = module.purge_folder_mails(ACCOUNT_ID, "INBOX", purge_data)
    assert result['mails_deleted'] == 10


# ========== Tests for get_one_folder ==========

def test_get_one_folder_success(monkeypatch):
    """Test getting folder details."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'INBOX',
        'path': 'INBOX',
        'type': 'inbox',
        'subscribed': 1,
        'total': 100,
        'unread': 10,
        'children': []
    }

    result = module.get_one_folder(ACCOUNT_ID, "INBOX")
    assert result['name'] == 'INBOX'
    assert result['path'] == 'INBOX'
    assert result['type'] == 'inbox'
    assert result['subscribed'] == 1
    assert result['total'] == 100
    assert result['unread'] == 10


def test_get_one_folder_with_children(monkeypatch):
    """Test getting folder details with children."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Archive',
        'path': 'Archive',
        'type': 'folder',
        'subscribed': 1,
        'children': [
            {'name': '2024', 'path': 'Archive/2024'},
            {'name': '2023', 'path': 'Archive/2023'}
        ]
    }

    result = module.get_one_folder(ACCOUNT_ID, "Archive")
    assert result['name'] == 'Archive'
    assert len(result['children']) == 2


# ========== Tests for get_mail_detail ==========

def test_get_mail_detail_success(monkeypatch):
    """Test getting mail details."""
    module, fake_client = _make_module(monkeypatch)

    result = module.get_mail_detail(ACCOUNT_ID, "INBOX", "42")
    assert result['uid'] == "42"
    assert result['subject'] == 'Test'
    assert 'contents' in result
    assert isinstance(result['contents'], list)
    assert 'from' in result
    assert 'to' in result
    assert 'attachments' in result
    assert isinstance(result['attachments'], list)


# ========== Tests for get_mail_raw ==========

def test_get_mail_raw_success(monkeypatch):
    """Test getting raw mail content."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.fetch_mail_raw_result = 'Subject: Test\r\n\r\nBody'

    result = module.get_mail_raw(ACCOUNT_ID, "INBOX", "42")
    assert result['raw'] == 'Subject: Test\r\n\r\nBody'


# ========== Tests for get_folder_share ==========

def test_get_folder_share_success(monkeypatch):
    """Test getting folder share information reads the live IMAP ACL (source of truth)."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_acl_raw_result = [
        ('user1@example.com', 'lr'),
        ('anyone', 'l'),
    ]

    result = module.get_folder_share(MAIN_ACCOUNT_ID, "INBOX")

    to_users = {entry.to_user for entry in result}
    assert 'user1@example.com' in to_users
    assert '<default>' in to_users  # IMAP 'anyone' identifier maps to the '<default>' pseudo to_user
    user1 = next(entry for entry in result if entry.to_user == 'user1@example.com')
    assert user1.rights['user_can_view_folder'] == 1
    assert user1.rights['user_can_read_mails'] == 1


# ========== Tests for patch_folder_share / put_folder_share / post_folder_share ==========

def test_get_folder_share_skips_owner(monkeypatch):
    """Test that the owner's own IMAP ACL entry is not returned as a share."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_acl_raw_result = [(module.user.uid, 'lrswipkxtea'), ('user1@example.com', 'lr')]

    result = module.get_folder_share(MAIN_ACCOUNT_ID, "INBOX")

    assert [entry.to_user for entry in result] == ['user1@example.com']


def test_patch_folder_share_success(monkeypatch):
    """Test patching folder share sets the IMAP ACL and returns the ACL read back from IMAP."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_acl_raw_result = [('user2@example.com', 'l')]

    users = [{"uid": "user1@example.com", "rights": {"user_can_view_folder": 1, "user_can_read_mails": 1}}]
    result = module.patch_folder_share(MAIN_ACCOUNT_ID, "INBOX", users)

    assert len(fake_client.set_acl_raw_calls) == 1
    folder_path, identifier, imap_rights = fake_client.set_acl_raw_calls[0]
    assert folder_path == "INBOX"
    assert identifier == "user1@example.com"
    assert set(imap_rights) == {"l", "r"}
    assert fake_client.delete_acl_calls == []
    assert {entry.to_user for entry in result} == {"user1@example.com", "user2@example.com"}
    user1 = next(entry for entry in result if entry.to_user == "user1@example.com")
    assert user1.rights["user_can_read_mails"] == 1


def test_patch_folder_share_does_not_touch_db(monkeypatch):
    """Test that folder shares are stored only on the IMAP side, never in the DB."""
    module, _ = _make_module(monkeypatch)
    monkeypatch.setattr(module, '_get_db', lambda: pytest.fail("folder share must not use the DB"))

    users = [{"uid": "user1@example.com", "rights": {"user_can_view_folder": 1}}]
    module.patch_folder_share(MAIN_ACCOUNT_ID, "INBOX", users)
    module.put_folder_share(MAIN_ACCOUNT_ID, "INBOX", users)
    module.get_folder_share(MAIN_ACCOUNT_ID, "INBOX")


def test_patch_folder_share_anyone_maps_to_imap_identifier(monkeypatch):
    """Test that the '<default>' pseudo to_user maps to the IMAP special identifier 'anyone'."""
    module, fake_client = _make_module(monkeypatch)

    users = [{"uid": "<default>", "rights": {"user_can_view_folder": 1}}]
    result = module.patch_folder_share(MAIN_ACCOUNT_ID, "INBOX", users)

    assert fake_client.set_acl_raw_calls[0][1] == "anyone"
    assert "<default>" in {entry.to_user for entry in result}


def test_patch_folder_share_with_self_raises(monkeypatch):
    """Test that sharing a folder with its own owner is rejected before touching IMAP."""
    module, fake_client = _make_module(monkeypatch)

    users = [{"uid": module.user.uid, "rights": {"user_can_view_folder": 1}}]
    with pytest.raises(RequestException) as exc_info:
        module.patch_folder_share(MAIN_ACCOUNT_ID, "INBOX", users)

    assert exc_info.value.error == err.ERROR_SHARE_CANNOT_SHARE_WITH_SELF
    assert fake_client.set_acl_raw_calls == []


def test_put_folder_share_revokes_missing_users(monkeypatch):
    """Test that PUT revokes users present in the IMAP ACL but no longer in the list."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_acl_raw_result = [
        (module.user.uid, 'lrswipkxtea'),
        ('user2@example.com', 'l'),
        ('anyone', 'l'),
    ]

    users = [{"uid": "user1@example.com", "rights": {"user_can_view_folder": 1}}]
    result = module.put_folder_share(MAIN_ACCOUNT_ID, "INBOX", users)

    # The owner's own ACL entry is never revoked
    assert fake_client.delete_acl_calls == [("INBOX", "user2@example.com"), ("INBOX", "anyone")]
    assert fake_client.set_acl_raw_calls[0][1] == "user1@example.com"
    assert {entry.to_user for entry in result} == {"user1@example.com"}


def test_folder_admin_cannot_change_the_real_owner(monkeypatch):
    """A user administering a folder shared with them cannot lower its owner's rights."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.folder_owner = 'Alice@example.com'

    users = [{"uid": "alice@example.com", "rights": {"user_can_view_folder": 1}}]
    for share in (module.patch_folder_share, module.put_folder_share, module.post_folder_share):
        with pytest.raises(RequestException) as exc_info:
            share(MAIN_ACCOUNT_ID, "shared/Alice@example.com/Projects", users)
        assert exc_info.value.error == err.ERROR_SHARE_CANNOT_SHARE_WITH_SELF
    assert fake_client.set_acl_raw_calls == []


def test_put_folder_share_by_admin_keeps_the_owner_and_themself(monkeypatch):
    """Replacing the shares of a folder shared with the user revokes neither its owner nor the user."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.folder_owner = 'alice@example.com'
    fake_client.get_acl_raw_result = [
        ('alice@example.com', 'lrswipkxtea'), (module.user.login_mail_server, 'lra'), ('user2@example.com', 'l'),
    ]

    result = module.put_folder_share(MAIN_ACCOUNT_ID, "shared/alice@example.com/Projects", [])

    assert [identifier for _, identifier in fake_client.delete_acl_calls] == ['user2@example.com']
    assert result == []


def test_put_folder_share_external_account_keeps_its_own_login(monkeypatch):
    """On an external account the owner is the account's login, not the SOGo user."""
    module, fake_client = _make_module(monkeypatch)
    module.user.profile.external_accounts = {"ext": {"mail_server": {"username": "me@elsewhere.org"}}}
    fake_client.get_acl_raw_result = [('me@elsewhere.org', 'lrswipkxtea'), ('user2@example.com', 'l')]

    module.put_folder_share("ext", "INBOX", [])

    assert [identifier for _, identifier in fake_client.delete_acl_calls] == ['user2@example.com']


def test_post_folder_share_behaves_like_patch(monkeypatch):
    """Test that POST upserts the given users without touching others (same as PATCH)."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_acl_raw_result = []

    users = [{"uid": "user1@example.com", "rights": {"user_can_view_folder": 1}}]
    result = module.post_folder_share(MAIN_ACCOUNT_ID, "INBOX", users)

    assert len(fake_client.set_acl_raw_calls) == 1
    assert result[0].to_user == "user1@example.com"


# ========== Tests for perform_mail_action ==========

def test_perform_mail_action_tag_single_tag(monkeypatch):
    """Test tagging a mail with a single tag."""
    module, fake_client = _make_module(monkeypatch)

    action_data = {"action": "tag", "data": "Important"}
    result = module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)

    assert result["action"] == "tag"
    assert result["mail_uid"] == "42"
    assert result["tags_added"] == ["Important"]
    assert ("INBOX", "42", ["Important"]) in fake_client.add_flags_calls


def test_perform_mail_action_tag_multiple_tags(monkeypatch):
    """Test tagging a mail with multiple tags."""
    module, fake_client = _make_module(monkeypatch)

    action_data = {"action": "tag", "data": ["Important", "Work"]}
    result = module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)

    assert result["action"] == "tag"
    assert result["tags_added"] == ["Important", "Work"]
    assert ("INBOX", "42", ["Important", "Work"]) in fake_client.add_flags_calls


def test_perform_mail_action_tag_missing_data(monkeypatch):
    """Test tagging without providing tags data."""
    module, _ = _make_module(monkeypatch)

    action_data = {"action": "tag"}
    with pytest.raises(RequestException, match="Missing tags data for tag action"):
        module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)


def test_perform_mail_action_untag_single_tag(monkeypatch):
    """Test untagging a mail with a single tag."""
    module, fake_client = _make_module(monkeypatch)

    action_data = {"action": "untag", "data": "Important"}
    result = module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)

    assert result["action"] == "untag"
    assert result["mail_uid"] == "42"
    assert result["tags_removed"] == ["Important"]
    assert ("INBOX", "42", ["Important"]) in fake_client.remove_flags_calls


def test_perform_mail_action_untag_multiple_tags(monkeypatch):
    """Test untagging a mail with multiple tags."""
    module, fake_client = _make_module(monkeypatch)

    action_data = {"action": "untag", "data": ["Important", "Work"]}
    result = module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)

    assert result["action"] == "untag"
    assert result["tags_removed"] == ["Important", "Work"]
    assert ("INBOX", "42", ["Important", "Work"]) in fake_client.remove_flags_calls


def test_perform_mail_action_move_success(monkeypatch):
    """Test moving a mail to another folder."""
    module, fake_client = _make_module(monkeypatch)

    action_data = {"action": "move", "data": "Archive"}
    result = module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)

    assert result["action"] == "move"
    assert result["mail_uid"] == "42"
    assert result["from_folder"] == "INBOX"
    assert result["to_folder"] == "Archive"
    assert ("INBOX", "42", "Archive") in fake_client.move_mail_to_mailbox_calls
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


def test_perform_mail_action_move_missing_destination(monkeypatch):
    """Test moving without providing destination folder."""
    module, _ = _make_module(monkeypatch)

    action_data = {"action": "move"}
    with pytest.raises(RequestException, match="Missing or invalid destination folder for move action"):
        module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)


def test_perform_mail_action_spam_success(monkeypatch):
    """Test marking a mail as spam."""
    module, fake_client = _make_module(monkeypatch)
    # domain_mail_folder_name is empty by default so "Junk" is the fallback
    module.domain_mail_folder_name = {}

    action_data = {"action": "spam"}
    result = module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)

    assert result["action"] == "spam"
    assert result["mail_uid"] == "42"
    assert result["moved_to"] == "Junk"
    assert ("INBOX", "42", "Junk") in fake_client.move_mail_to_mailbox_calls
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


def test_perform_mail_action_ham_success(monkeypatch):
    """Test marking a mail as ham (not spam)."""
    module, fake_client = _make_module(monkeypatch)
    module.domain_mail_folder_name = {}

    action_data = {"action": "ham"}
    result = module.perform_mail_action(ACCOUNT_ID, "Junk", "42", action_data)

    assert result["action"] == "ham"
    assert result["mail_uid"] == "42"
    assert result["moved_to"] == "INBOX"
    assert ("Junk", "42", "INBOX") in fake_client.move_mail_to_mailbox_calls
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


@pytest.mark.parametrize("folder_name", ["INBOX", "Sent", "Trash", "Junk/Sub", "Archive"])
def test_perform_mail_action_ham_refused_on_non_junk_folder(monkeypatch, folder_name):
    """Test ham is refused on any folder which is not of type MAIL_FOLDER_JUNK, with no IMAP command sent."""
    module, fake_client = _make_module(monkeypatch)
    module.domain_mail_folder_name = {"JUNK": "Junk", "INBOX": "INBOX", "SENT": "Sent", "TRASH": "Trash"}

    with pytest.raises(RequestException) as exc_info:
        module.perform_mail_action(ACCOUNT_ID, folder_name, "42", {"action": "ham"})

    assert exc_info.value.error == err.ERROR_INVALID_ACTION
    assert fake_client.move_mail_to_mailbox_calls == []
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


def test_perform_mail_action_ham_uses_configured_junk_name(monkeypatch):
    """Test ham follows the folder mapped to MAIL_FOLDER_JUNK, not the literal name 'Junk'."""
    module, fake_client = _make_module(monkeypatch)
    module.domain_mail_folder_name = {"JUNK": "Spam", "INBOX": "INBOX"}

    with pytest.raises(RequestException):
        module.perform_mail_action(ACCOUNT_ID, "Junk", "42", {"action": "ham"})

    result = module.perform_mail_action(ACCOUNT_ID, "Spam", "42", {"action": "ham"})
    assert result["moved_to"] == "INBOX"
    assert ("Spam", "42", "INBOX") in fake_client.move_mail_to_mailbox_calls


@pytest.mark.parametrize("action", ["illegal", "phishing"])
def test_perform_mail_action_report_moves_to_junk(monkeypatch, action):
    """Test illegal/phishing reports move the mail to Junk in a single move (no Trash copy)."""
    module, fake_client = _make_module(monkeypatch)
    module.domain_mail_folder_name = {}

    result = module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", {"action": action})

    assert result["moved_to"] == "Junk"
    assert fake_client.move_mail_to_mailbox_calls == [("INBOX", "42", "Junk")]
    assert fake_client.copy_mail_to_mailbox_calls == []
    assert fake_client.delete_mails_by_uid_calls == []


def test_perform_mail_action_copy_success(monkeypatch):
    """Test copying a mail to another folder."""
    module, fake_client = _make_module(monkeypatch)

    action_data = {"action": "copy", "data": "Archive"}
    result = module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)

    assert result["action"] == "copy"
    assert result["mail_uid"] == "42"
    assert result["from_folder"] == "INBOX"
    assert result["to_folder"] == "Archive"
    assert ("INBOX", "42", "Archive") in fake_client.copy_mail_to_mailbox_calls
    # Copy should NOT delete the original mail
    assert ("INBOX", "42", ['\\Deleted']) not in fake_client.add_flags_calls
    assert fake_client.expunge_folder_calls == []


def test_perform_mail_action_copy_missing_destination(monkeypatch):
    """Test copying without providing destination folder."""
    module, _ = _make_module(monkeypatch)

    action_data = {"action": "copy"}
    with pytest.raises(RequestException, match="Missing or invalid destination folder for copy action"):
        module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)


def test_perform_mail_action_invalid_action(monkeypatch):
    """Test handling of invalid action."""
    module, _ = _make_module(monkeypatch)

    action_data = {"action": "invalid_action"}
    with pytest.raises(RequestException, match="Invalid action: invalid_action"):
        module.perform_mail_action(ACCOUNT_ID, "INBOX", "42", action_data)


# ========== Tests for perform_mail_batch_action ==========

def test_perform_mail_batch_action_tag_single_tag(monkeypatch):
    """Test batch-tagging multiple mails with a single tag."""
    module, fake_client = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "tag", "data": "Important"}
    result = module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)

    assert result["action"] == "tag"
    assert result["mail_uid"] == ["42", "43"]
    assert result["tags_added"] == ["Important"]
    assert ("INBOX", ["42", "43"], ["Important"]) in fake_client.add_flags_calls


def test_perform_mail_batch_action_tag_multiple_tags(monkeypatch):
    """Test batch-tagging multiple mails with multiple tags."""
    module, fake_client = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "tag", "data": ["Important", "Work"]}
    result = module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)

    assert result["action"] == "tag"
    assert result["tags_added"] == ["Important", "Work"]
    assert ("INBOX", ["42", "43"], ["Important", "Work"]) in fake_client.add_flags_calls


def test_perform_mail_batch_action_tag_missing_data(monkeypatch):
    """Test batch-tagging without providing tags data."""
    module, _ = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "tag"}
    with pytest.raises(RequestException, match="Missing tags data for tag action"):
        module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)


def test_perform_mail_batch_action_untag_single_tag(monkeypatch):
    """Test batch-untagging multiple mails with a single tag."""
    module, fake_client = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "untag", "data": "Important"}
    result = module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)

    assert result["action"] == "untag"
    assert result["mail_uid"] == ["42", "43"]
    assert result["tags_removed"] == ["Important"]
    assert ("INBOX", ["42", "43"], ["Important"]) in fake_client.remove_flags_calls


def test_perform_mail_batch_action_untag_multiple_tags(monkeypatch):
    """Test batch-untagging multiple mails with multiple tags."""
    module, fake_client = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "untag", "data": ["Important", "Work"]}
    result = module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)

    assert result["action"] == "untag"
    assert result["tags_removed"] == ["Important", "Work"]
    assert ("INBOX", ["42", "43"], ["Important", "Work"]) in fake_client.remove_flags_calls


def test_perform_mail_batch_action_untag_missing_data(monkeypatch):
    """Test batch-untagging without providing tags data."""
    module, _ = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "untag"}
    with pytest.raises(RequestException, match="Missing tags data for untag action"):
        module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)


def test_perform_mail_batch_action_move_success(monkeypatch):
    """Test batch-moving multiple mails to another folder in a single IMAP call."""
    module, fake_client = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "move", "data": "Archive"}
    result = module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)

    assert result["action"] == "move"
    assert result["mail_uid"] == ["42", "43"]
    assert result["from_folder"] == "INBOX"
    assert result["to_folder"] == "Archive"
    assert ("INBOX", ["42", "43"], "Archive") in fake_client.move_mail_to_mailbox_calls
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


def test_perform_mail_batch_action_move_missing_destination(monkeypatch):
    """Test batch-moving without providing destination folder."""
    module, _ = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "move"}
    with pytest.raises(RequestException, match="Missing or invalid destination folder for move action"):
        module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)


def test_perform_mail_batch_action_spam_success(monkeypatch):
    """Test batch-marking multiple mails as spam in a single IMAP call."""
    module, fake_client = _make_module(monkeypatch)
    # domain_mail_folder_name is empty by default so "Junk" is the fallback
    module.domain_mail_folder_name = {}

    batch_action_data = {"uids": [42, 43], "action": "spam"}
    result = module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)

    assert result["action"] == "spam"
    assert result["mail_uid"] == ["42", "43"]
    assert result["moved_to"] == "Junk"
    assert ("INBOX", ["42", "43"], "Junk") in fake_client.move_mail_to_mailbox_calls
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


def test_perform_mail_batch_action_ham_success(monkeypatch):
    """Test batch-marking multiple mails as ham (not spam) in a single IMAP call."""
    module, fake_client = _make_module(monkeypatch)
    module.domain_mail_folder_name = {}

    batch_action_data = {"uids": [42, 43], "action": "ham"}
    result = module.perform_mail_batch_action(ACCOUNT_ID, "Junk", batch_action_data)

    assert result["action"] == "ham"
    assert result["mail_uid"] == ["42", "43"]
    assert result["moved_to"] == "INBOX"
    assert ("Junk", ["42", "43"], "INBOX") in fake_client.move_mail_to_mailbox_calls
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


def test_perform_mail_batch_action_copy_success(monkeypatch):
    """Test batch-copying multiple mails to another folder in a single IMAP call."""
    module, fake_client = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "copy", "data": "Archive"}
    result = module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)

    assert result["action"] == "copy"
    assert result["mail_uid"] == ["42", "43"]
    assert result["from_folder"] == "INBOX"
    assert result["to_folder"] == "Archive"
    assert ("INBOX", ["42", "43"], "Archive") in fake_client.copy_mail_to_mailbox_calls
    # Copy should NOT delete the original mails
    assert ("INBOX", ["42", "43"], ['\\Deleted']) not in fake_client.add_flags_calls
    assert fake_client.expunge_folder_calls == []


def test_perform_mail_batch_action_copy_missing_destination(monkeypatch):
    """Test batch-copying without providing destination folder."""
    module, _ = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "copy"}
    with pytest.raises(RequestException, match="Missing or invalid destination folder for copy action"):
        module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)


def test_perform_mail_batch_action_invalid_action(monkeypatch):
    """Test handling of invalid batch action."""
    module, _ = _make_module(monkeypatch)

    batch_action_data = {"uids": [42, 43], "action": "invalid_action"}
    with pytest.raises(RequestException, match="Invalid action: invalid_action"):
        module.perform_mail_batch_action(ACCOUNT_ID, "INBOX", batch_action_data)


# ========== Tests for perform_folder_batch_action ==========

def test_perform_folder_batch_action_tag_uses_uid_range(monkeypatch):
    """Test tagging a whole folder: the UID range is used, no UID is listed."""
    module, fake_client = _make_module(monkeypatch)

    result = module.perform_folder_batch_action(ACCOUNT_ID, "INBOX", {"action": "tag", "data": ["Important"]})

    assert result["action"] == "tag"
    assert result["mail_uid"] == "1:4391"
    assert result["tags_added"] == ["Important"]
    assert ("INBOX", "1:4391", ["Important"]) in fake_client.add_flags_calls


def test_perform_folder_batch_action_move_uses_same_range_for_every_command(monkeypatch):
    """Test moving a whole folder: the move uses the frozen UID range."""
    module, fake_client = _make_module(monkeypatch)

    result = module.perform_folder_batch_action(ACCOUNT_ID, "INBOX", {"action": "move", "data": "Archive"})

    assert result["to_folder"] == "Archive"
    assert ("INBOX", "1:4391", "Archive") in fake_client.move_mail_to_mailbox_calls
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


def test_perform_folder_batch_action_ham_on_junk_folder(monkeypatch):
    """Test ham on the whole Junk folder: mails moved to INBOX."""
    module, fake_client = _make_module(monkeypatch)
    module.domain_mail_folder_name = {"JUNK": "Spam", "INBOX": "INBOX"}

    result = module.perform_folder_batch_action(ACCOUNT_ID, "Spam", {"action": "ham"})

    assert result["moved_to"] == "INBOX"
    assert fake_client.move_mail_to_mailbox_calls == [("Spam", "1:4391", "INBOX")]
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


def test_perform_folder_batch_action_ham_refused_on_non_junk_folder(monkeypatch):
    """Test ham on a whole non-Junk folder is refused and nothing is touched."""
    module, fake_client = _make_module(monkeypatch)
    module.domain_mail_folder_name = {}

    with pytest.raises(RequestException) as exc_info:
        module.perform_folder_batch_action(ACCOUNT_ID, "Spamish", {"action": "ham"})

    assert exc_info.value.error == err.ERROR_INVALID_ACTION
    assert fake_client.move_mail_to_mailbox_calls == []
    assert fake_client.add_flags_calls == []
    assert fake_client.expunge_folder_calls == []


def test_perform_mailbox_batch_action_ham_only_processes_junk_folder(monkeypatch):
    """Test mailbox-wide ham: the Junk folder is processed, any other folder is reported in errors."""
    module, fake_client = _make_module(monkeypatch)
    module.domain_mail_folder_name = {"JUNK": "Junk", "INBOX": "INBOX"}

    result = module.perform_mailbox_batch_action(ACCOUNT_ID, {"uids": {"Junk": [42], "Sent": [43]}, "action": "ham"})

    assert list(result["results"]) == ["Junk"]
    assert result["errors"] == {"Sent": err.ERROR_INVALID_ACTION.c}
    assert fake_client.move_mail_to_mailbox_calls == [("Junk", ["42"], "INBOX")]


def test_perform_folder_batch_action_empty_folder(monkeypatch):
    """Test that an empty folder sends no command and returns a null mail_uid."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_folder_uid_range_result = None

    result = module.perform_folder_batch_action(ACCOUNT_ID, "INBOX", {"action": "delete"})

    assert result == {"action": "delete", "mail_uid": None}
    assert fake_client.delete_mails_by_uid_calls == []


def test_perform_folder_batch_action_missing_data(monkeypatch):
    """Test that action data is still validated."""
    module, _ = _make_module(monkeypatch)

    with pytest.raises(RequestException, match="Missing or invalid destination folder for copy action"):
        module.perform_folder_batch_action(ACCOUNT_ID, "INBOX", {"action": "copy"})


# ========== Tests for delete_mails error handling ==========

def test_delete_mails_with_preference_flag_deleted_only(monkeypatch):
    """Test delete_mails with FLAG_DELETED_ONLY preference."""
    module, fake_client = _make_module(monkeypatch)
    # Mock user preferences for FLAG_DELETED_ONLY behavior
    module.user.profile.preferences.get = lambda key, default: {
        "UserMailGeneralSettings": {"SOGO_U_MAIL_DELETE_BEHAVIOR": "FLAG_DELETED_ONLY"}
    }.get(key, default)

    module.delete_mails(ACCOUNT_ID, "INBOX", [1, 2, 3])
    # Should call with move_to_trash=False, permanently=False
    assert len(fake_client.delete_mails_by_uid_calls) == 1


def test_delete_mails_with_single_mail_uid(monkeypatch):
    """Test delete_mails with a single mail UID (as string)."""
    module, fake_client = _make_module(monkeypatch)

    module.delete_mails(ACCOUNT_ID, "INBOX", "42")
    assert len(fake_client.delete_mails_by_uid_calls) == 1


def test_delete_mails_with_client_error_on_delete_by_uid(monkeypatch):
    """Test delete_mails propagates client error."""
    module, fake_client = _make_module(monkeypatch)

    def raise_error(*args, **kwargs):
        raise RequestException("Delete failed")

    fake_client.delete_mails_by_uid = raise_error

    with pytest.raises(RequestException, match="Delete failed"):
        module.delete_mails(ACCOUNT_ID, "INBOX", [1, 2, 3])


def test_get_mail_detail_with_rights_adds_folder_rights(monkeypatch):
    """With with_rights, the mail gets the user's granted rights on its folder (one request)."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.my_rights_by_folder = {'shared/user2@example.org': 'lr'}

    result = module.get_mail_detail(ACCOUNT_ID, "shared/user2@example.org", "42", with_rights=True)

    assert result['rights'] == {'user_can_view_folder': 1, 'user_can_read_mails': 1}
    assert fake_client.get_my_rights_raw_for_folders_calls == [['shared/user2@example.org']]


def test_get_mail_detail_without_rights_by_default(monkeypatch):
    """By default (e.g. reply_mail), no rights are fetched."""
    module, fake_client = _make_module(monkeypatch)

    result = module.get_mail_detail(ACCOUNT_ID, "INBOX", "42")

    assert 'rights' not in result
    assert not hasattr(fake_client, 'get_my_rights_raw_for_folders_calls')


@pytest.mark.parametrize("owned", [True, False])
def test_is_folder_owned(monkeypatch, owned):
    """The answer comes from the mail client of the account."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.folder_owned = owned

    assert module.is_folder_owned(ACCOUNT_ID, "shared/user2@example.org") is owned


# ========== Tests for get_mail_detail error handling ==========

def test_get_mail_detail_with_error(monkeypatch):
    """Test get_mail_detail when client fails to fetch mail."""
    module, fake_client = _make_module(monkeypatch)

    def raise_error(*args, **kwargs):
        raise RequestException("Mail not found")

    fake_client.fetch_mail = raise_error

    with pytest.raises(RequestException, match="Mail not found"):
        module.get_mail_detail(ACCOUNT_ID, "INBOX", "42")


# ========== Tests for get_mail_raw error handling ==========

def test_get_mail_raw_with_error(monkeypatch):
    """Test get_mail_raw when client fails to fetch raw content."""
    module, fake_client = _make_module(monkeypatch)

    def raise_error(*args, **kwargs):
        raise RequestException("Mail not found")

    fake_client.fetch_mail_raw = raise_error

    with pytest.raises(RequestException, match="Mail not found"):
        module.get_mail_raw(ACCOUNT_ID, "INBOX", "42")


# ========== Tests for download_attachment ==========

def test_download_attachment_success(monkeypatch):
    """Test downloading an attachment successfully."""
    module, fake_client = _make_module(monkeypatch)
    attachment_data = b"test attachment data"
    content_type = "application/pdf"

    def fetch_attachment(folder_name, mail_uid, filename):
        return (attachment_data, content_type)

    fake_client.fetch_attachment = fetch_attachment

    result = module.download_attachment(ACCOUNT_ID, "INBOX", "42", "test.pdf")
    assert result == (attachment_data, content_type)


def test_download_attachment_not_found(monkeypatch):
    """Test downloading an attachment that doesn't exist."""
    module, fake_client = _make_module(monkeypatch)

    def raise_error(*args, **kwargs):
        raise RequestException("Attachment not found")

    fake_client.fetch_attachment = raise_error

    with pytest.raises(RequestException, match="Attachment not found"):
        module.download_attachment(ACCOUNT_ID, "INBOX", "42", "nonexistent.pdf")


# ========== Tests for download_mail ==========

def test_download_mail_eml_format(monkeypatch):
    """Test downloading a mail in EML format."""
    module, fake_client = _make_module(monkeypatch)
    mail_content = 'Subject: Test\r\nFrom: sender@example.com\r\n\r\nBody'

    fake_client.fetch_mail_raw_result = mail_content

    result = module.download_mail(ACCOUNT_ID, "INBOX", "42", "eml")
    
    # Result should be BytesIO with the mail content
    assert isinstance(result, BytesIO)
    result.seek(0)
    assert result.read() == mail_content.encode()


def test_download_mail_zip_format(monkeypatch):
    """Test downloading a mail in ZIP format."""
    import zipfile
    from io import BytesIO
    
    module, fake_client = _make_module(monkeypatch)
    mail_content = 'Subject: Test\r\nFrom: sender@example.com\r\n\r\nBody'
    fake_client.fetch_mail_raw_result = mail_content

    result = module.download_mail(ACCOUNT_ID, "INBOX", "42", "zip")
    
    # Result should be BytesIO with zip content
    assert isinstance(result, BytesIO)
    result.seek(0)
    
    # Verify it's a valid zip
    with zipfile.ZipFile(result, 'r') as zf:
        files = zf.namelist()
        assert len(files) == 1
        assert files[0] == 'mail_42.eml'
        assert zf.read(files[0]) == mail_content.encode()


def test_download_mail_invalid_format(monkeypatch):
    """Test downloading a mail with invalid format defaults to eml."""
    module, fake_client = _make_module(monkeypatch)
    mail_content = 'Subject: Test\r\n\r\nBody'
    fake_client.fetch_mail_raw_result = mail_content

    result = module.download_mail(ACCOUNT_ID, "INBOX", "42", "invalid")
    
    # Should default to eml format
    assert isinstance(result, BytesIO)
    result.seek(0)
    assert result.read() == mail_content.encode()


# ========== Tests for download_mails ==========

def test_download_mails_single_folder(monkeypatch):
    """Test downloading several mails of one folder as a flat zip of .eml files."""
    import zipfile

    module, fake_client = _make_module(monkeypatch)
    fake_client.fetch_mails_raw = lambda folder_name, mail_uids: (
        fake_client.fetch_mails_raw_calls.append((folder_name, mail_uids))
        or {uid: f'Subject: {folder_name} {uid}\r\n\r\nBody'.encode() for uid in mail_uids}
    )

    result = module.download_mails(ACCOUNT_ID, {"INBOX": [42, 43, 42]}, folder_subdirs=False)

    assert isinstance(result, BytesIO)
    with zipfile.ZipFile(result, 'r') as zf:
        # duplicated uid 42 is only stored once
        assert zf.namelist() == ['mail_42.eml', 'mail_43.eml']
        assert zf.read('mail_43.eml') == b'Subject: INBOX 43\r\n\r\nBody'
    # a single fetch for all the mails of the folder
    assert fake_client.fetch_mails_raw_calls == [("INBOX", ["42", "43"])]


def test_download_mails_multiple_folders(monkeypatch):
    """Test downloading mails from several folders groups the .eml files by folder."""
    import zipfile

    module, fake_client = _make_module(monkeypatch)
    fake_client.fetch_mails_raw = lambda folder_name, mail_uids: (
        fake_client.fetch_mails_raw_calls.append((folder_name, mail_uids))
        or {uid: f'Subject: {folder_name} {uid}\r\n\r\nBody'.encode() for uid in mail_uids}
    )

    result = module.download_mails(ACCOUNT_ID, {"INBOX": [42, 43], "Trash": [42]})

    with zipfile.ZipFile(result, 'r') as zf:
        assert zf.namelist() == ['INBOX/mail_42.eml', 'INBOX/mail_43.eml', 'Trash/mail_42.eml']
        assert zf.read('Trash/mail_42.eml') == b'Subject: Trash 42\r\n\r\nBody'
    # one fetch per folder
    assert fake_client.fetch_mails_raw_calls == [("INBOX", ["42", "43"]), ("Trash", ["42"])]


def test_download_mails_fetch_error_propagates(monkeypatch):
    """Test that a failure on one mail fails the whole download."""
    module, fake_client = _make_module(monkeypatch)

    def failing_fetch(folder_name, mail_uids):
        raise RequestException("Mail not found", err.ERROR_MAIL_UID_NOT_FOUND)

    fake_client.fetch_mails_raw = failing_fetch

    with pytest.raises(RequestException, match="Mail not found"):
        module.download_mails(ACCOUNT_ID, {"INBOX": [42]})


# ========== Tests for delete_draft_mail ==========

def test_delete_draft_mail_success(monkeypatch):
    """Test deleting a draft mail successfully."""
    module, fake_client = _make_module(monkeypatch)
    
    def delete_draft(folder_type, uid):
        pass
    
    fake_client.delete_mail_permanently_from_folder_type = delete_draft

    # Should not raise
    module.delete_draft_mail(ACCOUNT_ID, "draft_123")


def test_delete_draft_mail_with_error(monkeypatch):
    """Test delete_draft_mail when client fails."""
    module, fake_client = _make_module(monkeypatch)

    def raise_error(*args, **kwargs):
        raise RequestException("Draft not found")

    fake_client.delete_mail_permanently_from_folder_type = raise_error

    with pytest.raises(RequestException, match="Draft not found"):
        module.delete_draft_mail(ACCOUNT_ID, "draft_123")


# ========== Tests for purge_all_folders ==========

def test_purge_all_folders_success(monkeypatch):
    """Test purging all folders in an account."""
    module, fake_client = _make_module(monkeypatch)
    
    # Set up folder list
    fake_client.list_folders_result = [
        {'name': 'INBOX', 'path': 'INBOX'},
        {'name': 'Sent', 'path': 'Sent'},
        {'name': 'Trash', 'path': 'Trash'}
    ]
    fake_client.purge_folder_result = 10  # 10 mails per folder

    purge_data = {"permanently_delete": False, "date": None}
    result = module.purge_all_folders(ACCOUNT_ID, purge_data)
    
    # Should have purged all 3 folders
    assert result['mails_deleted'] == 30


def test_purge_all_folders_empty_account(monkeypatch):
    """Test purging all folders when account has no folders."""
    module, fake_client = _make_module(monkeypatch)
    
    fake_client.list_folders_result = []
    fake_client.purge_folder_result = 0

    purge_data = {"permanently_delete": False, "date": None}
    result = module.purge_all_folders(ACCOUNT_ID, purge_data)
    
    assert result['mails_deleted'] == 0


def test_purge_all_folders_with_date_filter(monkeypatch):
    """Test purging all folders with date filter."""
    module, fake_client = _make_module(monkeypatch)
    
    fake_client.list_folders_result = [
        {'name': 'INBOX', 'path': 'INBOX'},
        {'name': 'Archive', 'path': 'Archive'}
    ]
    fake_client.purge_folder_result = 5

    purge_data = {"permanently_delete": False, "date": "2024-01-01"}
    result = module.purge_all_folders(ACCOUNT_ID, purge_data)
    
    assert result['mails_deleted'] == 10


def test_purge_all_folders_with_permanent_delete(monkeypatch):
    """Test purging all folders with permanent deletion."""
    module, fake_client = _make_module(monkeypatch)
    
    fake_client.list_folders_result = [
        {'name': 'INBOX', 'path': 'INBOX'},
        {'name': 'Sent', 'path': 'Sent'}
    ]
    fake_client.purge_folder_result = 15

    purge_data = {"permanently_delete": True, "date": None}
    result = module.purge_all_folders(ACCOUNT_ID, purge_data)
    
    assert result['mails_deleted'] == 30


def test_get_folder_mails_no_filter_passes_empty_search_params(monkeypatch):
    """Without filter, no extra search criterion is sent to the mail server."""
    module, fake_client = _make_module(monkeypatch)
    captured = {}

    def fetch_all(folder_name, number_of_mails, offset=0, deleted=False, sort_by=None, sort_order=None, search_params=None):
        captured["search_params"] = search_params
        yield {'nb_mails': 0}

    fake_client.fetch_all_mails_with_content = fetch_all

    module.get_folder_mails(ACCOUNT_ID, "INBOX", CollectionPaginateArgs(page=1, page_size=10))
    assert captured["search_params"] == {}


def test_get_folder_mails_filters_are_sent_as_search_params(monkeypatch):
    """Filters are translated into search_params given to the mail server (not post-fetch filtered),
    so the page and the total count only hold matching mails."""
    module, fake_client = _make_module(monkeypatch)
    captured = {}

    def fetch_all(folder_name, number_of_mails, offset=0, deleted=False, sort_by=None, sort_order=None, search_params=None):
        captured.update(number_of_mails=number_of_mails, offset=offset, deleted=deleted, search_params=search_params)
        yield {'nb_mails': 42}
        for uid in ('1', '2'):
            yield {'uid': uid, 'mail': _make_email_message(), 'flags': {'seen': False, 'flagged': False, 'answered': False, 'forwarded': False, 'deleted': False, 'all': []}, 'size': 120}

    fake_client.fetch_all_mails_with_content = fetch_all

    result, total = module.get_folder_mails(ACCOUNT_ID, "INBOX", CollectionPaginateArgs(page=2, page_size=20),
                                            deleted=True, filters=["unread", "attachments", "flagged"])
    assert captured == {
        "number_of_mails": 20,
        "offset": 21,
        "deleted": True,
        "search_params": {"is_read": False, "has_attachment": True, "is_flagged": True},
    }
    assert total == 42
    assert len(result) == 2


# ========== Additional Tests for get_folder_mails with fields filtering ==========

def test_get_folder_mails_without_content_include_filter(monkeypatch):
    """Test getting mails without content using include filter."""
    module, fake_client = _make_module(monkeypatch)

    mail1 = _make_email_message(subject='Test1')

    def fetch_all_without_content(mailbox, number_of_mails, offset=0, deleted=False, sort_by=None, sort_order=None, search_params=None):
        yield {'nb_mails': 50}
        yield {'uid': '1', 'mail': mail1, 'flags': {'seen': True, 'flagged': False, 'answered': False, 'forwarded': False, 'deleted': False, 'all': ['\\Seen']}, 'size': 120}

    fake_client.fetch_all_mails_without_content = fetch_all_without_content

    # Mock collection param with fields that exclude content
    from unittest.mock import MagicMock
    collection_param = MagicMock()
    collection_param.first_item = 0
    collection_param.last_item = 9
    collection_param.fields = "uid,subject,from"
    collection_param.fields_action = "include"

    result, total = module.get_folder_mails(ACCOUNT_ID, "INBOX", collection_param)
    assert total == 50
    assert len(result) == 1
    assert 'contents' not in result[0]
    assert 'attachments' not in result[0]


def test_get_folder_mails_without_content_exclude_filter(monkeypatch):
    """Test getting mails without content using exclude filter."""
    module, fake_client = _make_module(monkeypatch)

    mail1 = _make_email_message(subject='Test1')

    def fetch_all_without_content(mailbox, number_of_mails, offset=0, deleted=False, sort_by=None, sort_order=None, search_params=None):
        yield {'nb_mails': 25}
        yield {'uid': '1', 'mail': mail1, 'flags': {'seen': False, 'flagged': False, 'answered': False, 'forwarded': False, 'deleted': False, 'all': []}, 'size': 120}

    fake_client.fetch_all_mails_without_content = fetch_all_without_content

    # Mock collection param with fields that exclude content
    from unittest.mock import MagicMock
    collection_param = MagicMock()
    collection_param.first_item = 0
    collection_param.last_item = 9
    collection_param.fields = "contents"
    collection_param.fields_action = "exclude"

    result, total = module.get_folder_mails(ACCOUNT_ID, "INBOX", collection_param)
    assert total == 25
    assert len(result) == 1
    assert 'contents' not in result[0]


# ========== Additional tests for put_folder_share with multiple users ==========

def test_put_folder_share_with_multiple_users(monkeypatch):
    """Test replacing a folder's share with multiple users sets IMAP ACL for each."""
    module, fake_client = _make_module(monkeypatch)

    users = [
        {"uid": "user1@example.com", "rights": {"user_can_view_folder": 1, "user_can_read_mails": 1}},
        {"uid": "user2@example.com", "rights": {"user_can_view_folder": 1}},
    ]

    result = module.put_folder_share(MAIN_ACCOUNT_ID, "INBOX", users)

    assert len(fake_client.set_acl_raw_calls) == 2
    identifiers = [call[1] for call in fake_client.set_acl_raw_calls]
    assert 'user1@example.com' in identifiers
    assert 'user2@example.com' in identifiers
# ===========================================================================
# Tests: search_mails
# ===========================================================================

def _make_search_mail_dict(uid='1', subject='Test', from_='sender@example.com',
                            to='recipient@example.com', seen=False, folder='INBOX',
                            date='Mon, 1 Jan 2024 10:00:00 +0000'):
    """Build a mail dict as returned by search_mails_with_content."""
    msg = _make_email_message(subject=subject, from_=from_, to=to, date=date)
    return (folder, {
        'uid': uid,
        'mail': msg,
        'flags': {
            'seen': seen,
            'flagged': False,
            'answered': False,
            'forwarded': False,
            'deleted': False,
            'all': ['\\Seen'] if seen else []
        },
        'size': 200,
        'folder': folder,
    })


def test_search_mails_returns_matching_results(monkeypatch):
    """Test basic search returns parsed mail list and total count."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='1', subject='Hello'),
        _make_search_mail_dict(uid='2', subject='World'),
    ]

    params = {"text": "Hello"}
    collection = CollectionPaginateArgs(page=1, page_size=10)
    result, total = module.search_mails(ACCOUNT_ID, params, collection)

    assert total == 2
    assert len(result) == 2
    assert result[0]['subject'] == 'Hello'
    assert result[1]['subject'] == 'World'


def test_search_mails_empty_results(monkeypatch):
    """Test search with no matching mails returns empty list."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = []

    params = {"text": "nonexistent"}
    collection = CollectionPaginateArgs(page=1, page_size=10)
    result, total = module.search_mails(ACCOUNT_ID, params, collection)

    assert total == 0
    assert result == []


def test_search_mails_empty_params_searches_all(monkeypatch):
    """Test search with no criteria still runs and returns results."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='10', subject='Any mail'),
    ]

    params = {}
    collection = CollectionPaginateArgs(page=1, page_size=10)
    result, total = module.search_mails(ACCOUNT_ID, params, collection)

    assert total == 1
    assert result[0]['subject'] == 'Any mail'


def test_search_mails_pagination(monkeypatch):
    """Test search respects pagination (page_size)."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid=str(i), subject=f'Mail {i}')
        for i in range(5)
    ]

    collection = CollectionPaginateArgs(page=1, page_size=3)
    result, total = module.search_mails(ACCOUNT_ID, {}, collection)

    assert total == 5
    assert len(result) == 3


def test_search_mails_pagination_second_page(monkeypatch):
    """Test search returns correct slice for page 2."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid=str(i), subject=f'Mail {i}')
        for i in range(5)
    ]

    collection = CollectionPaginateArgs(page=2, page_size=3)
    result, total = module.search_mails(ACCOUNT_ID, {}, collection)

    assert total == 5
    assert len(result) == 2  # only 2 items remain on page 2


def test_search_mails_sort_by_subject_asc(monkeypatch):
    """Test search sorts results by subject ascending."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='1', subject='Zebra'),
        _make_search_mail_dict(uid='2', subject='Apple'),
        _make_search_mail_dict(uid='3', subject='Mango'),
    ]

    collection = CollectionPaginateArgs(page=1, page_size=10, sort_by='subject', sort_order='asc')
    result, total = module.search_mails(ACCOUNT_ID, {}, collection)

    assert total == 3
    assert result[0]['subject'] == 'Apple'
    assert result[1]['subject'] == 'Mango'
    assert result[2]['subject'] == 'Zebra'


def test_search_mails_sort_by_subject_desc(monkeypatch):
    """Test search sorts results by subject descending."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='1', subject='Apple'),
        _make_search_mail_dict(uid='2', subject='Zebra'),
    ]

    collection = CollectionPaginateArgs(page=1, page_size=10, sort_by='subject', sort_order='desc')
    result, _ = module.search_mails(ACCOUNT_ID, {}, collection)

    assert result[0]['subject'] == 'Zebra'
    assert result[1]['subject'] == 'Apple'


def _date_sort_fixture():
    """Mails whose alphabetical Date header order differs from the chronological one."""
    return [
        _make_search_mail_dict(uid='1', date='Wed, 1 Jan 2025 10:00:00 +0000'),  # 3rd
        _make_search_mail_dict(uid='2', date='Fri, 15 Mar 2024 09:00:00 +0000'),  # 2nd
        _make_search_mail_dict(uid='3', date=''),                                 # no date
        _make_search_mail_dict(uid='4', date='Mon, 1 Jan 2024 10:00:00 +0000'),   # 1st
        _make_search_mail_dict(uid='5', date='Wed, 1 Jan 2025 10:30:00 +0200'),   # 1 Jan 2025 08:30 UTC, before uid 1
    ]


def test_search_mails_sort_by_date_asc(monkeypatch):
    """Dates are compared chronologically (timezones included), not as strings."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = _date_sort_fixture()

    collection = CollectionPaginateArgs(page=1, page_size=10, sort_by='date', sort_order='asc')
    result, _ = module.search_mails(ACCOUNT_ID, {}, collection)

    assert [m['uid'] for m in result] == ['4', '2', '5', '1', '3']


def test_search_mails_sort_by_date_desc(monkeypatch):
    """Most recent first; mails without a date stay last."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = _date_sort_fixture()

    collection = CollectionPaginateArgs(page=1, page_size=10, sort_by='date', sort_order='desc')
    result, _ = module.search_mails(ACCOUNT_ID, {}, collection)

    assert [m['uid'] for m in result] == ['1', '5', '2', '4', '3']


def test_search_mails_sort_by_date_paginates_in_order(monkeypatch):
    """Page 2 continues the date order of page 1."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = _date_sort_fixture()

    collection = CollectionPaginateArgs(page=2, page_size=2, sort_by='date', sort_order='desc')
    result, total = module.search_mails(ACCOUNT_ID, {}, collection)

    assert total == 5
    assert [m['uid'] for m in result] == ['2', '4']


def test_search_mails_sort_by_relevance_falls_back_to_date(monkeypatch):
    """Relevance has no score yet and sorts like date."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = _date_sort_fixture()

    collection = CollectionPaginateArgs(page=1, page_size=10, sort_by='relevance', sort_order='desc')
    result, _ = module.search_mails(ACCOUNT_ID, {}, collection)

    assert [m['uid'] for m in result] == ['1', '5', '2', '4', '3']


def test_search_mails_sort_by_date_invalid_header_is_last(monkeypatch):
    """An unparsable Date header is treated like a missing one."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='1', date='not a date'),
        _make_search_mail_dict(uid='2', date='Mon, 1 Jan 2024 10:00:00 +0000'),
    ]

    collection = CollectionPaginateArgs(page=1, page_size=10, sort_by='date', sort_order='asc')
    result, _ = module.search_mails(ACCOUNT_ID, {}, collection)

    assert [m['uid'] for m in result] == ['2', '1']


def test_search_mails_specific_folders(monkeypatch):
    """Test search against specific folder list does not call list_folders."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='1', subject='In Sent', folder='Sent'),
    ]
    list_folders_called = []
    original_list = fake_client.list_folders
    fake_client.list_folders = lambda: list_folders_called.append(1) or original_list()

    params = {"folders": ["Sent"]}
    collection = CollectionPaginateArgs(page=1, page_size=10)
    result, total = module.search_mails(ACCOUNT_ID, params, collection)

    assert len(list_folders_called) == 0  # list_folders must NOT be called
    assert total == 1
    assert result[0]['folder'] == 'Sent'


def test_search_mails_folders_all_calls_list_folders(monkeypatch):
    """Test search with folders=['all'] calls list_folders to enumerate all folders."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = []
    fake_client.list_folders_result = [
        {'name': 'INBOX', 'path': 'INBOX', 'selectable': True},
        {'name': 'Sent',  'path': 'Sent',  'selectable': True},
    ]
    list_folders_called = []
    original_list = fake_client.list_folders
    def tracking_list():
        list_folders_called.append(1)
        return original_list()
    fake_client.list_folders = tracking_list

    params = {"folders": ["all"]}
    collection = CollectionPaginateArgs(page=1, page_size=10)
    module.search_mails(ACCOUNT_ID, params, collection)

    assert len(list_folders_called) == 1


def test_search_mails_adds_folder_rights_to_each_mail(monkeypatch):
    """Each mail gets the user's granted rights on its own folder."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.my_rights_by_folder = {'INBOX': 'lrswipkxtea', 'Shared': 'lr'}
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='1', subject='A', folder='INBOX'),
        _make_search_mail_dict(uid='2', subject='B', folder='Shared'),
        _make_search_mail_dict(uid='3', subject='C', folder='Shared'),
    ]

    params = {"folders": ["INBOX", "Shared"]}
    collection = CollectionPaginateArgs(page=1, page_size=10, sort_by='subject', sort_order='asc')
    result, _ = module.search_mails(ACCOUNT_ID, params, collection)

    assert result[0]['rights'] == {right: 1 for right in FOLDER_PERMISSION_CODE_TO_RIGHT.values()}
    assert result[1]['rights'] == {'user_can_view_folder': 1, 'user_can_read_mails': 1}
    assert result[2]['rights'] == {'user_can_view_folder': 1, 'user_can_read_mails': 1}


def test_search_mails_fetches_rights_once_per_folder(monkeypatch):
    """Rights are fetched in one call, for the searched folders only, whatever the number of mails."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.list_folders_result = [
        {'name': 'INBOX', 'path': 'INBOX', 'selectable': True},
        {'name': 'Sent',  'path': 'Sent',  'selectable': True},
    ]
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid=str(i), folder='INBOX') for i in range(5)
    ]

    module.search_mails(ACCOUNT_ID, {"folders": ["all"]}, CollectionPaginateArgs(page=1, page_size=10))

    assert fake_client.get_my_rights_raw_for_folders_calls == [['INBOX', 'Sent']]


def test_search_mails_without_content_when_contents_excluded(monkeypatch):
    """Test that search_mails_without_content is used when 'contents' is excluded via fields."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='1', subject='Test'),
    ]
    without_content_called = []
    original = fake_client.search_mails_without_content
    def tracking_without(folders, criteria):
        without_content_called.append(1)
        return original(folders, criteria)
    fake_client.search_mails_without_content = tracking_without

    # fields_action='include' + 'contents' not in fields => without_content=True
    collection = CollectionPaginateArgs(page=1, page_size=10, fields='subject,from', fields_action='include')
    module.search_mails(ACCOUNT_ID, {}, collection)

    assert len(without_content_called) == 1


def test_search_mails_with_content_when_contents_included(monkeypatch):
    """Test that search_mails_with_content is used when 'contents' is explicitly included."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='1', subject='Test'),
    ]
    with_content_called = []
    original = fake_client.search_mails_with_content
    def tracking_with(folders, criteria):
        with_content_called.append(1)
        return original(folders, criteria)
    fake_client.search_mails_with_content = tracking_with

    # fields_action='include' + 'contents' in fields => with_content
    collection = CollectionPaginateArgs(page=1, page_size=10, fields='subject,contents', fields_action='include')
    module.search_mails(ACCOUNT_ID, {}, collection)

    assert len(with_content_called) == 1


def test_search_mails_invalid_start_date_raises(monkeypatch):
    """Test that an invalid start date in date_range raises RequestException."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = []

    params = {"date_range": {"start": "not-a-date"}}
    collection = CollectionPaginateArgs(page=1, page_size=10)

    with pytest.raises(RequestException):
        module.search_mails(ACCOUNT_ID, params, collection)


def test_search_mails_invalid_end_date_raises(monkeypatch):
    """Test that an invalid end date in date_range raises RequestException."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = []

    params = {"date_range": {"end": "not-a-date"}}
    collection = CollectionPaginateArgs(page=1, page_size=10)

    with pytest.raises(RequestException):
        module.search_mails(ACCOUNT_ID, params, collection)


def test_search_mails_valid_date_range(monkeypatch):
    """Test that a valid date_range does not raise and returns results."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.search_mails_result = [
        _make_search_mail_dict(uid='1', subject='Recent mail'),
    ]

    params = {"date_range": {"start": "2024-01-01", "end": "2024-12-31"}}
    collection = CollectionPaginateArgs(page=1, page_size=10)
    result, total = module.search_mails(ACCOUNT_ID, params, collection)

    assert total == 1
    assert result[0]['subject'] == 'Recent mail'


def _make_email_message_with_pdf_attachment(subject='Has PDF'):
    """Build a multipart email message with a real PDF attachment."""
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.mime.base import MIMEBase
    from email import encoders

    msg = MIMEMultipart()
    msg['Subject'] = subject
    msg['From'] = 'sender@example.com'
    msg['To'] = 'recipient@example.com'
    msg['Date'] = 'Mon, 1 Jan 2024 10:00:00 +0000'

    msg.attach(MIMEText('Body content', 'plain'))

    pdf_part = MIMEBase('application', 'pdf')
    pdf_part.set_payload(b'%PDF-1.4 fake pdf content')
    encoders.encode_base64(pdf_part)
    pdf_part.add_header('Content-Disposition', 'attachment', filename='doc.pdf')
    msg.attach(pdf_part)

    return msg


def test_search_mails_attachment_type_filter(monkeypatch):
    """Test post-filtering by attachment_type extension."""
    module, fake_client = _make_module(monkeypatch)

    msg_with_pdf = _make_email_message_with_pdf_attachment(subject='Has PDF')
    msg_no_pdf   = _make_email_message(subject='No PDF')

    flags = {'seen': False, 'flagged': False, 'answered': False,
             'forwarded': False, 'deleted': False, 'all': []}

    fake_client.search_mails_result = [
        ('INBOX', {'uid': '1', 'mail': msg_with_pdf, 'flags': flags, 'size': 300, 'folder': 'INBOX'}),
        ('INBOX', {'uid': '2', 'mail': msg_no_pdf,   'flags': flags, 'size': 100, 'folder': 'INBOX'}),
    ]

    params = {"attachment_type": ["pdf"]}
    collection = CollectionPaginateArgs(page=1, page_size=10)
    result, total = module.search_mails(ACCOUNT_ID, params, collection)

    # Only the mail that has a pdf attachment should survive the post-filter
    assert total == 1
    assert result[0]['subject'] == 'Has PDF'


def test_search_mails_client_error_propagates(monkeypatch):
    """Test that a RequestException from the client propagates."""
    module, fake_client = _make_module(monkeypatch)

    def failing_search(folders, criteria):
        raise RequestException("IMAP search failed")

    fake_client.search_mails_with_content = failing_search

    collection = CollectionPaginateArgs(page=1, page_size=10)
    with pytest.raises(RequestException, match="IMAP search failed"):
        module.search_mails(ACCOUNT_ID, {}, collection)


# ========== Tests for empty_folder ==========

def test_empty_folder_success_trash(monkeypatch):
    """Test successfully emptying a TRASH folder."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Trash',
        'path': 'Trash',
        'type': 'trash',
        'subscribed': 1,
        'children': []
    }
    fake_client.empty_folder_result = 10

    result = module.empty_folder(ACCOUNT_ID, "Trash")
    
    assert result['mails_deleted'] == 10


def test_empty_folder_success_junk(monkeypatch):
    """Test successfully emptying a JUNK folder."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Junk',
        'path': 'Junk',
        'type': 'junk',
        'subscribed': 1,
        'children': []
    }
    fake_client.empty_folder_result = 25

    result = module.empty_folder(ACCOUNT_ID, "Junk")
    
    assert result['mails_deleted'] == 25


def test_empty_folder_inbox_raises(monkeypatch):
    """Test that emptying INBOX folder raises RequestException."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'INBOX',
        'path': 'INBOX',
        'type': 'inbox',
        'subscribed': 1,
        'children': []
    }

    with pytest.raises(RequestException, match="cannot be emptied"):
        module.empty_folder(ACCOUNT_ID, "INBOX")


def test_empty_folder_sent_raises(monkeypatch):
    """Test that emptying SENT folder raises RequestException."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Sent',
        'path': 'Sent',
        'type': 'sent',
        'subscribed': 1,
        'children': []
    }

    with pytest.raises(RequestException, match="cannot be emptied"):
        module.empty_folder(ACCOUNT_ID, "Sent")


def test_empty_folder_draft_raises(monkeypatch):
    """Test that emptying DRAFT folder raises RequestException."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Drafts',
        'path': 'Drafts',
        'type': 'draft',
        'subscribed': 1,
        'children': []
    }

    with pytest.raises(RequestException, match="cannot be emptied"):
        module.empty_folder(ACCOUNT_ID, "Drafts")


def test_empty_folder_custom_folder_raises(monkeypatch):
    """Test that emptying a custom/normal folder raises RequestException."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'MyFolder',
        'path': 'MyFolder',
        'type': 'folder',
        'subscribed': 1,
        'children': []
    }

    with pytest.raises(RequestException, match="cannot be emptied"):
        module.empty_folder(ACCOUNT_ID, "MyFolder")


def test_empty_folder_empty_trash(monkeypatch):
    """Test emptying a folder that is already empty."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Trash',
        'path': 'Trash',
        'type': 'trash',
        'subscribed': 1,
        'children': []
    }
    fake_client.empty_folder_result = 0

    result = module.empty_folder(ACCOUNT_ID, "Trash")
    
    assert result['mails_deleted'] == 0


def test_empty_folder_with_client_error(monkeypatch):
    """Test empty_folder propagates client error."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Trash',
        'path': 'Trash',
        'type': 'trash',
        'subscribed': 1,
        'children': []
    }
    
    def empty_folder_error(folder_path):
        raise RequestException("Connection lost")
    
    fake_client.empty_folder = empty_folder_error

    with pytest.raises(RequestException, match="Connection lost"):
        module.empty_folder(ACCOUNT_ID, "Trash")


def test_empty_folder_case_insensitive_type(monkeypatch):
    """Test that folder type matching is case-insensitive."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Trash',
        'path': 'Trash',
        'type': 'TRASH',  # uppercase
        'subscribed': 1,
        'children': []
    }
    fake_client.empty_folder_result = 5

    result = module.empty_folder(ACCOUNT_ID, "Trash")
    
    assert result['mails_deleted'] == 5


def test_empty_folder_junk_uppercase(monkeypatch):
    """Test that JUNK folder type works in uppercase."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Junk',
        'path': 'Junk',
        'type': 'JUNK',  # uppercase
        'subscribed': 1,
        'children': []
    }
    fake_client.empty_folder_result = 15

    result = module.empty_folder(ACCOUNT_ID, "Junk")
    
    assert result['mails_deleted'] == 15


def test_empty_folder_with_get_one_folder_error(monkeypatch):
    """Test empty_folder when get_one_folder fails."""
    module, fake_client = _make_module(monkeypatch)
    
    def get_one_folder_error(folder_path):
        raise RequestException("Folder not found")
    
    fake_client.get_one_folder = get_one_folder_error

    with pytest.raises(RequestException, match="Folder not found"):
        module.empty_folder(ACCOUNT_ID, "NonExistent")


def test_empty_folder_with_large_mails_count(monkeypatch):
    """Test emptying a folder with large number of mails."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'Trash',
        'path': 'Trash',
        'type': 'trash',
        'subscribed': 1,
        'children': []
    }
    fake_client.empty_folder_result = 5000

    result = module.empty_folder(ACCOUNT_ID, "Trash")

    assert result['mails_deleted'] == 5000


def test_empty_folder_missing_type_in_response(monkeypatch):
    """Test empty_folder when folder response is missing type field."""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_one_folder_result = {
        'name': 'SomeFolder',
        'path': 'SomeFolder',
        # missing 'type' field
        'subscribed': 1,
        'children': []
    }

    # Should raise because type defaults to empty string which is not TRASH or JUNK
    with pytest.raises(RequestException, match="cannot be emptied"):
        module.empty_folder(ACCOUNT_ID, "SomeFolder")


# ========== Mail folder shares use the IMAP login (login_mail_server), not the SOGo uid ==========

def test_get_folder_share_skips_owner_by_imap_login(monkeypatch):
    """The owner's IMAP ACL entry is its IMAP login (any case), which may differ from its SOGo uid."""
    module, fake_client = _make_module(monkeypatch)
    module.user.uid = "john"
    module.user.login_mail_server = "john.doe@example.com"
    fake_client.get_acl_raw_result = [("John.Doe@example.com", "lrswipkxtea"), ("user1@example.com", "lr")]

    result = module.get_folder_share(MAIN_ACCOUNT_ID, "INBOX")

    assert [entry.to_user for entry in result] == ["user1@example.com"]


def test_share_with_own_imap_login_raises(monkeypatch):
    module, fake_client = _make_module(monkeypatch)
    module.user.uid = "john"
    module.user.login_mail_server = "john.doe@example.com"

    with pytest.raises(RequestException) as exc_info:
        module.patch_folder_share(MAIN_ACCOUNT_ID, "INBOX", [{"uid": "john.doe@example.com", "rights": {"user_can_view_folder": 1}}])

    assert exc_info.value.error == err.ERROR_SHARE_CANNOT_SHARE_WITH_SELF
    assert fake_client.set_acl_raw_calls == []


def test_put_folder_share_keeps_entry_whatever_the_case(monkeypatch):
    """An IMAP identifier read back in another case is the same target: not revoked"""
    module, fake_client = _make_module(monkeypatch)
    fake_client.get_acl_raw_result = [("Bob@Example.com", "l")]

    module.put_folder_share(MAIN_ACCOUNT_ID, "INBOX", [{"uid": "bob@example.com", "rights": {"user_can_view_folder": 1}}])

    assert fake_client.delete_acl_calls == []


# ===========================================================================
# Tests: calendar invitations exposed as attachments
# ===========================================================================

ICS_BODY = b"BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:e34b3139-0bc6\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
TOP_LEVEL_INVITATION_HEADERS = b"Subject: Invitation\r\nContent-Type: text/calendar; method=REQUEST\r\n\r\n"


def _parse_raw_mail(monkeypatch, raw_mail: bytes, **extra_info) -> dict:
    module, _ = _make_module(monkeypatch)
    return module._parse_mail({"uid": 148, "mail": message_from_bytes(raw_mail, policy=default_policy),
                               "flags": {}, "size": len(raw_mail), **extra_info})


def test_parse_mail_exposes_invitation_as_ics_attachment(monkeypatch):
    parsed = _parse_raw_mail(monkeypatch, TOP_LEVEL_INVITATION_HEADERS + ICS_BODY)
    assert parsed["has_attachment"] is True
    assert parsed["attachments"] == [{"filename": "e34b3139-0bc6.ics", "contentType": "text/calendar",
                                      "size": len(ICS_BODY), "extension": "ics"}]
    assert parsed["mail_type"] == ["event"]


def test_parse_mail_does_not_duplicate_named_ics_attachment(monkeypatch):
    raw_mail = (b'Subject: Invitation\r\nContent-Type: multipart/mixed; boundary="b"\r\n\r\n'
                b'--b\r\nContent-Type: text/calendar; method=REQUEST\r\n\r\n' + ICS_BODY +
                b'--b\r\nContent-Type: application/ics; name="invite.ics"\r\n'
                b'Content-Disposition: attachment; filename="invite.ics"\r\n\r\n' + ICS_BODY +
                b'--b--\r\n')
    parsed = _parse_raw_mail(monkeypatch, raw_mail)
    assert [att["filename"] for att in parsed["attachments"]] == ["invite.ics"]
    assert parsed["has_attachment"] is True


def test_parse_mail_without_content_top_level_invitation_has_attachment(monkeypatch):
    parsed = _parse_raw_mail(monkeypatch, TOP_LEVEL_INVITATION_HEADERS, has_attachment=False, has_event=True)
    assert parsed["has_attachment"] is True


def test_parse_mail_without_content_nested_invitation_has_attachment(monkeypatch):
    headers = b'Subject: Invitation\r\nContent-Type: multipart/alternative; boundary="b"\r\n\r\n'
    parsed = _parse_raw_mail(monkeypatch, headers, has_attachment=False, has_event=True)
    assert parsed["has_attachment"] is True
    assert parsed["mail_type"] == ["event"]


def test_parse_mail_plain_mail_has_no_attachment(monkeypatch):
    parsed = _parse_raw_mail(monkeypatch, b"Subject: Hello\r\nContent-Type: text/plain\r\n\r\nHello\r\n")
    assert parsed["has_attachment"] is False
    assert parsed["attachments"] == []

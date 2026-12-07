"""
User mail folder names (SOGO_U_*_FOLDER_NAME): empty unless the user chose one, so the domain
folder names (SOGO_D_MAIL_DRAFT, _SENT, _TRASH, _JUNK, _TEMPLATE) apply.
"""
from app.config.settings.UserSettings import UserMailViewSettings, UserMailViewSettingsObj
from app.utils import constants as cs


def _folder_map(raw: dict) -> dict:
    return UserMailViewSettingsObj(UserMailViewSettings().load(raw)).get_user_mail_folder_map()


def test_no_user_folder_name_by_default():
    # The Templates folder used to default to "Templates", hiding SOGO_D_MAIL_TEMPLATE
    assert not _folder_map({})


def test_user_folder_names_override_only_the_ones_set():
    assert _folder_map({"SOGO_U_TEMPLATE_FOLDER_NAME": "Modeles", "SOGO_U_SENT_FOLDER_NAME": "Envoyes"}) == {
        cs.MAIL_FOLDER_TEMPLATE: "Modeles",
        cs.MAIL_FOLDER_SENT: "Envoyes",
    }

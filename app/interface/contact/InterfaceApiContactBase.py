from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from app.config.settings.DomainSettings import (
    CalendarContactSettings, CalendarContactSettingsObj, UserModuleSettings, UserModuleSettingsObj,
)
from app.interface.share.AnyoneChecker import AnyoneChecker
from app.module.auth.ModuleUserSource import ModuleUserSource
from app.module.contact.ModuleContact import ModuleContact
from app.module.contact.serializer.CardAddressBookSerializerDict import CardAddressBookSerializerDict
from app.module.contact.serializer.CardAddressBooksSerializerList import CardAddressBooksSerializerList
from app.module.contact.serializer.CardContactAutocompleteSerializerList import CardContactAutocompleteSerializerList
from app.module.contact.serializer.CardListAutocompleteSerializerList import CardListAutocompleteSerializerList
from app.module.contact.serializer.CardContactDeserializerDict import CardContactDeserializerDict
from app.module.contact.serializer.CardListDeserializerDict import CardListDeserializerDict
from app.module.contact.serializer.CardListSerializerDict import CardListSerializerDict
from app.module.contact.serializer.CardListsSerializerList import CardListsSerializerList
from app.module.contact.serializer.CardContactSerializerDict import CardContactSerializerDict
from app.module.contact.serializer.CardContactsSerializerList import CardContactsSerializerList
from app.module.contact.serializer.CardGABAutocompleteSerializerList import CardGABAutocompleteSerializerList
from app.module.user.ModuleUserProfile import ModuleUserProfile
from app.service import sogo_agent, sogo_cache
from app.auth.User import User
from app.utils.db.Condition import Order

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs


class ListingPage(TypedDict):
    """The page of a listing a request asks for, given as it is to the contact module."""

    search: str | None
    offset: int
    limit: int
    sort_by: str | None
    order: Order


class InterfaceApiContactBase:  # pylint: disable=too-many-instance-attributes
    """Base of the contact interfaces of the REST API: the user, the settings, the modules and the serializers of a
    request."""

    def __init__(self, process_setting: ProcessSetting, user_domain_settings: dict, user: User) -> None:
        self.user: User = user
        self._process_setting: ProcessSetting = process_setting
        self._user_domain_settings: dict = user_domain_settings
        self.settings: CalendarContactSettingsObj = CalendarContactSettingsObj(
            user_domain_settings[CalendarContactSettings.subparent]
        )
        self._user_module_settings: UserModuleSettingsObj = UserModuleSettingsObj(
            user_domain_settings[UserModuleSettings.subparent]
        )
        self.module: ModuleContact = ModuleContact(process_setting, cache=sogo_cache(), agent=sogo_agent())
        self._user_module: ModuleUserProfile = ModuleUserProfile(process_setting, user_domain_settings)
        self._user_source_module: ModuleUserSource = ModuleUserSource.init_from_domain_settings(user_domain_settings)
        # "anyone" shares apply to the user of the request when they can see the owner (checked per owner, cached)
        self.module.set_anyone_scope(AnyoneChecker(process_setting, user_domain_settings, user, self._user_source_module,
                                                   "contact", sogo_cache()).scope())
        self._share_targets: dict[str, User] = {}
        self._addressbook_serializer: CardAddressBookSerializerDict = CardAddressBookSerializerDict()
        self._addressbooks_serializer: CardAddressBooksSerializerList = CardAddressBooksSerializerList()
        self._contact_serializer: CardContactSerializerDict = CardContactSerializerDict()
        self._contacts_serializer: CardContactsSerializerList = CardContactsSerializerList()
        self._contact_deserializer: CardContactDeserializerDict = CardContactDeserializerDict()
        self._autocomplete_serializer: CardContactAutocompleteSerializerList = CardContactAutocompleteSerializerList()
        self._list_autocomplete_serializer: CardListAutocompleteSerializerList = CardListAutocompleteSerializerList()
        self._gab_autocomplete_serializer: CardGABAutocompleteSerializerList = CardGABAutocompleteSerializerList()
        self._list_serializer: CardListSerializerDict = CardListSerializerDict()
        self._lists_serializer: CardListsSerializerList = CardListsSerializerList()
        self._list_deserializer: CardListDeserializerDict = CardListDeserializerDict()

    @staticmethod
    def _listing_page(collection_param: CollectionPaginateArgs, search: str | None) -> ListingPage:
        """Return the page of a listing the request asks for: its search, its offset, its size and its sort."""
        return ListingPage(
            search=search,
            offset=collection_param.first_item,
            limit=collection_param.page_size,
            sort_by=collection_param.sort_by,
            order=Order.DESC if collection_param.sort_order == "desc" else Order.ASC,
        )

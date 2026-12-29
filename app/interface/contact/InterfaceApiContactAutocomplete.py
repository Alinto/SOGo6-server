from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api
from app.interface.contact.InterfaceApiContactBase import InterfaceApiContactBase

if TYPE_CHECKING:
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs, CustomPaginateResponse

#Most resources a resource search returns, all user sources together
RESOURCE_SEARCH_MAX = 1000


class InterfaceApiContactAutocomplete(InterfaceApiContactBase):
    """Interface of the autocompletion of the recipients of a mail of the REST API: contacts, lists and
    directories, and of the search of the resources of the directories."""

    def autocomplete(self, query: str, entry_type: str | None = None) -> tuple[dict[str, Any], int]:
        """Return lightweight recipient suggestions (contacts one per email, plus distribution lists).

        Below the domain's autocompletion minimum length the result is an empty list rather than an
        error (standard autocomplete behaviour). The search spans all the user's address books; contacts, lists and
        global address books are each capped at the domain's SOGO_D_AUTOCOMPLETION_LIMIT. A list surfaces as a
        suggestion carrying its member_count instead of an email address.

        :param query: Partial name or email typed by the user.
        :param entry_type: None for everything, "user" to leave the directory resources out, "resource" for the
            directory resources only (see _resource_suggestions).
        :return: API envelope with a ``suggestions`` list, plus HTTP status code.
        """
        try:
            if len(query.strip()) < self._user_module_settings.SOGO_D_AUTOCOMPLETION_MIN_LEN:
                return create_api_base_response({"suggestions": []})

            limit: int = self._user_module_settings.SOGO_D_AUTOCOMPLETION_LIMIT
            if entry_type == "resource":
                return create_api_base_response({"suggestions": self._resource_suggestions(query, limit)})

            #Personnal AddressBooks (owned + subscribed shared ones)
            contacts, _ = self.module.get_contacts(self.user, search=query, limit=limit, resolve_images=False)
            lists = self.module.search_all_lists(self.user, search=query, limit=limit)

            #Global AddressBooks
            module_us = ModuleUserSource.init_from_domain_settings(self._user_domain_settings)
            gab = module_us.search_for_all_us(search=query, user=self.user, limit=limit,
                                              exclude_resources=entry_type == "user")

            suggestions: list[dict[str, Any]] = (
                self._gab_autocomplete_serializer.serialize(gab)
                + self._autocomplete_serializer.serialize(contacts)
                + self._list_autocomplete_serializer.serialize(lists)
            )
            return create_api_base_response({"suggestions": suggestions})
        except RequestException as ex:
            logger_api.error("autocomplete failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def gab_autocomplete(self, query: str, entry_type: str | None = None) -> tuple[dict[str, Any], int]:
        """Return lightweight suggestions from the directory only (the user sources), for sharing and subscribing.

        Below the domain's autocompletion minimum length the result is an empty list rather than an
        error (standard autocomplete behaviour). Capped at the domain's SOGO_D_AUTOCOMPLETION_LIMIT.

        :param query: Partial name or email typed by the user.
        :param entry_type: None for everything, "user" to leave the resources out, "resource" for the resources
            only (see _resource_suggestions).
        :return: API envelope with a ``suggestions`` list, plus HTTP status code.
        """
        try:
            if len(query.strip()) < self._user_module_settings.SOGO_D_AUTOCOMPLETION_MIN_LEN:
                return create_api_base_response({"suggestions": []})

            limit: int = self._user_module_settings.SOGO_D_AUTOCOMPLETION_LIMIT
            if entry_type == "resource":
                return create_api_base_response({"suggestions": self._resource_suggestions(query, limit)})

            #Global AddressBooks
            module_us = ModuleUserSource.init_from_domain_settings(self._user_domain_settings)
            gab = module_us.search_for_all_us(search=query, user=self.user, limit=limit,
                                              exclude_resources=entry_type == "user")

            suggestions: list[dict[str, Any]] = (
                self._gab_autocomplete_serializer.serialize(gab)
            )
            return create_api_base_response({"suggestions": suggestions})
        except RequestException as ex:
            logger_api.error("autocomplete failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def search_resources(self, collection_param: CollectionPaginateArgs, search: str) -> CustomPaginateResponse:
        """Search the resources (rooms, equipment...) the user can invite to an event.

        Only the user sources of the domain with US_HAS_RESOURCE are searched, on their US_RESOURCE_SEARCH
        fields; users are never returned (the address book search is unchanged). search is required (checked by the
        API schema): no request reads every resource of the directory. Each resource carries its
        name, address and description (US_RESOURCE_EXTRA_INFO). Sorted by name, paginated: the total count
        goes to the X-Pagination header.

        :return: A tuple (total_count, API response dict, status code).
        """
        try:
            # Every user source is read up to the cap, so the results can be sorted and counted together
            resources: list[dict] = self._user_source_module.search_resources(search.strip(), self.user,
                                                                              limit=RESOURCE_SEARCH_MAX)
            resources.sort(key=lambda r: (str(r["name"]).casefold(), str(r["email"]).casefold()))
            page: list[dict] = resources[collection_param.first_item:collection_param.last_item + 1]
            return len(resources), *create_api_base_response({"resources": page})
        except RequestException as ex:
            logger_api.error("search_resources failed for user %s: %s", self.user.uid, ex)
            return 0, *create_api_base_response(None, ex.error)

    def _resource_suggestions(self, query: str, limit: int) -> list[dict[str, Any]]:
        """Suggestions of the directory resources (rooms, equipment...) for type=resource: the search of
        GET /shared-addressbooks/resources (US_RESOURCE_SEARCH fields, address book visibility), sorted by name,
        each with its ``resource`` details. No personal contacts, no lists.

        :param query: Partial name or email typed by the user.
        :param limit: Maximum number of suggestions.
        :return: The suggestions.
        """
        resources: list[dict] = self._user_source_module.search_resources(query.strip(), self.user, limit=limit)
        resources.sort(key=lambda r: (str(r["name"]).casefold(), str(r["email"]).casefold()))
        return self._gab_autocomplete_serializer.serialize_resources(resources)

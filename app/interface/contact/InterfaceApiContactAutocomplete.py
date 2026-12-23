from __future__ import annotations

from typing import Any

from app.module.auth.ModuleUserSource import ModuleUserSource
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api
from app.interface.contact.InterfaceApiContactBase import InterfaceApiContactBase


class InterfaceApiContactAutocomplete(InterfaceApiContactBase):
    """Interface of the autocompletion of the recipients of a mail of the REST API: contacts, lists and
    directories."""

    def autocomplete(self, query: str) -> tuple[dict[str, Any], int]:
        """Return lightweight recipient suggestions (contacts one per email, plus distribution lists).

        Below the domain's autocompletion minimum length the result is an empty list rather than an
        error (standard autocomplete behaviour). The search spans all the user's address books; contacts, lists and
        global address books are each capped at the domain's SOGO_D_AUTOCOMPLETION_LIMIT. A list surfaces as a
        suggestion carrying its member_count instead of an email address.

        :param query: Partial name or email typed by the user.
        :return: API envelope with a ``suggestions`` list, plus HTTP status code.
        """
        try:
            if len(query.strip()) < self._user_module_settings.SOGO_D_AUTOCOMPLETION_MIN_LEN:
                return create_api_base_response({"suggestions": []})

            limit: int = self._user_module_settings.SOGO_D_AUTOCOMPLETION_LIMIT

            #Personnal AddressBooks (owned + subscribed shared ones)
            contacts, _ = self.module.get_contacts(self.user, search=query, limit=limit, resolve_images=False)
            lists = self.module.search_all_lists(self.user, search=query, limit=limit)

            #Global AddressBooks
            module_us = ModuleUserSource.init_from_domain_settings(self._user_domain_settings)
            gab = module_us.search_for_all_us(search=query, user=self.user, limit=limit)

            suggestions: list[dict[str, Any]] = (
                self._gab_autocomplete_serializer.serialize(gab)
                + self._autocomplete_serializer.serialize(contacts)
                + self._list_autocomplete_serializer.serialize(lists)
            )
            return create_api_base_response({"suggestions": suggestions})
        except RequestException as ex:
            logger_api.error("autocomplete failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def gab_autocomplete(self, query: str) -> tuple[dict[str, Any], int]:
        """Return lightweight recipient suggestions with only user source for sharing.

        Below the domain's autocompletion minimum length the result is an empty list rather than an
        error (standard autocomplete behaviour). The search spans all the user's address books; contacts, lists and
        global address books are each capped at the domain's SOGO_D_AUTOCOMPLETION_LIMIT. A list surfaces as a
        suggestion carrying its member_count instead of an email address.

        :param query: Partial name or email typed by the user.
        :return: API envelope with a ``suggestions`` list, plus HTTP status code.
        """
        try:
            if len(query.strip()) < self._user_module_settings.SOGO_D_AUTOCOMPLETION_MIN_LEN:
                return create_api_base_response({"suggestions": []})

            #Global AddressBooks
            module_us = ModuleUserSource.init_from_domain_settings(self._user_domain_settings)
            gab = module_us.search_for_all_us(search=query, user=self.user, limit=self._user_module_settings.SOGO_D_AUTOCOMPLETION_LIMIT)

            suggestions: list[dict[str, Any]] = (
                self._gab_autocomplete_serializer.serialize(gab)
            )
            return create_api_base_response({"suggestions": suggestions})
        except RequestException as ex:
            logger_api.error("autocomplete failed for user %s: %s", self.user.uid, ex)
            return create_api_base_response(None, ex.error)

from __future__ import annotations

from typing import Any

from app.module.contact.jobs.ContactJobKind import ContactJobKind
from app.module.contact.model.enums.ContactExportFormat import ContactExportFormat
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.errors import ERROR_CONTACT_EXPORT_FORMAT_UNSUPPORTED
from app.utils.exceptions import RequestException
from app.utils.logger.logger import logger_api
from app.interface.contact.InterfaceApiContactBase import InterfaceApiContactBase


class InterfaceApiContactExportImport(InterfaceApiContactBase):
    """Interface of the import and the export of the address books, contacts and lists of the REST API, run by
    the agent."""

    def import_addressbook(self, document: str, fmt: str) -> tuple[dict[str, Any], int]:
        """Enqueue an import of a document as a NEW address book and return its ``job_id`` (202).

        The caller polls ``GET /jobs/<job_id>`` until SUCCESS; the import counters plus the created
        book key/name are then in the job result.

        :param document: The decoded upload content.
        :param fmt: Source format ('json' / 'vcard3' / 'vcard4' / 'ldif'), validated by the route schema.
        """
        return self._enqueue_import(ContactJobKind.ADDRESSBOOK, None, document, fmt)

    def import_contact(self, key: str, document: str, fmt: str) -> tuple[dict[str, Any], int]:
        """Enqueue an import of contacts into an existing book and return its ``job_id`` (202)."""
        return self._enqueue_import(ContactJobKind.CONTACT, key, document, fmt)

    def import_list(self, key: str, document: str, fmt: str) -> tuple[dict[str, Any], int]:
        """Enqueue an import of distribution lists into an existing book and return its ``job_id`` (202)."""
        return self._enqueue_import(ContactJobKind.LIST, key, document, fmt)

    def _enqueue_import(
        self, kind: ContactJobKind, addressbook_key: str | None, document: str, fmt: str,
    ) -> tuple[dict[str, Any], int]:
        """Offload the document and enqueue an import job; shared by the three import endpoints."""
        try:
            job_id: str = self.module.enqueue_import(
                self.user, kind, addressbook_key, document, fmt,
            )
            return create_api_base_response({"job_id": job_id}, code=202)
        except RequestException as ex:
            logger_api.error("enqueue_import (%s) failed for user %s: %s", kind, self.user.uid, ex)
            return create_api_base_response(None, ex.error)

    def export_addressbook(self, key: str, accept: str) -> tuple[dict[str, Any], int]:
        """Enqueue an export of a whole address book and return its ``job_id`` (202).

        The serialization is negotiated from the Accept header at enqueue time (the worker has no
        HTTP context); the caller fetches the document from ``GET /jobs/<job_id>/result``.
        """
        return self._enqueue_export(ContactJobKind.ADDRESSBOOK, key, None, accept)

    def export_contact(self, addressbook_key: str, key: str, accept: str) -> tuple[dict[str, Any], int]:
        """Enqueue an export of a single contact and return its ``job_id`` (202)."""
        return self._enqueue_export(ContactJobKind.CONTACT, addressbook_key, key, accept)

    def export_list(self, addressbook_key: str, key: str, accept: str) -> tuple[dict[str, Any], int]:
        """Enqueue an export of a single distribution list and return its ``job_id`` (202)."""
        return self._enqueue_export(ContactJobKind.LIST, addressbook_key, key, accept)

    def _enqueue_export(
        self, kind: ContactJobKind, addressbook_key: str, item_key: str | None, accept: str,
    ) -> tuple[dict[str, Any], int]:
        """Resolve the export format from Accept and enqueue an export job; shared by the three endpoints."""
        try:
            export_format: ContactExportFormat | None = self._negotiate_export_format(accept)
            if export_format is None:
                return create_api_base_response(None, ERROR_CONTACT_EXPORT_FORMAT_UNSUPPORTED)
            job_id: str = self.module.enqueue_export(
                self.user, kind, addressbook_key, item_key, export_format.name,
            )
            return create_api_base_response({"job_id": job_id}, code=202)
        except RequestException as ex:
            logger_api.error("enqueue_export (%s) failed for user %s key %s: %s",
                             kind, self.user.uid, addressbook_key, ex)
            return create_api_base_response(None, ex.error)

    @staticmethod
    def _negotiate_export_format(accept: str) -> ContactExportFormat | None:
        """Resolve the export format from an Accept header value.

        Empty or wildcard accepts default to vCard 3.0 - the only dialect Apple / Google / Outlook all
        import reliably (vCard 4.0 imports blank in Apple Contacts). application/json selects JSON,
        text/ldif selects LDIF; a text/vcard accept yields 4.0 only when it carries version=4, else 3.0.
        Any other explicit type yields None so the caller answers 406.
        """
        value: str = accept.lower()
        if not value or "*/*" in value:
            return ContactExportFormat.VCARD3
        if "application/json" in value:
            return ContactExportFormat.JSON
        if "text/ldif" in value:
            return ContactExportFormat.LDIF
        if "text/vcard" in value or "text/x-vcard" in value:
            return ContactExportFormat.VCARD4 if "version=4" in value else ContactExportFormat.VCARD3
        return None

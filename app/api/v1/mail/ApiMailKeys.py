from typing import TYPE_CHECKING

from io import BytesIO
from flask import g, request, send_file
from flask.views import MethodView
from flask.typing import ResponseReturnValue
from flask_smorest import Blueprint

from app.interface.mail.InterfaceApiMailKeys import InterfaceApiMailKeys
from app.utils.api.ApiBaseResponse import create_api_base_response
from app.utils.api.module_access import is_module_disabled
from app.utils.logger.logger import logger_api
from app.utils.exceptions import RequestException
from app.utils import errors as err

from app.api.v1.mail.schemas.keys import (
    ContactKeyImportSchema,
    ContactKeysQuerySchema,
    DeleteOwnKeyQuerySchema,
    EmptyResponseSchema,
    KeyListResponseSchema,
    KeyResponseSchema,
    LookupQuerySchema,
    LookupResponseSchema,
    PgpKeySchema,
    SmimeImportSchema,
)

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.auth.User import User

blp = Blueprint("Mail Keys", __name__, url_prefix="/mailboxes/<string:account_id>/keys",
                description="S/MIME certificates and OpenPGP keys of a mail account")
blp_contacts = Blueprint("Mail Contact Keys", __name__, url_prefix="/keys",
                         description="Public keys of the correspondents, lookup for the composer")


def _init_interface() -> ResponseReturnValue | None:
    if is_module_disabled("mail"):
        return create_api_base_response(None, err.ERROR_MODULE_DISABLED)
    process: ProcessSetting = g.process_settings
    user: User = g.user
    g.inter = InterfaceApiMailKeys(process_setting=process, user=user, user_domain=g.user_domain_settings)
    return None


@blp.before_request
def init_mail_keys() -> ResponseReturnValue | None:
    """Initialize the keys interface."""
    logger_api.debug("Calling before_request for ApiMailKeys")
    return _init_interface()


@blp_contacts.before_request
def init_mail_contact_keys() -> ResponseReturnValue | None:
    """Initialize the keys interface."""
    logger_api.debug("Calling before_request for ApiMailContactKeys")
    return _init_interface()


def _read_upload(files: dict) -> bytes:
    upload = files.get("file")
    if upload is None:
        raise RequestException(err.ERROR_CRYPTO_BAD_KEY_FILE.m, error=err.ERROR_CRYPTO_BAD_KEY_FILE)
    # Read one byte more than the limit to detect a too large file without reading it all
    return upload.read(64 * 1024 + 1)


############
# OWN KEYS #
############

@blp.route("")
class ApiMailKeysList(MethodView):
    """Own keys of a mail account."""

    @blp.response(200, KeyListResponseSchema, example=KeyListResponseSchema.example())
    def get(self, account_id: str) -> ResponseReturnValue:
        """List the S/MIME certificates and OpenPGP keys of the account (never the private part)."""
        interface: InterfaceApiMailKeys = g.inter
        return interface.list_own_keys(account_id)


@blp.route("/smime")
class ApiMailKeysSmime(MethodView):
    """Import a S/MIME certificate."""
    accepted_content_types = {"multipart/form-data"}

    @blp.arguments(SmimeImportSchema, location="files", content_type="multipart/form-data")
    @blp.response(200, KeyResponseSchema, example=KeyResponseSchema.example())
    def post(self, files: dict, account_id: str) -> ResponseReturnValue:
        """Import a PKCS#12 file (.p12/.pfx) with its password.

        multipart/form-data fields: ``file`` and ``password``.
        Refused if the password is wrong, if there is no private key, if no address of the account is in
        the certificate, if it is expired or has no emailProtection usage. The password is never stored.
        """
        interface: InterfaceApiMailKeys = g.inter
        return interface.import_smime_key(account_id, _read_upload(files), request.form.get("password", ""))


@blp.route("/pgp")
class ApiMailKeysPgp(MethodView):
    """Import an OpenPGP key."""

    @blp.arguments(PgpKeySchema, example=PgpKeySchema.example(), error_status_code=400)
    @blp.response(200, KeyResponseSchema, example=KeyResponseSchema.example())
    def post(self, key_data: dict, account_id: str) -> ResponseReturnValue:
        """Import an ASCII-armored secret key (``armored`` + ``passphrase``). SOGo does not generate keys."""
        interface: InterfaceApiMailKeys = g.inter
        return interface.import_pgp_key(account_id, key_data)


@blp.route("/<string:key_hash>/public")
class ApiMailKeysPublic(MethodView):
    """Public part of an own key."""

    def get(self, account_id: str, key_hash: str) -> ResponseReturnValue:
        """Download the certificate (.pem) or the public key (.asc), to share it."""
        interface: InterfaceApiMailKeys = g.inter
        result = interface.download_own_public_key(account_id, key_hash)
        if len(result) == 2:
            return result
        data, filename, mimetype = result
        return send_file(BytesIO(data), mimetype=mimetype, as_attachment=True, download_name=filename)


@blp.route("/<string:key_hash>")
class ApiMailKeysOne(MethodView):
    """One own key."""

    @blp.arguments(DeleteOwnKeyQuerySchema, location="query")
    @blp.response(200, EmptyResponseSchema)
    def delete(self, query_args: dict, account_id: str, key_hash: str) -> ResponseReturnValue:
        """Delete an own key. Needs ``confirm=true``: the mails encrypted for this key become unreadable."""
        interface: InterfaceApiMailKeys = g.inter
        return interface.delete_own_key(account_id, key_hash, query_args["confirm"])


################
# CONTACT KEYS #
################

@blp_contacts.route("/contacts")
class ApiMailContactKeys(MethodView):
    """Public keys of the correspondents."""

    @blp_contacts.arguments(ContactKeysQuerySchema, location="query")
    @blp_contacts.response(200, KeyListResponseSchema, example=KeyListResponseSchema.example())
    def get(self, query_args: dict) -> ResponseReturnValue:
        """List the public keys of the correspondents."""
        interface: InterfaceApiMailKeys = g.inter
        return interface.list_contact_keys(query_args.get("protocol"))

    accepted_content_types = {"multipart/form-data"}

    @blp_contacts.arguments(ContactKeyImportSchema, location="files", content_type="multipart/form-data")
    @blp_contacts.response(200, KeyResponseSchema, example=KeyResponseSchema.example())
    def post(self, files: dict) -> ResponseReturnValue:
        """Import the certificate (.cer/.pem) or OpenPGP public key (.asc) of a correspondent.

        multipart/form-data fields: ``file`` and, optionally, ``email`` (address to file the key under,
        it must be in the key; default to the first address of the key) and ``dry_run`` (``true``: the key
        is only read and described, plus ``already_known``, not saved; to show its fingerprint first).
        """
        interface: InterfaceApiMailKeys = g.inter
        return interface.import_contact_key(_read_upload(files), request.form.get("email") or None,
                                            dry_run=request.form.get("dry_run", "").lower() in ("1", "true"))


@blp_contacts.route("/contacts/<string:key_hash>")
class ApiMailContactKeysOne(MethodView):
    """One key of a correspondent."""

    @blp_contacts.response(200, EmptyResponseSchema)
    def delete(self, key_hash: str) -> ResponseReturnValue:
        """Delete the key of a correspondent."""
        interface: InterfaceApiMailKeys = g.inter
        return interface.delete_contact_key(key_hash)


@blp_contacts.route("/lookup")
class ApiMailKeysLookup(MethodView):
    """Recipients lookup."""

    @blp_contacts.arguments(LookupQuerySchema, location="query")
    @blp_contacts.response(200, LookupResponseSchema, example=LookupResponseSchema.example())
    def get(self, query_args: dict) -> ResponseReturnValue:
        """For each address, tell if a usable encryption key is known (to enable "encrypt" in the composer)."""
        interface: InterfaceApiMailKeys = g.inter
        return interface.lookup(query_args["protocol"], query_args["emails"])

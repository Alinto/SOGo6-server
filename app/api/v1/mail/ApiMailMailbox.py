from typing import TYPE_CHECKING

from flask import g, send_file
from flask.views import MethodView
from flask.typing import ResponseReturnValue
from flask_smorest import Blueprint

from app.interface.mail.InterfaceApiMailMailbox import InterfaceApiMailMailbox
from app.utils.logger.logger import logger_api
from app.utils.api.ApiBaseResponse import ApiBaseResponse, create_api_base_response
from app.utils.api.module_access import is_module_disabled
from app.utils.errors import ERROR_MODULE_DISABLED
from app.utils.api.paginate_sort_filter import collection_paginate, CustomPaginateResponse, DeletedFilterQueryArgsSchema
from app.api.v1.mail.schemas.mailbox import (
    MailboxCreateSchema,
    MailboxUpdateSchema,
    MailboxResponseSchema,
    MailboxListResponseSchema,
    DelegationCreateSchema,
    DelegationListResponseSchema,
    DelegationResponseSchema,
    MailboxPurgeSchema,
    MailboxPurgeResponseSchema,
    MailboxBatchActionSchema,
    MailboxBatchActionResponseSchema,
    MailboxSearchSchema,
    MailboxSearchResponseSchema,
    MailboxTagsResponseSchema,
)

if TYPE_CHECKING:
    from app.config.settings.ProcessSetting import ProcessSetting
    from app.auth.User import User
    from app.utils.api.paginate_sort_filter import CollectionPaginateArgs

blp = Blueprint("Mail Account", __name__, url_prefix="/mailboxes")


@blp.before_request
def init_mail_config() -> ResponseReturnValue | None:
    """
    Initialize the mail interface and any other required configuration for the request.

    This reads IMAP server and port from g.default_domain_settings if present (domain settings),
    falling back to the previous defaults otherwise.
    """
    logger_api.debug("Calling before_request for ApiMailAccount")
    if is_module_disabled("mail"):
        return create_api_base_response(None, ERROR_MODULE_DISABLED)
    process: ProcessSetting = g.process_settings
    user: User = g.user
    user_domain: dict = g.user_domain_settings

    interface_api = InterfaceApiMailMailbox(
        process_setting=process,
        user=user,
        user_domain=user_domain,
    )
    g.inter = interface_api
    return None


@blp.route("")
class ApiMailBoxes(MethodView):
    """
    API to manage mailboxes.
    """
    @blp.response(200, MailboxListResponseSchema)
    def get(self) -> ResponseReturnValue:
        """
        List all configured mailboxes (0 = main account, others = external accounts)
        """
        logger_api.debug("Calling ApiMailBoxes.get to list all mailboxes")
        interface: InterfaceApiMailMailbox = g.inter
        return interface.list_mailboxes()

    @blp.arguments(MailboxCreateSchema, example=MailboxCreateSchema.example(), error_status_code=400)
    @blp.response(201, MailboxResponseSchema)
    def post(self, mailbox_data: dict) -> ResponseReturnValue:
        """
        Create a new mailbox (add external account)
        """
        logger_api.debug("Calling ApiMailBoxes.post to create a new mailbox with data: %s", mailbox_data)
        interface: InterfaceApiMailMailbox = g.inter
        return interface.create_mailbox(mailbox_data)

@blp.route("/<string:account_id>")
class ApiMailBoxesAccount(MethodView):
    """
    Resource: Mailbox by hash
    """
    @blp.response(200, MailboxResponseSchema)
    def get(self, account_id: str) -> ResponseReturnValue:
        """
        Get a specific account by its hash.
        If account_id is "0", returns the main account.
        Otherwise, returns the external account with the given hash.
        """
        logger_api.debug("Calling ApiMailBoxesAccount.get for account_id: %s", account_id)
        interface: InterfaceApiMailMailbox = g.inter
        return interface.get_mailbox(account_id)

    @blp.arguments(MailboxUpdateSchema, example=MailboxUpdateSchema.example(), error_status_code=400)
    @blp.response(200, MailboxResponseSchema)
    def patch(self, mailbox_data: dict, account_id: str) -> ResponseReturnValue:
        """
        Update mailbox settings
        If account_id is "0", updates the main account
        Otherwise, updates the external account with the given hash
        """
        logger_api.debug("Calling ApiMailBoxesAccount.patch for account_id: %s with data: %s", account_id, mailbox_data)
        interface: InterfaceApiMailMailbox = g.inter
        return interface.update_mailbox(account_id, mailbox_data)

    @blp.response(204, ApiBaseResponse)
    def delete(self, account_id: str) -> ResponseReturnValue:
        """
        Delete a mailbox (only external accounts)
        """
        logger_api.debug("Calling ApiMailBoxesAccount.delete for account_id: %s", account_id)
        interface: InterfaceApiMailMailbox = g.inter
        return interface.delete_mailbox(account_id)



@blp.route("/<string:account_id>/delegate")
class ApiMailBoxesAccountDelegates(MethodView):
    """
    Action: Mailbox Delegations
    """
    @blp.response(200, DelegationListResponseSchema)
    def get(self, account_id: str) -> ResponseReturnValue:
        """
        Get delegates for this mailbox
        
        Note: Currently only supported for main account (account_id="0")
        """
        logger_api.debug("Calling ApiMailBoxesAccountDelegates.get for account_id: %s", account_id)
        interface: InterfaceApiMailMailbox = g.inter
        return interface.get_mailbox_delegates(account_id)

    @blp.arguments(DelegationCreateSchema, example=DelegationCreateSchema.example(), error_status_code=400)
    @blp.response(201, DelegationResponseSchema)
    def post(self, data: dict, account_id: str) -> ResponseReturnValue:
        """
        Create a new delegate for this mailbox
        
        Note: Currently only supported for main account (account_id="0")
        """
        logger_api.debug("Calling ApiMailBoxesAccountDelegates.post for account_id: %s with data: %s", account_id, data)
        interface: InterfaceApiMailMailbox = g.inter
        return interface.create_mailbox_delegate(account_id, data)


@blp.route("/<string:account_id>/batch-action")
class ApiMailBoxesAccountBatchAction(MethodView):
    """
    Resource: Batch actions across the whole mailbox
    """
    @blp.arguments(MailboxBatchActionSchema, example=MailboxBatchActionSchema.example(), error_status_code=400)
    @blp.response(200, MailboxBatchActionResponseSchema, example=MailboxBatchActionResponseSchema.example())
    def post(self, data: dict, account_id: str) -> ResponseReturnValue:
        """Perform an action (tag, untag, move, spam, ham, copy, download) on mails from several folders of the account at once.

        Behaves like the per-folder batch action endpoint, except that ``uids`` maps folder names
        to their list of mail UIDs, so mails from multiple folders can be processed in a single call.
        Each folder is processed independently: a failure on one folder does not prevent the others
        from being processed, and the per-folder outcome is reported in the response's ``results``
        and ``errors`` fields.

        **Supported actions:**

        * **tag**: Add one or more tags to the selected mails. Tags are provided in the ``data`` field as a list of strings.
        * **untag**: Remove one or more tags from the selected mails. Tags to remove are provided in the ``data`` field as a list of strings.
        * **move**: Move the selected mails to another folder. The destination folder name must be provided in the ``data`` field as a string.
        * **spam**: Mark the selected mails as spam.
        * **ham**: Mark the selected mails as not spam: move them to INBOX and permanently remove them from the Junk folder. Only allowed on the Junk folder: any other folder is reported in ``errors`` (``S000309``).
        * **copy**: Copy the selected mails to another folder. The destination folder name must be provided in the ``data`` field as a string.
        * **delete**: Delete the selected mails, following the user's mail delete behavior preference.
        * **illegal**: Report the selected mails as illegal content and move them to the Junk folder.
        * **phishing**: Report the selected mails as phishing and move them to the Junk folder.
        * **download**: Download the selected mails as a single ``.zip`` archive, with one ``<folder>/mail_<uid>.eml``
          file per mail. The ``data`` field is ignored. Unlike the other actions, any failure (e.g. unknown uid)
          fails the whole download. On success, the response is the zip file (``application/zip``) instead of
          the JSON body described below.

        :param data: The batch action data containing 'uids' (folder name -> list of uids), 'action' and optional 'data' field
        :type data: dict
        :param account_id: The account identifier
        :type account_id: str
        :return: A response indicating the per-folder result of the action
        :rtype: ResponseReturnValue
        """
        logger_api.debug(
            "Calling ApiMailBoxesAccountBatchAction.post for account_id: %s, uids: %s with action: %s",
            account_id,
            data["uids"],
            data["action"]
        )
        interface: InterfaceApiMailMailbox = g.inter

        if data["action"] == "download":
            result = interface.download_mails(account_id, data["uids"])
            if isinstance(result, tuple):
                return result
            return send_file(
                result,
                mimetype="application/zip",
                as_attachment=True,
                download_name="mails.zip"
            )

        return interface.mailbox_batch_action(account_id, data)


@blp.route("/<string:account_id>/purge")
class ApiMailBoxesAccountPurge(MethodView):
    """
    Resource: Purge Mailbox
    """
    @blp.arguments(MailboxPurgeSchema, example=MailboxPurgeSchema.example(), error_status_code=400)
    @blp.response(200, MailboxPurgeResponseSchema, example=MailboxPurgeResponseSchema.example())
    def post(self, purge_data: dict, account_id: str) -> ResponseReturnValue:
        """
        Action: purge all folders from the specified mailbox
        """
        logger_api.debug("Calling ApiMailBoxesAccountPurge.post for account_id: %s with data: %s", account_id, purge_data)
        interface: InterfaceApiMailMailbox = g.inter
        return interface.purge_mailbox(account_id, purge_data)


@blp.route("/<string:account_id>/search")
class ApiMailBoxesAccountSearch(MethodView):
    """
    Resource: Advanced Mail Search
    """
    @blp.arguments(MailboxSearchSchema, example=MailboxSearchSchema.example(), error_status_code=400)
    @blp.response(200, MailboxSearchResponseSchema)
    @blp.arguments(DeletedFilterQueryArgsSchema, location="query", arg_name="deleted_query")
    @collection_paginate(blp, can_sort=True, sort_value_set={"date", "relevance", "sender", "subject", "size"},
                         can_filter=True, filter_value_set={"contents"})
    def post(self, search_params: dict, collection_param: "CollectionPaginateArgs", deleted_query: dict, account_id: str) -> CustomPaginateResponse:
        """
        Advanced mail search across one or multiple folders.

        * **operator**: str, 'AND' (default) or 'OR' - how the criteria below are combined.
          With 'AND' every provided criterion must match, with 'OR' at least one must match.
        * **text**: str, full text search in subject/sender/recipients/body
        * **folders**: list[str], list of folder paths to search in (e.g. ["INBOX", "Sent"] or ["all"] for all folders)
        * **include_subfolders**: bool, default True - when True, also search the subfolders of each folder listed in "folders"; when False, search only the exact folders listed. Ignored when "folders" is empty or ["all"].
        * **date_range**: dict, date range for the search (e.g. {"from": "2023-01-01", "to": "2023-01-31"})
        * **has_attachments**: bool, whether to search for emails with attachments
        * **to**: list[str], recipient email addresses to search for in either the recipient (To) or copy (Cc) headers.
          A mail matches if any of the given addresses appears in either header.
        * **bcc**: list[str], blind copy (Bcc) email addresses to search for. A mail matches if any of the given addresses appears in the Bcc header.
        * **from**: list[str], list of sender email addresses to search for. A mail matches if its sender is any of the given addresses.
        * **subject** : str, keywords to search for in the email subject
        * **attachment_type**: list[str], list of attachment types to search for (e.g. ["pdf", "jpg"])
        * **is_read**: bool, whether to search for read or unread emails
        * **labels**: list[str], list of labels/tags to search for
        * **labels_operator**: str, 'AND' or 'OR' - how the labels combine with each other (every label, or any of
          them). They then form one criterion, combined with the others by "operator". Absent: they follow "operator".
        * **size**: dict, filter by mail size (e.g. {"value": 15, "operator": ">", "unit": "kb"}).
          ``operator`` is ">" (larger than) or "<" (smaller than), ``unit`` is "kb", "mb" or "gb"
          (default "kb"). Uses the native IMAP LARGER/SMALLER search keys.

        All search criteria are optional and combined using the "operator" field (AND by default, OR to match any criterion).
        Pagination, sorting and field filtering are controlled via query parameters (page, page_size, sort_by, sort_order, fields, fields_action).

        The `deleted` query parameter (boolean, default `false`) controls whether mails
        flagged `\\Deleted` are included: `false` (default) excludes them, `true` includes
        them alongside non-deleted mails. It is applied as part of the IMAP search
        criteria, not a post-fetch filter, so pagination is unaffected by it.
        """
        logger_api.debug("Calling ApiMailBoxesAccountSearch.post for account_id: %s with params: %s", account_id, search_params)
        interface: InterfaceApiMailMailbox = g.inter
        return interface.search_mailbox(account_id, search_params, collection_param, deleted_query["deleted"])


@blp.route("/<string:account_id>/tags")
class ApiMailBoxesAccountTags(MethodView):
    """
    Resource: All mail tags of a mailbox
    """
    @blp.response(200, MailboxTagsResponseSchema)
    def get(self, account_id: str) -> ResponseReturnValue:
        """
        List all the tags of the specified mailbox

        Merges the mail categories of the user preferences (``USER_MAIL_CATEGORY_SETTINGS.SOGO_U_MAIL_CATEGORIES``,
        set via PATCH /preferences) with the distinct tags used across every mail in every folder of the mailbox.
        Each tag has the form ``{"name": str, "color": str | null, "is_default": bool}``; tags found only on the
        IMAP server have a ``null`` color and ``is_default`` false.
        """
        logger_api.debug("Calling ApiMailBoxesAccountTags.get for account_id: %s", account_id)
        interface: InterfaceApiMailMailbox = g.inter
        return interface.get_mailbox_tags(account_id)

import base64
import logging
from datetime import timezone

from lxml import etree
from markupsafe import Markup, escape
from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import config
from odoo.tools.translate import LazyTranslate
from sri_ec.catalogs import Environment
from sri_ec.errors import classify
from sri_ec.flow import (
    FlowState,
    StepKind,
    mark_signed,
    next_action,
    on_query_result,
    on_send_result,
)
from sri_ec.ride import retry_delay, ride_values, should_retry
from sri_ec.signing import SigningError, sign_xml
from sri_ec.sri_client import (
    Authorization,
    AuthorizationResult,
    AuthorizationState,
    Message,
    ReceptionResult,
    ReceptionState,
    ReceptionVoucher,
    SriClient,
    SriUnavailable,
)
from sri_ec.xml import (
    build_credit_note,
    build_debit_note,
    build_invoice,
    build_purchase_settlement,
    build_withholding,
)
from sri_ec.xsd.validate import XsdValidationError, validate

_logger = logging.getLogger(__name__)
_lt = LazyTranslate(__name__)

# Module-level lazy translations: there is no self.env here.
# pylint: disable=prefer-env-translation
ACTION_HELP = {
    "fix_document": _lt(
        "Correct the data reported by the SRI (customer, taxes, amounts), "
        "reset the invoice to draft if needed, and press Retry. The access key does not change."
    ),
    "stop": _lt(
        "This cannot be fixed inside Odoo (RUC status, authorization or establishment "
        "with the SRI). Contact your accountant or the SRI, then press Retry."
    ),
    "retry_later": _lt(
        "The SRI had a temporary problem. The system retries automatically; "
        "you can also press Check authorization."
    ),
    "query_authorization": _lt(
        "The SRI already holds this document. The system is checking "
        "its authorization: do not issue it again."
    ),
    "warning": _lt("Informational message from the SRI."),
}

# pylint: enable=prefer-env-translation
STATE_LABELS = {
    "draft": "Draft",
    "signed": "Signed, waiting to be sent",
    "sent": "Received by the SRI",
    "authorized": "Authorized",
    "rejected": "Returned (DEVUELTA)",
    "not_authorized": "Not authorized",
    "pending": "Waiting for the SRI",
    "error_transient": "Connection problem",
    "voided": "Voided in the SRI",
}
WAITING = ("sent", "pending", "error_transient")
RETRYABLE = ("rejected", "not_authorized")
MAX_STEPS = 8
# doc_type -> (core XML builder, XSD version). Companion addons extend the table with
# ``_builders`` (the dispatch guide of ``l10n_ec_sri_stock``).
BUILDERS = {
    "01": (build_invoice, "1.1.0"),
    "03": (build_purchase_settlement, "1.1.0"),
    "04": (build_credit_note, "1.1.0"),
    "05": (build_debit_note, "1.0.0"),
    "07": (build_withholding, "2.0.0"),
}


def _naive_utc(value):
    if value is None:
        return False
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


class SriDocument(models.Model):
    _name = "l10n_ec.sri.document"
    _description = "SRI Electronic Document"
    _inherit = ["mail.thread"]
    _order = "id desc"
    _rec_name = "access_key"

    # The accounting entry behind the document. A companion addon can issue documents
    # from another record (see ``_source``), so the column is not required here: the
    # addon adds its own link and the constraint that one of them is set.
    move_id = fields.Many2one(
        "account.move", ondelete="restrict", index=True, copy=False
    )
    company_id = fields.Many2one(
        "res.company", compute="_compute_company_id", store=True, index=True
    )
    doc_type = fields.Selection(
        [
            ("01", "Invoice"),
            ("03", "Purchase Settlement"),
            ("04", "Credit Note"),
            ("05", "Debit Note"),
            ("07", "Withholding"),
        ],
        required=True,
    )
    access_key = fields.Char(
        size=49, required=True, index=True, readonly=True, copy=False
    )
    environment = fields.Selection(
        [("pruebas", "Testing"), ("produccion", "Production")], required=True
    )
    state = fields.Selection(
        [(k, STATE_LABELS[k]) for k in STATE_LABELS],
        string="SRI Status",
        default="draft",
        required=True,
        index=True,
    )
    attempts = fields.Integer(help="Authorization queries made so far.")
    since = fields.Datetime(help="When the document was first sent to the SRI.")
    needs_review = fields.Boolean(
        readonly=True,
        copy=False,
        help="A person must look at this document: the SRI rejected it or the "
        "automatic process cannot continue.",
    )
    last_attempt_at = fields.Datetime()
    next_attempt_at = fields.Datetime(index=True)
    signed_attachment_id = fields.Many2one("ir.attachment", copy=False)
    authorized_attachment_id = fields.Many2one("ir.attachment", copy=False)
    authorization_number = fields.Char(copy=False)
    authorization_date = fields.Datetime(copy=False)
    sri_message_ids = fields.One2many("l10n_ec.sri.message", "document_id")
    ride_state = fields.Selection(
        [
            ("pending", "Pending"),
            ("done", "Generated"),
            ("failed", "Failed"),
        ],
        string="RIDE Status",
        copy=False,
        readonly=True,
        help="The PDF is rendered after the authorization. A failure never "
        "changes the authorization: it is retried automatically a few times.",
    )
    ride_attempts = fields.Integer(string="RIDE Attempts", copy=False, readonly=True)
    ride_error = fields.Char(string="RIDE Error", copy=False, readonly=True)
    ride_next_attempt_at = fields.Datetime(
        string="Next RIDE Attempt", copy=False, readonly=True, index=True
    )
    ride_attachment_id = fields.Many2one(
        "ir.attachment", string="RIDE Attachment", copy=False
    )
    email_sent = fields.Boolean(copy=False, readonly=True)
    answer_batch = fields.Integer(copy=False)
    notified_batch = fields.Integer(copy=False)
    voided_date = fields.Date(
        string="Voided On",
        copy=False,
        readonly=True,
        help="Date the document was voided in the SRI portal "
        "(Anulación de comprobantes electrónicos).",
    )
    voided_by = fields.Many2one("res.users", copy=False, readonly=True)
    voided_reference = fields.Char(
        string="Voiding Reference",
        copy=False,
        readonly=True,
        help="Reference or reason recorded when the document was voided.",
    )
    last_result_kind = fields.Selection(
        [("reception", "Reception"), ("authorization", "Authorization")], copy=False
    )

    _access_key_unique = models.Constraint(
        "UNIQUE(access_key)", "The access key must be unique."
    )
    _move_unique = models.Constraint(
        "UNIQUE(move_id)", "A document can only be sent to the SRI once."
    )

    @api.constrains("state", "voided_date", "voided_by")
    def _check_voided_is_recorded(self):
        for document in self.filtered(lambda d: d.state == "voided"):
            if not (document.voided_date and document.voided_by):
                raise ValidationError(
                    self.env._(
                        "A voided document needs the date and the user that voided it. "
                        "Use Mark as voided in SRI."
                    )
                )

    def write(self, vals):
        if "state" in vals and vals["state"] != "voided":
            voided = self.filtered(lambda d: d.state == "voided")
            if voided:
                raise UserError(
                    self.env._(
                        "%s was voided in the SRI. Voided is a terminal state: the "
                        "document keeps its access key and cannot be issued again.",
                        voided[0].access_key,
                    )
                )
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        documents = super().create(vals_list)
        for document in documents:
            if not document._source():
                raise ValidationError(
                    self.env._("An SRI document needs the record it was issued from.")
                )
        return documents

    # --- the record a document is issued from ----------------------------------------
    #
    # Everything below talks to the source record (``_source``) through a small duck-typed
    # interface, so an addon can issue documents from another model: it implements
    # ``_l10n_ec_sri_core_document``, ``_l10n_ec_sri_missing_certificate_message``,
    # ``_l10n_ec_sri_label``, ``_l10n_ec_sri_responsible``, ``_l10n_ec_sri_ride_report``,
    # ``_l10n_ec_sri_ride_name``, ``_l10n_ec_sri_email_template`` and
    # ``_l10n_ec_sri_error_html`` and overrides ``_source``, ``_builders`` and
    # ``_compute_company_id``.

    def _source(self):
        """The record the document was issued from (an ``account.move`` here)."""
        self.ensure_one()
        return self.move_id

    @api.model
    def _builders(self):
        """``{doc_type: (core XML builder, XSD version)}`` of the supported documents."""
        return BUILDERS

    @api.depends("move_id.company_id")
    def _compute_company_id(self):
        for document in self:
            document.company_id = document.move_id.company_id

    # --- creation ------------------------------------------------------------------

    @api.model
    def _create_for_source(self, source, link):
        """Build, validate and sign the document of ``source``.

        ``link`` holds the field tying the new record to ``source``. The result waits
        for the send cron; the caller stores it on ``source``.
        """
        company = source.company_id.sudo()
        environment = company.l10n_ec_sri_environment
        core = source._l10n_ec_sri_core_document()
        document = self.sudo().create(
            {
                **link,
                "doc_type": core.doc_type.value,
                "environment": environment,
                "access_key": core.access_key(self._core_environment(environment)),
            }
        )
        document._sign(core)
        document._trigger_cron()
        return document

    @api.model
    def _create_for_move(self, move):
        """Build, validate and sign ``move``; the result waits for the send cron."""
        document = self._create_for_source(move, {"move_id": move.id})
        move.sudo().l10n_ec_sri_document_id = document
        return document

    def _get_signed_xml(self):
        self.ensure_one()
        if not self.signed_attachment_id:
            raise UserError(self.env._("The document has no signed XML."))
        return self.signed_attachment_id.sudo().raw

    @staticmethod
    def _core_environment(environment):
        return (
            Environment.PRODUCCION
            if environment == "produccion"
            else Environment.PRUEBAS
        )

    def _build_xml(self, core):
        builder, version = self._builders()[core.doc_type.value]
        xml = builder(core, self._core_environment(self.environment))
        try:
            validate(xml, core.doc_type, version)
        except XsdValidationError as exc:
            raise UserError(
                self.env._("The generated XML does not match the SRI schema:\n%s", exc)
            ) from None
        return xml

    def _sign(self, core):
        """(Re)build the XML from the move and sign it; the access key must not change."""
        self.ensure_one()
        key = core.access_key(self._core_environment(self.environment))
        if key != self.access_key:
            raise UserError(
                self.env._(
                    "The data of this document would change its access key. The SRI "
                    "document keeps the original key, so the issuer RUC, date, series and "
                    "sequential must stay the same."
                )
            )
        xml = self._build_xml(core)
        certificate = self.company_id.sudo().l10n_ec_sri_certificate_id
        if not certificate:
            raise UserError(self._source()._l10n_ec_sri_missing_certificate_message())
        try:
            signed = sign_xml(xml, certificate._get_identity())
        except SigningError as exc:
            raise UserError(
                self.env._("The document could not be signed: %s", exc)
            ) from None
        values = {
            "name": "%s.xml" % self.access_key,
            "raw": signed,
            "res_model": self._name,
            "res_id": self.id,
            "mimetype": "application/xml",
        }
        if self.signed_attachment_id:
            self.signed_attachment_id.write({"raw": signed})
        else:
            self.signed_attachment_id = self.env["ir.attachment"].sudo().create(values)
        if self.state in ("draft", "rejected", "not_authorized"):
            self.state = mark_signed(FlowState(self.state)).value

    def _refresh_after_repost(self):
        """The move was reset to draft, fixed and posted again: same key, new signature."""
        for document in self:
            document._check_not_voided()
            document._sign(document._source()._l10n_ec_sri_core_document())
            document._reset_counters()
            document._trigger_cron()

    def _check_not_voided(self):
        self.ensure_one()
        if self.state == "voided":
            raise UserError(
                self.env._(
                    "%s was voided in the SRI: it keeps its access key and sequential "
                    "and cannot be posted or issued again.",
                    self._source()._l10n_ec_sri_label(),
                )
            )

    def _reset_counters(self):
        self.write(
            {
                "attempts": 0,
                "since": False,
                "last_attempt_at": False,
                "next_attempt_at": False,
                "needs_review": False,
            }
        )
        self._close_attention()

    def _close_attention(self):
        """The problem behind the ``_flag_attention`` activity is solved or retried."""
        for document in self:
            document._source().sudo().activity_unlink(
                ["mail.mail_activity_data_warning"]
            )

    # --- SRI client ----------------------------------------------------------------

    def _client(self):
        self.ensure_one()
        params = self.env["ir.config_parameter"].sudo()
        timeout = float(params.get_param("l10n_ec_sri.timeout", "30"))
        return SriClient(
            self._core_environment(self.environment),
            timeout=timeout,
            base_url=self.company_id._l10n_ec_sri_base_url(),
        )

    # --- messages ------------------------------------------------------------------

    def _store_messages(self, messages, stage):
        self.ensure_one()
        batch = self.answer_batch + 1
        values = []
        for message in messages:
            info = classify(message.identifier)
            values.append(
                {
                    "document_id": self.id,
                    "batch": batch,
                    "stage": stage,
                    "identifier": message.identifier,
                    "message": message.message,
                    "additional_info": message.additional_info,
                    "type": "ADVERTENCIA" if not message.is_error else "ERROR",
                    "classification": info.action.value,
                    "summary": info.summary,
                }
            )
        self.answer_batch = batch
        self.env["l10n_ec.sri.message"].sudo().create(values)

    def _error_html(self):
        """The SRI messages of the last answer, with what to do about each (HTML)."""
        self.ensure_one()
        rows = Markup("")
        for message in self._current_messages().sorted("id"):
            info = classify(message.identifier)
            text = message.message or info.sri_text
            extra = (" " + message.additional_info) if message.additional_info else ""
            action = str(ACTION_HELP.get(message.classification, ACTION_HELP["stop"]))
            rows += Markup(
                "<li><b>%(code)s</b> %(text)s%(extra)s<br/><i>%(action)s</i></li>"
            ) % {
                "code": escape(message.identifier),
                "text": escape(text),
                "extra": escape(extra),
                "action": escape(action),
            }
        return Markup("<ul class='mb-0'>%s</ul>") % rows if rows else Markup("")

    def _current_messages(self):
        return self.sri_message_ids.filtered(lambda m: m.batch == self.answer_batch)

    def _last_result(self):
        """Rebuild the last SRI answer for ``flow.next_action`` from the stored messages."""
        messages = tuple(
            Message(m.identifier, m.message or "", m.additional_info, m.type)
            for m in self._current_messages().sorted("id")
        )
        if self.last_result_kind == "reception":
            state = (
                ReceptionState.DEVUELTA
                if self.state in ("rejected", "pending")
                else ReceptionState.RECIBIDA
            )
            return ReceptionResult(
                state, (ReceptionVoucher(self.access_key, messages),)
            )
        if self.last_result_kind == "authorization":
            state = (
                AuthorizationState.NO_AUTORIZADO
                if self.state == "not_authorized"
                else AuthorizationState.EN_PROCESO
            )
            return AuthorizationResult(
                self.access_key, 1, (Authorization(state, messages=messages),)
            )
        return None

    # --- processing ----------------------------------------------------------------

    def _lock(self):
        self.ensure_one()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute(
                    "SELECT id FROM l10n_ec_sri_document WHERE id = %s FOR UPDATE NOWAIT",
                    (self.id,),
                )
        except Exception:
            raise UserError(
                self.env._(
                    "This document is being processed right now. Try again in a moment."
                )
            ) from None

    def _process(self, force_query=False):
        """Advance the document as far as the flow allows, then stop (never resends a
        document the SRI may already hold)."""
        self.ensure_one()
        self._lock()
        for _step in range(MAX_STEPS):
            if force_query and self.state in WAITING:
                force_query = False
                self._do_query()
                continue
            force_query = False
            step = next_action(
                FlowState(self.state),
                self._last_result(),
                self.attempts,
                fields.Datetime.now(),
                since=self.since or None,
                last_attempt_at=self.last_attempt_at or None,
            )
            if step.kind is StepKind.SEND:
                self._do_send()
            elif step.kind is StepKind.QUERY:
                self._do_query()
            elif step.kind is StepKind.SIGN:
                self._sign(self._source()._l10n_ec_sri_core_document())
            elif step.kind is StepKind.WAIT_UNTIL:
                self.next_attempt_at = _naive_utc(step.run_at)
                self._trigger_cron(at=self.next_attempt_at)
                return
            elif step.kind in (StepKind.NEEDS_FIX, StepKind.STOP):
                self.next_attempt_at = False
                self._flag_attention(step)
                self.needs_review = True
                return
            else:
                self.next_attempt_at = False
                return

    def _do_send(self):
        if self.move_id and self.move_id.state != "posted":
            raise UserError(
                self.env._(
                    "%s is not posted: post it again before sending it to the SRI.",
                    self._source()._l10n_ec_sri_label(),
                )
            )
        if not self.since:
            self.since = fields.Datetime.now()
        try:
            result = self._client().send(self.signed_attachment_id.raw)
        except SriUnavailable as exc:
            now = fields.Datetime.now()  # after the call: the backoff counts from here
            _logger.warning("SRI send failed for %s: %s", self.access_key, exc.kind)
            self.write(
                {
                    "state": on_send_result(FlowState(self.state), exc).value,
                    "last_attempt_at": now,
                }
            )
            return
        new_state = on_send_result(FlowState(self.state), result)
        self._store_messages(result.messages, "reception")
        values = {"state": new_state.value, "last_result_kind": "reception"}
        if new_state is not FlowState.SENT:
            values["last_attempt_at"] = fields.Datetime.now()
        self.write(values)

    def _do_query(self):
        try:
            result = self._client().authorize(self.access_key)
        except SriUnavailable as exc:
            _logger.warning("SRI query failed for %s: %s", self.access_key, exc.kind)
            self.write(
                {
                    "attempts": self.attempts + 1,
                    "last_attempt_at": fields.Datetime.now(),
                }
            )
            return
        now = fields.Datetime.now()
        new_state = on_query_result(FlowState(self.state), result)
        latest = result.latest
        values = {
            "state": new_state.value,
            "attempts": self.attempts + 1,
            "last_attempt_at": now,
        }
        if latest is not None:
            self._store_messages(latest.messages, "authorization")
            values["last_result_kind"] = "authorization"
        self.write(values)
        if new_state is FlowState.AUTHORIZED:
            self._on_authorized(latest)

    def _flag_attention(self, step):
        """Tell the responsible user once per SRI answer that someone has to act."""
        self.ensure_one()
        if self.notified_batch == self.answer_batch and (
            self.answer_batch or self.needs_review
        ):
            return
        self.notified_batch = self.answer_batch
        source = self._source()
        summary = self.env._(
            "SRI: %(number)s needs attention", number=source._l10n_ec_sri_label()
        )
        source.message_post(
            body=self._error_html() or step.reason,
            subtype_xmlid="mail.mt_note",
        )
        user = source._l10n_ec_sri_responsible()
        source.sudo().activity_schedule(
            "mail.mail_activity_data_warning",
            summary=summary,
            note=step.reason,
            user_id=user.id,
        )

    # --- authorization -------------------------------------------------------------

    def _authorized_xml(self, authorization):
        root = etree.Element("autorizacion")
        etree.SubElement(root, "estado").text = "AUTORIZADO"
        etree.SubElement(root, "numeroAutorizacion").text = self.authorization_number
        etree.SubElement(root, "fechaAutorizacion").text = (
            authorization.authorized_at.isoformat()
            if authorization.authorized_at
            else ""
        )
        etree.SubElement(root, "ambiente").text = (
            "PRODUCCION" if self.environment == "produccion" else "PRUEBAS"
        )
        voucher = authorization.voucher_xml or self.signed_attachment_id.raw.decode(
            "utf-8"
        )
        etree.SubElement(root, "comprobante").text = etree.CDATA(voucher)
        return b'<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(
            root, encoding="UTF-8"
        )

    def _on_authorized(self, authorization):
        self.ensure_one()
        self.write(
            {
                "authorization_number": authorization.authorization_number
                or self.access_key,
                "authorization_date": _naive_utc(authorization.authorized_at)
                or fields.Datetime.now(),
                "next_attempt_at": False,
                "needs_review": False,
            }
        )
        self._close_attention()
        attachment = (
            self.env["ir.attachment"]
            .sudo()
            .create(
                {
                    "name": "%s.xml" % self.access_key,
                    "raw": self._authorized_xml(authorization),
                    "res_model": self._source()._name,
                    "res_id": self._source().id,
                    "mimetype": "application/xml",
                }
            )
        )
        self.authorized_attachment_id = attachment
        self.write({"ride_state": "pending", "ride_attempts": 0, "ride_error": False})
        self._deliver_ride()

    # --- RIDE and email ------------------------------------------------------------

    def _ride_values(self):
        """Everything the RIDE template prints, from the signed XML of this document."""
        self.ensure_one()
        values = ride_values(
            self._get_signed_xml(),
            authorization_number=self.authorization_number or "",
            authorization_date=self.authorization_date or None,
        )
        barcode = self.env["ir.actions.report"].barcode(
            "Code128", values["access_key"], width=900, height=60, humanreadable=0
        )
        values.update(barcode=base64.b64encode(barcode).decode(), state=self.state)
        return values

    def _render_ride(self):
        """Render the RIDE and keep it as the one PDF attachment of the invoice."""
        self.ensure_one()
        source = self._source()
        report = self.env.ref(source._l10n_ec_sri_ride_report()).sudo()
        pdf, _kind = report._render_qweb_pdf(report.report_name, source.ids)
        values = {
            "name": "RIDE-%s.pdf"
            % (source._l10n_ec_sri_ride_name() or self.access_key),
            "raw": pdf,
            "res_model": source._name,
            "res_id": source.id,
            "mimetype": "application/pdf",
        }
        attachment = self.ride_attachment_id.sudo()
        if not attachment:
            # Authorized before ride_attachment_id existed: reuse its PDF, if any.
            attachment = (
                self.env["ir.attachment"]
                .sudo()
                .search(
                    [
                        ("res_model", "=", source._name),
                        ("res_id", "=", source.id),
                        ("name", "=", values["name"]),
                    ],
                    order="id desc",
                    limit=1,
                )
            )
            if attachment:
                self.ride_attachment_id = attachment
        if attachment:
            attachment.write({"raw": pdf})
        else:
            attachment = self.env["ir.attachment"].sudo().create(values)
            self.ride_attachment_id = attachment
        return attachment

    def _deliver_ride(self):
        """Render the RIDE and email it. The document stays AUTORIZADO whatever
        happens here; a failed render is recorded and retried by the cron."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                self._render_ride()
        except Exception as exc:  # noqa: BLE001 - the authorization must survive
            _logger.exception("Could not render the RIDE of %s", self.access_key)
            self._record_ride_failure(exc)
            return False
        self.write(
            {"ride_state": "done", "ride_error": False, "ride_next_attempt_at": False}
        )
        self._send_authorized_email()
        return True

    def _record_ride_failure(self, exc):
        """Failure bookkeeping must never break the authorization that called it.

        When the transaction itself is aborted (``InFailedSqlTransaction``,
        ``InvalidSavepointSpecification``) nothing can be written through the current
        cursor, so the failure would be lost and the retry cron would never see the
        document. Record it through a cursor of its own instead.
        """
        try:
            with self.env.cr.savepoint():
                self._ride_failed(exc)
            return
        except Exception:  # noqa: BLE001 - the document stays authorized regardless
            _logger.exception(
                "Could not record the RIDE failure of %s, retrying with its own cursor",
                self.access_key,
            )
        self._record_ride_failure_isolated(exc)

    def _ride_failure_cursor(self):
        """A cursor independent of the current transaction (a seam for the tests)."""
        return self.pool.cursor()

    def _record_ride_failure_isolated(self, exc):
        """Write the RIDE failure with a separate cursor (committed on exit).

        A short lock timeout keeps the worker from waiting on a row that the aborted
        transaction itself still holds.
        """
        document_id = self.id
        try:
            with self._ride_failure_cursor() as cr:
                cr.execute("SET LOCAL lock_timeout = '3s'")
                env = api.Environment(cr, SUPERUSER_ID, {})
                document = env[self._name].browse(document_id).exists()
                if document:
                    document._ride_failed(exc)
                    env.flush_all()
        except Exception:  # noqa: BLE001 - the document stays authorized regardless
            _logger.exception(
                "Could not record the RIDE failure of %s with its own cursor either",
                self.access_key,
            )
            return
        try:
            self.invalidate_recordset(
                ["ride_state", "ride_attempts", "ride_error", "ride_next_attempt_at"],
                flush=False,
            )
        except Exception:  # noqa: BLE001 - the cache is rebuilt on the next read
            _logger.debug("Could not invalidate the RIDE fields", exc_info=True)

    def _ride_failed(self, exc):
        self.ensure_one()
        attempts = self.ride_attempts + 1
        retry = should_retry(attempts)
        now = fields.Datetime.now()
        message = ("%s: %s" % (type(exc).__name__, exc))[:300]
        self.write(
            {
                "ride_attempts": attempts,
                "ride_error": message,
                "ride_state": "pending" if retry else "failed",
                "ride_next_attempt_at": now + retry_delay(attempts) if retry else False,
            }
        )
        if retry:
            self._trigger_cron(at=self.ride_next_attempt_at)
        if attempts == 1 or not retry:
            body = (
                self.env._(
                    "The document was authorized but the RIDE could not be generated "
                    "yet (attempt %(n)s). It will be retried automatically; no action "
                    "is needed unless it keeps failing.",
                    n=attempts,
                )
                if retry
                else self.env._(
                    "The document was authorized but the RIDE could not be generated "
                    "after %(n)s attempts. Use Regenerate RIDE to try again; if it "
                    "keeps failing, ask your administrator to check the server log.",
                    n=attempts,
                )
            )
            self._source().message_post(body=body, subtype_xmlid="mail.mt_note")

    def _send_authorized_email(self):
        self.ensure_one()
        if self.email_sent:
            return
        move = self._source()
        company = move.company_id.sudo()
        template = move._l10n_ec_sri_email_template()
        if not (company.l10n_ec_sri_send_email and template and move.partner_id.email):
            return
        attachments = self.authorized_attachment_id | self.ride_attachment_id
        try:
            # A savepoint: a DB-level failure in send_mail must not abort the
            # transaction that holds the authorization.
            with self.env.cr.savepoint():
                template.sudo().send_mail(
                    move.id,
                    force_send=False,
                    email_values={"attachment_ids": [(6, 0, attachments.ids)]},
                )
        except Exception:  # noqa: BLE001 - never undo an authorization over an email
            _logger.exception("Could not queue the email of %s", self.access_key)
            return
        self.email_sent = True

    @api.model
    def _cron_retry_rides(self, limit=20):
        """Retry the RIDE (and its email) of authorized documents whose render failed."""
        now = fields.Datetime.now()
        documents = self.sudo().search(
            [
                ("state", "=", "authorized"),
                ("ride_state", "=", "pending"),
                "|",
                ("ride_next_attempt_at", "=", False),
                ("ride_next_attempt_at", "<=", now),
            ],
            limit=limit,
            order="id",
        )
        for document in documents:
            try:
                with self.env.cr.savepoint():
                    document._deliver_ride()
            except Exception:  # noqa: BLE001 - one document must not stop the rest
                _logger.exception("RIDE retry of %s failed", document.access_key)
            if not config["test_enable"]:
                self.env.cr.commit()  # pylint: disable=invalid-commit

    def action_regenerate_ride(self):
        """Render the RIDE again now (also resets the automatic retries)."""
        notification = {"type": "ir.actions.client", "tag": "display_notification"}
        for document in self:
            if document.state != "authorized":
                raise UserError(self.env._("Only authorized documents have a RIDE."))
            document.sudo().write(
                {
                    "ride_state": "pending",
                    "ride_attempts": 0,
                    "ride_error": False,
                    "ride_next_attempt_at": False,
                }
            )
            if document.sudo()._deliver_ride():
                params = {
                    "title": self.env._("RIDE"),
                    "message": self.env._("The RIDE was generated."),
                    "type": "success",
                }
            else:
                params = {
                    "title": self.env._("RIDE"),
                    "message": self.env._(
                        "The RIDE could not be generated: %s", document.ride_error
                    ),
                    "type": "warning",
                }
            notification["params"] = params
        return notification

    # --- crons ---------------------------------------------------------------------

    def _trigger_cron(self, at=None):
        cron = self.env.ref(
            "l10n_ec_sri.ir_cron_process_documents", raise_if_not_found=False
        )
        if cron:
            cron.sudo()._trigger(at=at)

    @api.model
    def _cron_process_documents(self, limit=50):
        now = fields.Datetime.now()
        self.flush_model()
        self.env.cr.execute(
            """
            SELECT d.id FROM l10n_ec_sri_document d
             LEFT JOIN account_move m ON m.id = d.move_id
             WHERE d.state IN ('signed', 'sent', 'pending', 'error_transient')
               AND d.needs_review IS NOT TRUE
               AND (d.move_id IS NULL OR m.state = 'posted')
               AND (d.next_attempt_at IS NULL OR d.next_attempt_at <= %s)
             ORDER BY d.id
             LIMIT %s
               FOR UPDATE OF d SKIP LOCKED
            """,
            (now, limit),
        )
        for (document_id,) in self.env.cr.fetchall():
            document = self.browse(document_id)
            try:
                with self.env.cr.savepoint():
                    document._process()
            except Exception:
                _logger.exception("Processing SRI document %s failed", document_id)
            if not config["test_enable"]:
                self.env.cr.commit()  # pylint: disable=invalid-commit
        self._cron_retry_rides()

    # --- user actions ----------------------------------------------------------------

    def action_send(self):
        for document in self:
            if document.state != "signed":
                raise UserError(
                    self.env._("Only signed documents that were not sent can be sent.")
                )
            document._process()

    def action_check_authorization(self):
        for document in self:
            if document.state not in WAITING:
                raise UserError(
                    self.env._("There is nothing to check for this document.")
                )
            document._process(force_query=True)

    def action_retry(self):
        for document in self:
            if document.state not in RETRYABLE + ("signed",):
                raise UserError(
                    self.env._("This document cannot be retried in its current state.")
                )
            if document.state in RETRYABLE:
                document._sign(document._source()._l10n_ec_sri_core_document())
                document._reset_counters()
            document._process()

    # --- voiding ---------------------------------------------------------------------
    #
    # An authorized document cannot be cancelled in Odoo: the SRI already holds it. The
    # issuer voids it in the SRI portal ("Anulación de comprobantes electrónicos", the
    # receiver accepts it there) and records that here. The ficha técnica v2.34 only lists
    # the states the web service reports (AUTORIZADO, NO AUTORIZADO, PENDIENTE DE ANULAR,
    # ANULADO); it states no deadline and no exception, so none is enforced.

    def action_open_void_wizard(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Mark as voided in SRI"),
            "res_model": "l10n_ec.sri.void.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_document_id": self.id},
        }

    def mark_voided(self, voided_date, reference=None):
        """Record that the document was voided in the SRI portal.

        Only an SRI manager can do it, checked here because the view groups just hide
        the button. The document keeps its access key and sequential.
        """
        user = self.env.user
        if not user.has_group("l10n_ec_sri.group_sri_manager"):
            raise AccessError(
                self.env._(
                    "Only SRI managers can mark a document as voided in the SRI."
                )
            )
        voided_date = fields.Date.to_date(voided_date)
        for document in self:
            document._check_can_void(voided_date)
        for document in self:
            document.sudo().write(
                {
                    "state": "voided",
                    "voided_date": voided_date,
                    "voided_by": user.id,
                    "voided_reference": reference or False,
                    "next_attempt_at": False,
                }
            )
            document._post_voided_note(user)
        return True

    def _check_can_void(self, voided_date):
        self.ensure_one()
        if self.state != "authorized":
            raise UserError(
                self.env._(
                    "Only authorized documents can be marked as voided in the SRI. A "
                    "document the SRI never authorized is corrected and sent again, or "
                    "cancelled, without voiding."
                )
            )
        if not voided_date:
            raise UserError(
                self.env._("Enter the date the document was voided in the SRI.")
            )
        if voided_date > fields.Date.context_today(self):
            raise UserError(self.env._("The voiding date cannot be in the future."))
        authorized_on = fields.Datetime.context_timestamp(
            self, self.authorization_date
        ).date()
        if voided_date < authorized_on:
            raise UserError(
                self.env._(
                    "The voiding date cannot be before the authorization date (%s).",
                    authorized_on,
                )
            )

    def _post_voided_note(self, user):
        self.ensure_one()
        body = self.env._(
            "%(label)s was voided in the SRI on %(date)s by %(user)s.",
            label=self._source()._l10n_ec_sri_label(),
            date=self.voided_date,
            user=user.name,
        )
        if self.voided_reference:
            body = "%s %s" % (
                body,
                self.env._("Reference: %s", self.voided_reference),
            )
        # The note names the user, so it is posted by OdooBot: a manager without an
        # email address (or a database without a mail domain) must still be able to
        # record the voiding.
        author = self.env.ref("base.partner_root")
        for record in (self, self._source()):
            record.message_post(
                body=body, subtype_xmlid="mail.mt_note", author_id=author.id
            )

    def unlink(self):  # pylint: disable=method-required-super
        # An SRI document is a legal record: it is never deleted, so super() is not called.
        raise UserError(  # pylint: disable=no-raise-unlink
            self.env._("SRI documents cannot be deleted.")
        )

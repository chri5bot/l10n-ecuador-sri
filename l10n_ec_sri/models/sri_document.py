import base64
import json
import logging
import os
import threading
from datetime import timezone

from lxml import etree

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

import requests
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
from sri_ec.xsd.validate import XsdValidationError, validate

_logger = logging.getLogger(__name__)

ENVIRONMENTS = {"pruebas": Environment.PRUEBAS, "produccion": Environment.PRODUCCION}
# doc_type -> XSD version. Companion addons extend the table with ``_xsd_versions``
# (the dispatch guide of ``l10n_ec_sri_stock``).
XSD_VERSIONS = {
    "01": "1.1.0",
    "03": "1.1.0",
    "04": "1.1.0",
    "05": "1.0.0",
    "07": "2.0.0",
}
WAITING = ("sent", "pending", "error_transient")
ACTIONABLE = ("signed",) + WAITING
ACTIVITY_PREFIX = "SRI: "
DEFAULT_TIMEOUT = "5,30"
BATCH_SIZE = 100
FAKE_URL_ENV = "SRI_FAKE_URL"


class SriDocument(models.Model):
    _name = "l10n_ec.sri.document"
    _description = "SRI Electronic Document"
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
            ("01", "Factura"),
            ("03", "Liquidación de compra"),
            ("04", "Nota de crédito"),
            ("05", "Nota de débito"),
            ("07", "Comprobante de retención"),
        ],
        required=True,
        readonly=True,
    )
    environment = fields.Selection(
        [("pruebas", "Testing (pruebas)"), ("produccion", "Production (producción)")],
        required=True,
        readonly=True,
    )
    access_key = fields.Char(
        size=49, required=True, readonly=True, copy=False, index=True
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("signed", "Signed"),
            ("sent", "Received by the SRI"),
            ("pending", "In process"),
            ("error_transient", "Communication error"),
            ("rejected", "Rejected (DEVUELTA)"),
            ("not_authorized", "Not authorized"),
            ("authorized", "Authorized"),
            ("voided", "Voided in the SRI"),
        ],
        string="SRI Status",
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        index=True,
    )
    needs_review = fields.Boolean(
        readonly=True,
        copy=False,
        help="A person must look at this document: the SRI rejected it or the "
        "automatic process cannot continue.",
    )
    attempts = fields.Integer(
        readonly=True,
        copy=False,
        help="Authorization queries made since the last send.",
    )
    since = fields.Datetime(readonly=True, copy=False, help="When the wait started.")
    last_attempt_at = fields.Datetime(readonly=True, copy=False)
    next_attempt_at = fields.Datetime(readonly=True, copy=False)
    last_result_json = fields.Text(
        readonly=True, copy=False, groups="base.group_system"
    )
    certificate_id = fields.Many2one(
        "l10n_ec.sri.certificate", readonly=True, copy=False, ondelete="restrict"
    )
    signed_xml = fields.Binary(attachment=True, readonly=True, copy=False)
    authorized_xml = fields.Binary(attachment=True, readonly=True, copy=False)
    authorization_number = fields.Char(readonly=True, copy=False)
    authorization_date = fields.Datetime(readonly=True, copy=False)
    email_sent = fields.Boolean(readonly=True, copy=False)
    ride_state = fields.Selection(
        [("pending", "Pending"), ("done", "Generated"), ("failed", "Failed")],
        string="RIDE Status",
        readonly=True,
        copy=False,
        help="The PDF is rendered after the authorization. A failure never changes "
        "the authorization: it is retried automatically a few times.",
    )
    ride_attempts = fields.Integer(string="RIDE Attempts", readonly=True, copy=False)
    ride_error = fields.Char(string="RIDE Error", readonly=True, copy=False)
    ride_next_attempt_at = fields.Datetime(
        string="Next RIDE Attempt", readonly=True, copy=False, index=True
    )
    voided_date = fields.Date(
        string="Voided On",
        readonly=True,
        copy=False,
        help="Date the document was voided in the SRI portal "
        "(Anulación de comprobantes electrónicos).",
    )
    voided_by = fields.Many2one("res.users", readonly=True, copy=False)
    voided_reference = fields.Char(
        string="Voiding Reference",
        readonly=True,
        copy=False,
        help="Reference or reason recorded when the document was voided.",
    )
    sri_message_ids = fields.One2many(
        "l10n_ec.sri.message", "document_id", string="SRI Messages"
    )
    current_message_ids = fields.One2many(
        "l10n_ec.sri.message",
        "document_id",
        string="Latest SRI Messages",
        domain=[("current", "=", True)],
    )

    _sql_constraints = [
        ("access_key_unique", "unique(access_key)", "The access key must be unique."),
        ("move_unique", "unique(move_id)", "A move has at most one SRI document."),
    ]

    # --- the record a document is issued from -------------------------------------
    #
    # Everything below talks to the source record (``_source``) through a small duck-typed
    # interface, so an addon can issue documents from another model: it implements
    # ``_l10n_ec_sri_build_document``, ``_l10n_ec_sri_build_xml``,
    # ``_l10n_ec_sri_responsible``, ``_l10n_ec_sri_ride_report`` and
    # ``_l10n_ec_sri_email_template`` and overrides ``_source``, ``_xsd_versions`` and
    # ``_compute_company_id``.

    def _source(self):
        """The record the document was issued from (an ``account.move`` here)."""
        self.ensure_one()
        return self.move_id

    @api.model
    def _xsd_versions(self):
        """``{doc_type: XSD version}`` of the supported documents."""
        return XSD_VERSIONS

    @api.depends("move_id.company_id")
    def _compute_company_id(self):
        for document in self:
            document.company_id = document.move_id.company_id

    @api.constrains("state", "voided_date", "voided_by")
    def _check_voided_is_recorded(self):
        for document in self.filtered(lambda d: d.state == "voided"):
            if not (document.voided_date and document.voided_by):
                raise ValidationError(
                    _(
                        "A voided document needs the date and the user that voided it. "
                        "Use Mark as voided in SRI."
                    )
                )

    def write(self, vals):
        if "state" in vals and vals["state"] != "voided":
            voided = self.filtered(lambda d: d.state == "voided")
            if voided:
                raise UserError(
                    _(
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
                    _("An SRI document needs the record it was issued from.")
                )
        return documents

    # --- XML ------------------------------------------------------------------

    def _get_signed_xml(self):
        self.ensure_one()
        if not self.signed_xml:
            raise UserError(_("The document has no signed XML."))
        return base64.b64decode(self.signed_xml)

    def _get_authorized_xml(self):
        self.ensure_one()
        return base64.b64decode(self.authorized_xml or b"")

    @api.model
    def _sign_source(self, source, certificate, expected_key=None):
        """``(core document, access key, signed xml)`` for a posted source record."""
        environment = ENVIRONMENTS[source.company_id.l10n_ec_sri_environment]
        if expected_key:
            environment = ENVIRONMENTS[
                "pruebas" if expected_key[23] == "1" else "produccion"
            ]
        document = source._l10n_ec_sri_build_document()
        key = document.access_key(environment)
        if expected_key and key != expected_key:
            raise UserError(
                _(
                    "The access key would change (date, number or environment). "
                    "An SRI document keeps its key for life: restore the original "
                    "data or issue a credit note."
                )
            )
        xml = source._l10n_ec_sri_build_xml(document, environment.value)
        try:
            validate(
                xml, document.doc_type, self._xsd_versions()[document.doc_type.value]
            )
        except XsdValidationError as exc:
            raise UserError(
                _("The XML does not pass the SRI schema validation:\n%s", exc)
            ) from None
        try:
            signed = sign_xml(xml, certificate._get_identity())
        except SigningError as exc:
            raise UserError(_("The document cannot be signed: %s", exc)) from None
        return document, key, signed

    @api.model
    def _issue(self, move):
        """Create, sign and schedule the SRI document of a freshly posted move."""
        return self._issue_source(move, {"move_id": move.id})

    @api.model
    def _issue_source(self, source, link):
        """Create, sign and schedule the SRI document of ``source``.

        ``link`` holds the field tying the new record to ``source``; the caller stores
        the result on ``source``.
        """
        certificate = source.company_id._l10n_ec_sri_get_certificate()
        document, key, signed = self._sign_source(source, certificate)
        record = self.sudo().create(
            {
                **link,
                "doc_type": document.doc_type.value,
                "environment": source.company_id.l10n_ec_sri_environment,
                "access_key": key,
                "state": "signed",
                "certificate_id": certificate.id,
                "signed_xml": base64.b64encode(signed),
            }
        )
        record._schedule()
        return record

    def _reissue(self, source):
        """Re-sign a rejected document after its data was fixed (same access key)."""
        self.ensure_one()
        self._check_not_voided()
        if self.state not in ("draft", "rejected", "not_authorized"):
            raise UserError(
                _("The SRI document %s cannot be signed again in state %s.")
                % (self.access_key, self.state)
            )
        certificate = source.company_id._l10n_ec_sri_get_certificate()
        _doc, _key, signed = self._sign_source(source, certificate, self.access_key)
        new_state = (
            "signed"
            if self.state == "draft"
            else mark_signed(FlowState(self.state)).value
        )
        self._cancel_activities()
        self.sudo().write(
            {
                "state": new_state,
                "certificate_id": certificate.id,
                "signed_xml": base64.b64encode(signed),
                "attempts": 0,
                "since": False,
                "last_attempt_at": False,
                "next_attempt_at": False,
                "needs_review": False,
                "last_result_json": False,
            }
        )
        self._schedule()

    def _check_not_voided(self):
        self.ensure_one()
        if self.state == "voided":
            raise UserError(
                _(
                    "%s was voided in the SRI: it keeps its access key and sequential "
                    "and cannot be posted or issued again.",
                    self._source().display_name,
                )
            )

    # --- scheduling -----------------------------------------------------------

    def _schedule(self, at=None):
        cron = self.env.ref("l10n_ec_sri.ir_cron_process_documents", False)
        if cron:
            cron.sudo()._trigger(at)

    @api.model
    def _cron_process(self, now=None):
        """Send and query every document that is due (called by the cron)."""
        now = now or fields.Datetime.now()
        documents = self.sudo().search(
            [
                ("state", "in", list(ACTIONABLE)),
                ("needs_review", "=", False),
                "|",
                ("next_attempt_at", "=", False),
                ("next_attempt_at", "<=", now),
            ],
            limit=BATCH_SIZE,
            order="id",
        )
        for document in documents:
            # No savepoint around the document: ``_process_one`` commits after every
            # network step, and a COMMIT ends any savepoint that is still open. Each
            # step carries its own savepoint instead (see ``_process_one``).
            try:
                document._process_one(now)
            except Exception as exc:
                _logger.exception("SRI document %s failed", document.access_key)
                document._rollback()
                document._flag_after_failure(exc)
            document._commit()
        self._cron_retry_rides(now)

    @api.model
    def _cron_retry_rides(self, now=None):
        """Retry the RIDE (and its email) of authorized documents whose render failed."""
        now = now or fields.Datetime.now()
        documents = self.sudo().search(
            [
                ("state", "=", "authorized"),
                ("ride_state", "=", "pending"),
                "|",
                ("ride_next_attempt_at", "=", False),
                ("ride_next_attempt_at", "<=", now),
            ],
            limit=BATCH_SIZE,
            order="id",
        )
        for document in documents:
            try:
                with self.env.cr.savepoint():
                    document._deliver_ride()
            except Exception:
                _logger.exception("RIDE retry of %s failed", document.access_key)
            document._commit()

    def _commit(self):
        if not getattr(threading.current_thread(), "testing", False):
            self.env.cr.commit()  # pylint: disable=invalid-commit

    def _rollback(self):
        """Drop what the failed step left uncommitted (never in tests: one transaction)."""
        if not getattr(threading.current_thread(), "testing", False):
            self.env.cr.rollback()  # pylint: disable=invalid-commit

    def _flag_after_failure(self, exc):
        """Ask for a review after an unexpected failure, whatever state the cursor is in."""
        try:
            with self.env.cr.savepoint():
                self._flag("system", str(exc) or exc.__class__.__name__)
        except Exception:
            _logger.exception(
                "Could not flag the SRI document %s for review", self.access_key
            )

    def _lock(self):
        """Row lock so two workers never process the same document."""
        self.env.cr.execute(
            "SELECT id FROM l10n_ec_sri_document WHERE id = %s "
            "FOR NO KEY UPDATE SKIP LOCKED",
            [self.id],
        )
        return bool(self.env.cr.fetchone())

    # --- the flow -------------------------------------------------------------

    def _process_one(self, now):
        """Do what the core flow says until it asks to wait or stop."""
        self.ensure_one()
        if not self._lock():
            return
        for _i in range(6):
            step = next_action(
                FlowState(self.state),
                self._load_result(),
                self.attempts,
                now,
                since=self.since,
                last_attempt_at=self.last_attempt_at,
            )
            if step.kind is StepKind.SEND:
                self._run_step(self._do_send, now)
            elif step.kind is StepKind.QUERY:
                self._run_step(self._do_query, now)
            elif step.kind is StepKind.WAIT_UNTIL:
                self.sudo().next_attempt_at = step.run_at
                self._schedule(step.run_at)
                return
            elif step.kind in (StepKind.NEEDS_FIX, StepKind.STOP):
                self._flag("system", step.reason, stop=step.kind is StepKind.STOP)
                return
            else:  # DONE, or SIGN (never reached: documents are created signed)
                return

    def _run_step(self, step, now):
        """One network step: undone as a whole if it fails, committed once it is done.

        The savepoint closes before the commit: a COMMIT ends every open savepoint, so
        committing inside it fails with ``InvalidSavepointSpecification``.
        """
        with self.env.cr.savepoint():
            step(now)
        self._commit()

    def _timeout(self):
        """``(connect, read)`` seconds from ``l10n_ec_sri.timeout`` ("5,30")."""
        raw = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("l10n_ec_sri.timeout", DEFAULT_TIMEOUT)
        )
        try:
            connect, read = (float(part) for part in raw.split(","))
        except ValueError:
            connect, read = (float(part) for part in DEFAULT_TIMEOUT.split(","))
        return connect, read

    def _client(self):
        self.ensure_one()
        env_enum = ENVIRONMENTS[self.environment]
        connect, read = self._timeout()
        base_url = None
        if self.environment == "pruebas" and self.company_id.l10n_ec_sri_dev_mode:
            base_url = os.environ.get(FAKE_URL_ENV) or None
        return SriClient(
            env_enum,
            timeout=(connect, read),
            session=requests.Session(),
            base_url=base_url,
        )

    def _do_send(self, now):
        self.ensure_one()
        try:
            outcome = self._client().send(self._get_signed_xml())
        except SriUnavailable as exc:
            outcome = exc
        new_state = on_send_result(FlowState(self.state), outcome)
        self._apply_result("reception", outcome, new_state, now, queried=False)

    def _do_query(self, now):
        self.ensure_one()
        try:
            outcome = self._client().authorize(self.access_key)
        except SriUnavailable as exc:
            outcome = exc
        new_state = on_query_result(FlowState(self.state), outcome)
        self._apply_result("authorization", outcome, new_state, now, queried=True)

    def _apply_result(self, source, outcome, new_state, now, queried):
        vals = {
            "state": new_state.value,
            "last_attempt_at": now,
            "next_attempt_at": False,
            "last_result_json": json.dumps(self._dump_result(outcome)),
        }
        if queried:
            vals["attempts"] = self.attempts + 1
        if new_state.value in WAITING and not self.since:
            vals["since"] = now
        self.sudo().write(vals)
        self._store_messages(source, outcome)
        if new_state is FlowState.AUTHORIZED:
            self._on_authorized(outcome.latest)
        elif new_state in (FlowState.REJECTED, FlowState.NOT_AUTHORIZED):
            self._flag(source, _("The SRI did not accept the document."))

    # --- result (de)serialization --------------------------------------------

    @staticmethod
    def _dump_messages(messages):
        return [
            {
                "identifier": m.identifier,
                "message": m.message,
                "additional_info": m.additional_info,
                "type": m.type,
            }
            for m in messages
        ]

    @classmethod
    def _dump_result(cls, outcome):
        if isinstance(outcome, SriUnavailable):
            return {
                "kind": "unavailable",
                "error": outcome.kind,
                "message": str(outcome),
            }
        if isinstance(outcome, ReceptionResult):
            return {
                "kind": "reception",
                "state": outcome.state.value,
                "messages": cls._dump_messages(outcome.messages),
            }
        latest = outcome.latest
        return {
            "kind": "authorization",
            "count": outcome.count,
            "state": latest.state.value if latest else None,
            "messages": cls._dump_messages(latest.messages) if latest else [],
        }

    def _load_result(self):
        self.ensure_one()
        raw = self.sudo().last_result_json
        if not raw:
            return None
        data = json.loads(raw)
        messages = tuple(Message(**m) for m in data.get("messages", ()))
        if data["kind"] == "unavailable":
            return SriUnavailable(data.get("message", ""), kind=data.get("error", ""))
        if data["kind"] == "reception":
            voucher = ReceptionVoucher(self.access_key, messages)
            return ReceptionResult(ReceptionState(data["state"]), (voucher,))
        auths = ()
        if data.get("state"):
            auths = (
                Authorization(AuthorizationState(data["state"]), messages=messages),
            )
        return AuthorizationResult(self.access_key, data.get("count", 0), auths)

    def _store_messages(self, source, outcome):
        self.ensure_one()
        self.sri_message_ids.sudo().write({"current": False})
        if isinstance(outcome, SriUnavailable):
            self.env["l10n_ec.sri.message"].sudo().create(
                {
                    "document_id": self.id,
                    "source": "system",
                    "message": _("The SRI could not be reached (%s).", outcome.kind),
                    "additional_info": str(outcome),
                    "classification": "retry_later",
                    "summary": "SRI unreachable: the result is unknown, query before resending.",
                }
            )
            return
        if isinstance(outcome, ReceptionResult):
            messages = outcome.messages
        else:
            messages = outcome.latest.messages if outcome.latest else ()
        vals = []
        for message in messages:
            info = classify(message.identifier)
            vals.append(
                {
                    "document_id": self.id,
                    "source": source,
                    "identifier": message.identifier,
                    "message": message.message,
                    "additional_info": message.additional_info,
                    "type": "ERROR" if message.is_error else "ADVERTENCIA",
                    "classification": info.action.value,
                    "summary": info.summary,
                }
            )
        self.env["l10n_ec.sri.message"].sudo().create(vals)

    # --- outcomes -------------------------------------------------------------

    def _on_authorized(self, authorization):
        self.ensure_one()
        authorized_at = authorization.authorized_at
        if authorized_at is not None:
            authorized_at = authorized_at.astimezone(timezone.utc).replace(tzinfo=None)
        self.sudo().write(
            {
                "authorization_number": authorization.authorization_number
                or self.access_key,
                "authorization_date": authorized_at or fields.Datetime.now(),
                "authorized_xml": base64.b64encode(
                    self._authorization_envelope(authorization)
                ),
                "needs_review": False,
            }
        )
        self._cancel_activities()
        self._after_authorized()

    @staticmethod
    def _authorization_envelope(authorization):
        """The ``<autorizacion>`` document that wraps the authorized comprobante."""
        root = etree.Element("autorizacion")
        etree.SubElement(root, "estado").text = authorization.state.value
        etree.SubElement(
            root, "numeroAutorizacion"
        ).text = authorization.authorization_number
        if authorization.authorized_at is not None:
            etree.SubElement(
                root, "fechaAutorizacion"
            ).text = authorization.authorized_at.isoformat()
        etree.SubElement(root, "ambiente").text = authorization.environment or ""
        etree.SubElement(root, "comprobante").text = etree.CDATA(
            authorization.voucher_xml or ""
        )
        return etree.tostring(root, xml_declaration=True, encoding="UTF-8")

    # --- RIDE and email -------------------------------------------------------

    def _deliver_ride(self, replace=False):
        """Render the RIDE and email it. The document stays AUTORIZADO whatever
        happens here; a failed render is recorded and retried by the cron."""
        self.ensure_one()
        source = self._source()
        try:
            with self.env.cr.savepoint():
                # ``commit_assetsbundle=False``: the first render of a fresh database
                # would otherwise COMMIT the generated assets inside this savepoint.
                report = self.env["ir.actions.report"].with_context(
                    force_report_rendering=True, commit_assetsbundle=False
                )
                pdf, _kind = report._render_qweb_pdf(
                    source._l10n_ec_sri_ride_report(), source.ids
                )
                self._attach(
                    self.access_key + ".pdf", pdf, "application/pdf", replace=replace
                )
        except Exception as exc:
            _logger.exception("RIDE of %s could not be rendered", self.access_key)
            self._record_ride_failure(exc)
            return False
        self.sudo().write(
            {"ride_state": "done", "ride_error": False, "ride_next_attempt_at": False}
        )
        try:
            with self.env.cr.savepoint():
                self._send_email(self._attachments())
        except Exception:
            _logger.exception("Email of %s could not be queued", self.access_key)
        return True

    def _attach(self, name, content, mimetype, replace=False):
        """Attach ``content`` to the source record once (the same name is reused)."""
        self.ensure_one()
        source = self._source()
        Attachment = self.env["ir.attachment"].sudo()
        existing = Attachment.search(
            [
                ("res_model", "=", source._name),
                ("res_id", "=", source.id),
                ("name", "=", name),
            ],
            limit=1,
        )
        if existing:
            if replace:
                existing.datas = base64.b64encode(content)
            return existing
        return Attachment.create(
            {
                "name": name,
                "res_model": source._name,
                "res_id": source.id,
                "mimetype": mimetype,
                "datas": base64.b64encode(content),
            }
        )

    def _after_authorized(self):
        """Attach the authorized XML, then render the RIDE and email both."""
        self.ensure_one()
        self._attach(
            self.access_key + ".xml", self._get_authorized_xml(), "application/xml"
        )
        self.sudo()._deliver_ride()

    def _send_email(self, attachments):
        self.ensure_one()
        source = self._source()
        if self.email_sent or not source.company_id.l10n_ec_sri_send_email:
            return
        if not source.partner_id.email:
            return
        source._l10n_ec_sri_email_template().send_mail(
            source.id,
            force_send=False,
            email_values={"attachment_ids": [(6, 0, attachments.ids)]},
        )
        self.sudo().email_sent = True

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

    def _attachments(self):
        self.ensure_one()
        return (
            self.env["ir.attachment"]
            .sudo()
            .search(
                [
                    ("res_model", "=", self._source()._name),
                    ("res_id", "=", self._source().id),
                    (
                        "name",
                        "in",
                        [self.access_key + ".xml", self.access_key + ".pdf"],
                    ),
                ]
            )
        )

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
        except Exception:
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
        except Exception:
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
        except Exception:
            _logger.debug("Could not invalidate the RIDE fields", exc_info=True)

    def _ride_failed(self, exc):
        self.ensure_one()
        attempts = self.ride_attempts + 1
        retry = should_retry(attempts)
        message = ("%s: %s" % (type(exc).__name__, exc))[:300]  # technical, admins
        due = fields.Datetime.now() + retry_delay(attempts)
        self.sudo().write(
            {
                "ride_attempts": attempts,
                "ride_error": message,
                "ride_state": "pending" if retry else "failed",
                "ride_next_attempt_at": due if retry else False,
            }
        )
        if retry:
            self._schedule(due)
        if attempts == 1 or not retry:
            if retry:
                body = _(
                    "The document was authorized but the RIDE could not be generated "
                    "yet (attempt %(n)s). It will be retried automatically; no action "
                    "is needed unless it keeps failing.",
                    n=attempts,
                )
            else:
                body = _(
                    "The document was authorized but the RIDE could not be generated "
                    "after %(n)s attempts. Use Regenerate RIDE to try again; if it "
                    "keeps failing, ask your administrator to check the server log.",
                    n=attempts,
                )
            self._source().sudo().message_post(body=body, subtype_xmlid="mail.mt_note")

    def _flag(self, source, reason, stop=False):
        """Ask a person to look at the document (once per episode)."""
        self.ensure_one()
        if self.needs_review:
            return
        self.sudo().needs_review = True
        if source == "system":
            self.env["l10n_ec.sri.message"].sudo().create(
                {
                    "document_id": self.id,
                    "source": "system",
                    "message": reason,
                    "classification": "stop",
                    "summary": "Automatic processing stopped.",
                }
            )
        source = self._source()
        user = source._l10n_ec_sri_responsible()
        source.sudo().activity_schedule(
            "mail.mail_activity_data_todo",
            summary=_("SRI: review the electronic document"),
            note=reason,
            user_id=user.id,
        )

    def _cancel_activities(self):
        activities = (
            self.env["mail.activity"]
            .sudo()
            .search(
                [
                    ("res_model", "=", self._source()._name),
                    ("res_id", "in", self._source().ids),
                    ("summary", "like", ACTIVITY_PREFIX),
                ]
            )
        )
        activities.unlink()

    # --- user actions ---------------------------------------------------------

    def action_send(self):
        """Send a signed document now instead of waiting for the cron."""
        for document in self:
            if document.state != "signed":
                raise UserError(_("Only signed documents can be sent."))
            document._process_one(fields.Datetime.now())

    def action_check(self):
        """Ask the SRI for the authorization now."""
        for document in self:
            if document.state not in WAITING:
                raise UserError(
                    _("There is nothing to query for a document in state %s.")
                    % document.state
                )
            document._do_query(fields.Datetime.now())

    def action_retry(self):
        """Sign and send a rejected document again with the same access key."""
        for document in self:
            if document.state not in ("rejected", "not_authorized"):
                raise UserError(
                    _("Only rejected documents can be retried: wait for the result.")
                )
            document._reissue(document._source())

    def action_regenerate_ride(self):
        """Render the RIDE again now (also resets the automatic retries)."""
        result = None
        for document in self:
            if document.state != "authorized":
                raise UserError(_("Only authorized documents have a RIDE."))
            document = document.sudo()
            document.write(
                {
                    "ride_state": "pending",
                    "ride_attempts": 0,
                    "ride_error": False,
                    "ride_next_attempt_at": False,
                }
            )
            if document._deliver_ride(replace=True):
                params = {
                    "title": _("RIDE"),
                    "message": _("The RIDE was generated."),
                    "type": "success",
                }
            else:
                params = {
                    "title": _("RIDE"),
                    "message": _(
                        "The RIDE could not be generated: %s", document.ride_error
                    ),
                    "type": "warning",
                }
            result = {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": params,
            }
        return result

    # --- voiding --------------------------------------------------------------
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
            "name": _("Mark as voided in SRI"),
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
                _("Only SRI managers can mark a document as voided in the SRI.")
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
                _(
                    "Only authorized documents can be marked as voided in the SRI. A "
                    "document the SRI never authorized is corrected and sent again, or "
                    "cancelled, without voiding."
                )
            )
        if not voided_date:
            raise UserError(_("Enter the date the document was voided in the SRI."))
        if voided_date > fields.Date.context_today(self):
            raise UserError(_("The voiding date cannot be in the future."))
        authorized_on = fields.Datetime.context_timestamp(
            self, self.authorization_date
        ).date()
        if voided_date < authorized_on:
            raise UserError(
                _(
                    "The voiding date cannot be before the authorization date (%s).",
                    authorized_on,
                )
            )

    def _post_voided_note(self, user):
        self.ensure_one()
        source = self._source()
        body = _(
            "%(label)s was voided in the SRI on %(date)s by %(user)s.",
            label=source.display_name,
            date=self.voided_date,
            user=user.name,
        )
        if self.voided_reference:
            body = "%s %s" % (body, _("Reference: %s", self.voided_reference))
        # The note names the user, so it is posted by OdooBot: a manager without an
        # email address (or a database without a mail domain) must still be able to
        # record the voiding.
        source.message_post(
            body=body,
            subtype_xmlid="mail.mt_note",
            author_id=self.env.ref("base.partner_root").id,
        )

    def action_download_xml(self):
        self.ensure_one()
        field = "authorized_xml" if self.authorized_xml else "signed_xml"
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/l10n_ec.sri.document/%d/%s/%s.xml?download=true"
            % (self.id, field, self.access_key),
            "target": "self",
        }

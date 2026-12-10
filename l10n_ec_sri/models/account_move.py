import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from sri_ec.catalogs import (
    DEFAULT_SUPPORT_CODE,
    DocumentType,
    Environment,
    support_code_choices,
)
from sri_ec.documents import normalize_rate, withheld_amount
from sri_ec.xml import (
    build_credit_note,
    build_debit_note,
    build_invoice,
    build_purchase_settlement,
    build_withholding,
)

from . import mapping

_logger = logging.getLogger(__name__)

SRI_CODES = ("01", "04", "05")
SETTLEMENT_CODE = DocumentType.LIQUIDACION_COMPRA.value  # issued from a vendor bill
WITHHOLD_CODE = DocumentType.COMPROBANTE_RETENCION.value
# Tipo de sustento (codSustento): why the purchase is being withheld. Shared catalog.
SUPPORT_CODES = support_code_choices()
BILL_AUTH_LENGTHS = (10, 37, 49)


class AccountMove(models.Model):
    _inherit = "account.move"

    l10n_ec_sri_document_id = fields.Many2one(
        "l10n_ec.sri.document",
        string="SRI Document",
        copy=False,
        readonly=True,
        index=True,
        ondelete="set null",
    )
    l10n_ec_sri_state = fields.Selection(
        related="l10n_ec_sri_document_id.state",
        string="SRI Status",
        store=True,
        index=True,
    )
    l10n_ec_sri_access_key = fields.Char(
        related="l10n_ec_sri_document_id.access_key", string="Access Key"
    )
    l10n_ec_sri_authorization_number = fields.Char(
        related="l10n_ec_sri_document_id.authorization_number",
        string="Authorization Number",
    )
    l10n_ec_sri_authorization_date = fields.Datetime(
        related="l10n_ec_sri_document_id.authorization_date",
        string="Authorization Date",
    )
    l10n_ec_sri_ride_state = fields.Selection(
        related="l10n_ec_sri_document_id.ride_state", string="RIDE Status"
    )
    l10n_ec_sri_voided_date = fields.Date(
        related="l10n_ec_sri_document_id.voided_date", string="Voided On"
    )
    l10n_ec_sri_voided_by = fields.Many2one(
        related="l10n_ec_sri_document_id.voided_by", string="Voided By"
    )
    l10n_ec_sri_voided_reference = fields.Char(
        related="l10n_ec_sri_document_id.voided_reference", string="Voiding Reference"
    )
    l10n_ec_sri_needs_review = fields.Boolean(
        related="l10n_ec_sri_document_id.needs_review", string="SRI Needs Review"
    )
    l10n_ec_sri_message_ids = fields.One2many(
        related="l10n_ec_sri_document_id.current_message_ids",
        string="SRI Messages",
    )
    l10n_ec_sri_attempts = fields.Integer(
        related="l10n_ec_sri_document_id.attempts", string="SRI Queries"
    )
    # Withholding (comprobante de retención): an entry move that points to its bill.
    l10n_ec_withhold_origin_id = fields.Many2one(
        "account.move",
        string="Withheld Bill",
        copy=False,
        readonly=True,
        index=True,
        ondelete="restrict",
    )
    l10n_ec_withhold_ids = fields.One2many(
        "account.move", "l10n_ec_withhold_origin_id", string="Withholding Entries"
    )
    l10n_ec_withhold_count = fields.Integer(
        string="Withholdings", compute="_compute_l10n_ec_withhold_count"
    )
    l10n_ec_withhold_line_ids = fields.One2many(
        "l10n_ec.sri.withhold.line", "move_id", string="Withheld Taxes", copy=False
    )
    l10n_ec_reimbursement_ids = fields.One2many(
        "l10n_ec.sri.reimbursement",
        "move_id",
        string="Reimbursed Documents",
        copy=False,
    )
    l10n_ec_sri_support_code = fields.Selection(
        SUPPORT_CODES,
        string="Support Type (SRI)",
        default=DEFAULT_SUPPORT_CODE,
        copy=False,
        help="codSustento: the tax support of the purchase (ATS table 5).",
    )
    l10n_ec_sri_bill_auth = fields.Char(
        string="Supplier Authorization No.",
        copy=False,
        size=49,
        help="Authorization number of the supplier's document (10, 37 or 49 digits). "
        "The ATS needs it for every purchase.",
    )
    l10n_ec_sri_support_auth = fields.Char(
        string="Supporting Authorization No.",
        copy=False,
        size=49,
        help="Authorization number of the supplier's document (10, 37 or 49 digits).",
    )

    @api.constrains("l10n_ec_sri_bill_auth")
    def _check_l10n_ec_sri_bill_auth(self):
        for move in self:
            auth = (move.l10n_ec_sri_bill_auth or "").strip()
            if auth and not (
                auth.isascii() and auth.isdigit() and len(auth) in BILL_AUTH_LENGTHS
            ):
                raise ValidationError(
                    _(
                        "The supplier authorization number of %s must have 10, 37 "
                        "or 49 digits.",
                        move.display_name,
                    )
                )

    l10n_ec_sri_auto_number = fields.Boolean(
        string="Automatic SRI Number",
        compute="_compute_l10n_ec_sri_auto_number",
        help="The number comes from the journal series (entity, emission point and "
        "next sequential), so the form never asks for it.",
    )

    @api.depends(
        "journal_id.l10n_ec_sri_enabled",
        "move_type",
        "country_code",
        "l10n_latam_document_type_id",
    )
    def _compute_l10n_ec_sri_auto_number(self):
        for move in self:
            move.l10n_ec_sri_auto_number = bool(
                move.country_code == "EC"
                and move.journal_id.l10n_ec_sri_enabled
                and (
                    move.move_type in ("out_invoice", "out_refund")
                    or move._l10n_ec_is_settlement()
                )
            )

    def _l10n_ec_is_settlement(self):
        """A vendor bill of type 03 on an SRI purchase journal: a liquidación de
        compra that the company issues to its supplier."""
        self.ensure_one()
        return bool(
            self.move_type == "in_invoice"
            and self.journal_id.type == "purchase"
            and self.journal_id.l10n_ec_sri_enabled
            and self.l10n_latam_document_type_id.code == SETTLEMENT_CODE
        )

    def _is_manual_document_number(self):
        """Our own settlements are numbered by the journal series, not typed in."""
        if self._l10n_ec_is_settlement():
            return False
        return super()._is_manual_document_number()

    def _get_l10n_latam_documents_domain(self):
        """Offer the liquidación de compra on an SRI purchase journal.

        ``l10n_ec`` only lists invoice-like types on a vendor bill, since a supplier
        normally issues the document. Here the company issues it.
        """
        self.ensure_one()
        domain = super()._get_l10n_latam_documents_domain()
        if not (
            self.country_code == "EC"
            and self.journal_id.l10n_latam_use_documents
            and self.move_type == "in_invoice"
            and self.journal_id.type == "purchase"
            and self.journal_id.l10n_ec_sri_enabled
            and not self.debit_origin_id
        ):
            return domain
        liquidation = self.env.ref("l10n_ec.ec_dt_03", raise_if_not_found=False)
        if not liquidation:
            return domain
        result = []
        for leaf in domain:
            if isinstance(leaf, (list, tuple)) and len(leaf) == 3:
                field, operator, value = leaf
                if field == "internal_type" and operator == "in":
                    leaf = (field, operator, list(value) + ["purchase_liquidation"])
                elif field == "internal_type" and operator == "=":
                    leaf = (field, "in", [value, "purchase_liquidation"])
                elif field == "id" and operator == "in":
                    leaf = (field, operator, list(value) + liquidation.ids)
            result.append(leaf)
        return result

    @api.depends("l10n_ec_withhold_ids.state")
    def _compute_l10n_ec_withhold_count(self):
        for move in self:
            move.l10n_ec_withhold_count = len(
                move.l10n_ec_withhold_ids.filtered(lambda m: m.state != "cancel")
            )

    def _get_starting_sequence(self):
        """Withholdings are numbered ``Ret 001-002-000000001`` per emission point."""
        if self.l10n_ec_withhold_origin_id and self.journal_id.l10n_ec_entity:
            return "Ret %s-%s-%09d" % (
                self.journal_id.l10n_ec_entity,
                self.journal_id.l10n_ec_emission,
                0,
            )
        return super()._get_starting_sequence()

    def _l10n_ec_sri_document_code(self):
        """SRI codDoc (01/04/05/07) when this move is a document we issue, else False."""
        self.ensure_one()
        if self.l10n_ec_withhold_origin_id and self.move_type == "entry":
            return WITHHOLD_CODE
        if self._l10n_ec_is_settlement():
            return SETTLEMENT_CODE
        if self.move_type not in ("out_invoice", "out_refund"):
            return False
        code = self.l10n_latam_document_type_id.code
        return code if code in SRI_CODES else False

    def _l10n_ec_sri_applies(self):
        """True when posting this move must produce an SRI electronic document."""
        self.ensure_one()
        return bool(
            self.company_id.account_fiscal_country_id.code == "EC"
            and self.journal_id.l10n_ec_sri_enabled
            and self._l10n_ec_sri_document_code()
        )

    def _l10n_ec_sri_check_ready(self):
        """Refuse to post if the company cannot sign (no valid certificate)."""
        company = self.company_id
        certificate = company._l10n_ec_sri_get_certificate()
        if not certificate:
            raise UserError(
                _(
                    "Company %s has no active SRI certificate. Upload the .p12 "
                    "signature in Invoicing > Configuration > SRI Certificates "
                    "before issuing electronic documents."
                )
                % company.name
            )
        if certificate.state == "expired":
            raise UserError(
                _("The SRI certificate of %s has expired. Upload a new one.")
                % company.name
            )

    def _l10n_ec_check_dedicated_journal(self):
        """An SRI withholding journal only takes withholdings (it shares the series)."""
        for move in self:
            if (
                move.journal_id._l10n_ec_is_withhold_journal()
                and not move.l10n_ec_withhold_origin_id
            ):
                raise UserError(
                    _(
                        "Journal %s is dedicated to SRI withholdings: post this "
                        "entry in another journal.",
                        move.journal_id.display_name,
                    )
                )

    def _post(self, soft=True):
        self.filtered(lambda m: m.state == "draft")._l10n_ec_check_dedicated_journal()
        # A voided document is terminal: Odoo may reset it to draft (to cancel it), but
        # it is never posted, signed or sent again.
        for move in self.filtered(lambda m: m.state != "posted"):
            if move.l10n_ec_sri_document_id:
                move.l10n_ec_sri_document_id.sudo()._check_not_voided()
        to_issue = self.filtered(
            lambda m: m.state == "draft" and m._l10n_ec_sri_applies()
        )
        for move in to_issue:
            move._l10n_ec_sri_check_ready()
        for move in to_issue.filtered("l10n_ec_withhold_origin_id"):
            move._l10n_ec_withhold_check()
        posted = super()._post(soft=soft)
        documents = self.env["l10n_ec.sri.document"]
        for move in posted.filtered(
            lambda m: m.state == "posted" and m._l10n_ec_sri_applies()
        ):
            if move.l10n_ec_sri_document_id:
                move.l10n_ec_sri_document_id._reissue(move)
            else:
                move.l10n_ec_sri_document_id = documents._issue(move)
        posted.filtered("l10n_ec_withhold_origin_id")._l10n_ec_withhold_reconcile()
        return posted

    # --- withholdings ---------------------------------------------------------

    def _l10n_ec_withhold_check(self):
        """The entry must say exactly what the SRI document will say."""
        self.ensure_one()
        lines = self.l10n_ec_withhold_line_ids
        for row in lines:
            self._l10n_ec_withhold_check_row(row)
        withheld = round(sum(lines.mapped("amount")), 2)
        debit = round(sum(self.line_ids.mapped("debit")), 2)
        credit = round(sum(self.line_ids.mapped("credit")), 2)
        if not lines or withheld != debit or withheld != credit:
            raise UserError(
                _(
                    "The journal items of %s do not match its withheld taxes. "
                    "Cancel it and issue the withholding again from the bill.",
                    self.display_name,
                )
            )

    def _l10n_ec_withhold_check_row(self, row):
        """A row keeps the SRI code, percentage and amount of its tax."""
        kind, code = mapping.retention_code(row.tax_id)
        rate = normalize_rate(row.rate)
        if (row.kind, row.code) != (kind, code):
            problem = _("SRI code")
        elif rate != normalize_rate(abs(row.tax_id.amount)):
            problem = _("percentage")
        elif row.base <= 0:
            problem = _("base")
        elif mapping.money(row.amount) != withheld_amount(
            mapping.money(row.base), rate
        ):
            problem = _("amount")
        else:
            return
        raise UserError(
            _(
                "The withheld row of %(tax)s in %(move)s has a wrong value (%(problem)s). "
                "Cancel the withholding and issue it again from the bill.",
                tax=row.tax_id.name,
                move=self.display_name,
                problem=problem,
            )
        )

    def _l10n_ec_withhold_payable_lines(self):
        return self.line_ids.filtered(
            lambda line: line.account_id.account_type == "liability_payable"
        )

    def _l10n_ec_withhold_reconcile(self):
        """Settle the bill's payable with the withholding (idempotent)."""
        for move in self:
            bill = move.l10n_ec_withhold_origin_id
            payable = move._l10n_ec_withhold_payable_lines()
            lines = (payable | bill._l10n_ec_withhold_payable_lines()).filtered_domain(
                [("account_id", "=", payable.account_id.id), ("reconciled", "=", False)]
            )
            if len(lines) > 1 and payable & lines:
                lines.reconcile()

    def _l10n_ec_withhold_unreconcile(self):
        """A withholding that leaves the posted state stops settling its bill."""
        self.filtered("l10n_ec_withhold_origin_id").line_ids.remove_move_reconcile()

    def action_l10n_ec_withhold(self):
        """Open the wizard that issues the retención of this vendor bill."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Withholding (retención)"),
            "res_model": "l10n_ec.sri.withhold.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_move_id": self.id},
        }

    def action_l10n_ec_view_withholds(self):
        self.ensure_one()
        withholds = self.l10n_ec_withhold_ids.filtered(lambda m: m.state != "cancel")
        action = {
            "type": "ir.actions.act_window",
            "name": _("Withholdings"),
            "res_model": "account.move",
        }
        if len(withholds) == 1:
            action.update(view_mode="form", res_id=withholds.id)
        else:
            action.update(view_mode="tree,form", domain=[("id", "in", withholds.ids)])
        return action

    def _l10n_ec_sri_check_can_revert(self):
        for move in self:
            document = move.l10n_ec_sri_document_id
            # A voided document may go to draft: Odoo cancels from there. It is never
            # posted again (see ``_post``).
            if document and document.state not in (
                "rejected",
                "not_authorized",
                "voided",
            ):
                labels = dict(
                    document._fields["state"]._description_selection(self.env)
                )
                if document.state == "authorized":
                    message = _(
                        "%s was issued to the SRI (%s) and cannot be reset or "
                        "cancelled. Void it in the SRI portal and record it with "
                        "Mark as voided in SRI, or issue a credit note instead."
                    )
                else:
                    message = _(
                        "%s was issued to the SRI (%s) and cannot be reset or "
                        "cancelled. Issue a credit note instead."
                    )
                raise UserError(
                    message
                    % (move.display_name, labels.get(document.state, document.state))
                )

    def _l10n_ec_check_no_active_withholding(self):
        """A bill keeps its withholding: the payable they settled would be orphaned."""
        for move in self:
            active = move.l10n_ec_withhold_ids.filtered(lambda m: m.state != "cancel")
            if active:
                raise UserError(
                    _(
                        "%(bill)s has the withholding %(withholding)s. Cancel the "
                        "withholding first, then reset or cancel the bill.",
                        bill=move.display_name,
                        withholding=", ".join(active.mapped("display_name")),
                    )
                )

    def button_draft(self):
        self._l10n_ec_check_no_active_withholding()
        self._l10n_ec_sri_check_can_revert()
        result = super().button_draft()
        self._l10n_ec_withhold_unreconcile()
        return result

    def button_cancel(self):
        self._l10n_ec_check_no_active_withholding()
        self._l10n_ec_sri_check_can_revert()
        result = super().button_cancel()
        self._l10n_ec_withhold_unreconcile()
        return result

    def action_l10n_ec_sri_send(self):
        self.l10n_ec_sri_document_id.action_send()

    def action_l10n_ec_sri_check(self):
        self.l10n_ec_sri_document_id.action_check()

    def action_l10n_ec_sri_retry(self):
        self.l10n_ec_sri_document_id.action_retry()

    def action_l10n_ec_sri_mark_voided(self):
        self.ensure_one()
        if not self.l10n_ec_sri_document_id:
            raise UserError(_("This document has no SRI record."))
        return self.l10n_ec_sri_document_id.sudo().action_open_void_wizard()

    def action_l10n_ec_sri_regenerate_ride(self):
        self.ensure_one()
        return self.l10n_ec_sri_document_id.action_regenerate_ride()

    def action_l10n_ec_sri_download_xml(self):
        self.ensure_one()
        return self.l10n_ec_sri_document_id.action_download_xml()

    def _l10n_ec_sri_ride(self):
        """Values printed by the RIDE report (from the signed XML) plus the barcode."""
        self.ensure_one()
        document = self.l10n_ec_sri_document_id
        if not document:
            raise UserError(
                _("%s was not issued to the SRI: there is no RIDE.", self.display_name)
            )
        return document._ride_values()

    def _l10n_ec_sri_attach(self, name, content, mimetype, replace=False):
        """Attach ``content`` once (same name on the same move is reused)."""
        self.ensure_one()
        return self.l10n_ec_sri_document_id._attach(
            name, content, mimetype, replace=replace
        )

    def _l10n_ec_sri_after_authorized(self, document):
        """Attach the authorized XML, then render the RIDE and email both."""
        self.ensure_one()
        document._after_authorized()

    def _l10n_ec_sri_send_email(self, document, attachments):
        self.ensure_one()
        document._send_email(attachments)

    # The interface ``l10n_ec.sri.document`` uses to talk to its source record (see
    # ``_source`` there); an addon issuing documents from another model repeats it.

    def _l10n_ec_sri_responsible(self):
        """The user told when the SRI needs somebody to act."""
        self.ensure_one()
        return self.invoice_user_id or self.create_uid

    def _l10n_ec_sri_ride_report(self):
        """External id of the RIDE report action."""
        return "l10n_ec_sri.action_report_ride"

    def _l10n_ec_sri_email_template(self):
        """The mail template of the authorized-document email."""
        return self.env.ref("l10n_ec_sri.mail_template_authorized")

    def _l10n_ec_sri_build_document(self):
        """Map the move to its core dataclass (raises ``UserError`` if impossible)."""
        self.ensure_one()
        code = self._l10n_ec_sri_document_code()
        if not code:
            raise UserError(
                _("%s is not an SRI electronic document.", self.display_name)
            )
        return mapping.build(self, code)

    def _l10n_ec_sri_build_xml(self, document, environment):
        """The unsigned XML (UTF-8 bytes) of a core document."""
        builder = {
            DocumentType.FACTURA: build_invoice,
            DocumentType.LIQUIDACION_COMPRA: build_purchase_settlement,
            DocumentType.NOTA_CREDITO: build_credit_note,
            DocumentType.NOTA_DEBITO: build_debit_note,
            DocumentType.COMPROBANTE_RETENCION: build_withholding,
        }[document.doc_type]
        return builder(document, Environment(environment))

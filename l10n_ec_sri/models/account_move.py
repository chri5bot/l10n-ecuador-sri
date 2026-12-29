from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from sri_ec.catalogs import DEFAULT_SUPPORT_CODE, support_code_choices
from sri_ec.documents import normalize_rate, withheld_amount

from ..tools import builder
from ..tools.builder import build_document

SRI_DOC_CODES = ("01", "04", "05")
BILL_AUTH_LENGTHS = (10, 37, 49)
SETTLEMENT_CODE = "03"  # liquidación de compra, issued from a vendor bill
IN_FLIGHT = ("sent", "pending", "error_transient")
# Tipo de sustento (codSustento): why the purchase is being withheld. Shared catalog.
SUPPORT_CODES = support_code_choices()


class AccountMove(models.Model):
    _inherit = "account.move"

    l10n_ec_sri_document_id = fields.Many2one(
        "l10n_ec.sri.document",
        string="SRI Document",
        copy=False,
        readonly=True,
        index=True,
    )
    l10n_ec_sri_state = fields.Selection(
        related="l10n_ec_sri_document_id.state",
        string="SRI Status",
        store=True,
        index=True,
    )
    l10n_ec_sri_access_key = fields.Char(
        related="l10n_ec_sri_document_id.access_key", string="Access Key", store=True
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
    l10n_ec_sri_message_ids = fields.One2many(
        related="l10n_ec_sri_document_id.sri_message_ids", string="SRI Messages"
    )
    l10n_ec_sri_error_help = fields.Html(
        string="SRI Errors", compute="_compute_l10n_ec_sri_error_help", sanitize=False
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
                    self.env._(
                        "The supplier authorization number of %s must have 10, 37 "
                        "or 49 digits.",
                        move.display_name,
                    )
                )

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

    # --- applicability -------------------------------------------------------------

    def _l10n_ec_is_settlement(self):
        """A vendor bill of type 03 on an SRI purchase journal: a liquidación de compra
        that the company issues to its supplier."""
        self.ensure_one()
        return bool(
            self.move_type == "in_invoice"
            and self.journal_id.type == "purchase"
            and self.journal_id.l10n_ec_sri_enabled
            and self.l10n_latam_document_type_id.code == SETTLEMENT_CODE
        )

    def _l10n_ec_sri_applies(self):
        self.ensure_one()
        if not (
            self.company_id.sudo().country_code == "EC"
            and self.journal_id.l10n_ec_sri_enabled
            and self.journal_id.l10n_ec_entity
            and self.journal_id.l10n_ec_emission
        ):
            return False
        if self.l10n_ec_withhold_origin_id and self.move_type == "entry":
            return True
        if self.move_type in ("out_invoice", "out_refund"):
            return self.l10n_latam_document_type_id.code in SRI_DOC_CODES
        return self._l10n_ec_is_settlement()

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
            and self.l10n_latam_use_documents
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

    def _l10n_ec_sri_missing_certificate_message(self):
        return self.env._(
            "There is no active SRI signing certificate for %s. Ask an SRI manager to "
            "upload one in Invoicing > Configuration > SRI Ecuador > Certificates.",
            self.company_id.name,
        )

    def _l10n_ec_sri_check_ready(self):
        self.ensure_one()
        certificate = self.company_id.sudo().l10n_ec_sri_certificate_id
        if not certificate:
            raise UserError(self._l10n_ec_sri_missing_certificate_message())
        if certificate.state == "expired":
            raise UserError(
                self.env._(
                    "The SRI signing certificate %s has expired. Upload a renewed one "
                    "before posting.",
                    certificate.name,
                )
            )

    def _l10n_ec_sri_core_document(self):
        self.ensure_one()
        return build_document(self)

    # The interface ``l10n_ec.sri.document`` uses to talk to its source record (see
    # ``_source`` there); an addon issuing documents from another model repeats it.

    def _l10n_ec_sri_label(self):
        """How the document is called in messages and activities."""
        self.ensure_one()
        return self.name

    def _l10n_ec_sri_responsible(self):
        """The user told when the SRI needs somebody to act."""
        self.ensure_one()
        return self.invoice_user_id or self.create_uid

    def _l10n_ec_sri_ride_report(self):
        """External id of the RIDE report action."""
        return "l10n_ec_sri.action_report_ride"

    def _l10n_ec_sri_ride_name(self):
        """What the name of the RIDE PDF carries after ``RIDE-``."""
        self.ensure_one()
        return self.l10n_latam_document_number

    def _l10n_ec_sri_email_template(self):
        """The mail template of the authorized-document email."""
        self.ensure_one()
        # The field is empty on companies created before the module was installed: its
        # default ran before the template was loaded.
        return self.company_id.sudo().l10n_ec_sri_email_template_id or self.env.ref(
            "l10n_ec_sri.mail_template_authorized", raise_if_not_found=False
        )

    def _get_alerts(self):
        alerts = super()._get_alerts()
        if (
            self.state == "draft"
            and self._l10n_ec_sri_applies()
            and not self.company_id.sudo().l10n_ec_sri_provider_ruc
        ):
            alerts["l10n_ec_sri_provider_ruc"] = {
                "level": "warning",
                "message": self.env._(
                    "The company has no Provider RUC: this document will be issued "
                    "without the RUC of the software provider. An SRI manager can set "
                    "it in Settings, Ecuador SRI section."
                ),
            }
        return alerts

    # --- posting -------------------------------------------------------------------

    def _l10n_ec_check_dedicated_journal(self):
        """An SRI withholding journal only takes withholdings (it shares the series)."""
        for move in self:
            if (
                move.journal_id._l10n_ec_is_withhold_journal()
                and not move.l10n_ec_withhold_origin_id
            ):
                raise UserError(
                    self.env._(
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
        electronic = self.filtered(
            lambda m: m.state != "posted" and m._l10n_ec_sri_applies()
        )
        for move in electronic:
            move._l10n_ec_sri_check_ready()
        for move in electronic.filtered("l10n_ec_withhold_origin_id"):
            move._l10n_ec_withhold_check()
        posted = super()._post(soft=soft)
        Document = self.env["l10n_ec.sri.document"]
        for move in posted & electronic:
            document = move.l10n_ec_sri_document_id
            if document:
                document.sudo()._refresh_after_repost()
            else:
                Document._create_for_move(move)
        posted.filtered("l10n_ec_withhold_origin_id")._l10n_ec_withhold_reconcile()
        return posted

    # --- withholdings --------------------------------------------------------------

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
                self.env._(
                    "The journal items of %s do not match its withheld taxes. "
                    "Cancel it and issue the withholding again from the bill.",
                    self.display_name,
                )
            )

    def _l10n_ec_withhold_check_row(self, row):
        """A row keeps the SRI code, percentage and amount of its tax."""
        kind, code = builder.retention_code(row.tax_id)
        rate = normalize_rate(row.rate)
        if (row.kind, row.code) != (kind, code):
            problem = self.env._("SRI code")
        elif rate != normalize_rate(abs(row.tax_id.amount)):
            problem = self.env._("percentage")
        elif row.base <= 0:
            problem = self.env._("base")
        elif builder.dec(row.amount) != withheld_amount(builder.dec(row.base), rate):
            problem = self.env._("amount")
        else:
            return
        raise UserError(
            self.env._(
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
            "name": self.env._("Withholding (retención)"),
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
            "name": self.env._("Withholdings"),
            "res_model": "account.move",
        }
        if len(withholds) == 1:
            action.update(view_mode="form", res_id=withholds.id)
        else:
            action.update(view_mode="list,form", domain=[("id", "in", withholds.ids)])
        return action

    def _l10n_ec_check_no_active_withholding(self):
        """A bill keeps its withholding: the payable they settled would be orphaned."""
        for move in self:
            active = move.l10n_ec_withhold_ids.filtered(lambda m: m.state != "cancel")
            if active:
                raise UserError(
                    self.env._(
                        "%(bill)s has the withholding %(withholding)s. Cancel the "
                        "withholding first, then reset or cancel the bill.",
                        bill=move.display_name,
                        withholding=", ".join(active.mapped("display_name")),
                    )
                )

    def button_draft(self):
        self._l10n_ec_check_no_active_withholding()
        self._l10n_ec_sri_check_editable()
        result = super().button_draft()
        self._l10n_ec_withhold_unreconcile()
        return result

    def button_cancel(self):
        self._l10n_ec_check_no_active_withholding()
        self._l10n_ec_sri_check_editable()
        result = super().button_cancel()
        self._l10n_ec_withhold_unreconcile()
        return result

    def _l10n_ec_sri_check_editable(self):
        for move in self:
            state = move.l10n_ec_sri_document_id.state
            if state == "authorized":
                raise UserError(
                    self.env._(
                        "%s is authorized by the SRI and cannot be reset or cancelled. "
                        "Void it in the SRI portal and record it with Mark as voided in "
                        "SRI, or issue a credit note to reverse it.",
                        move.name,
                    )
                )
            if state in IN_FLIGHT:
                raise UserError(
                    self.env._(
                        "%s was already sent to the SRI. Wait for the answer (use Check "
                        "authorization) before changing it.",
                        move.name,
                    )
                )

    # --- buttons -------------------------------------------------------------------

    def _l10n_ec_sri_document(self):
        self.ensure_one()
        if not self.l10n_ec_sri_document_id:
            raise UserError(self.env._("This document has no SRI record."))
        return self.l10n_ec_sri_document_id.sudo()

    def action_l10n_ec_sri_send(self):
        for move in self:
            move._l10n_ec_sri_document().action_send()

    def action_l10n_ec_sri_check_authorization(self):
        for move in self:
            move._l10n_ec_sri_document().action_check_authorization()

    def action_l10n_ec_sri_retry(self):
        for move in self:
            move._l10n_ec_sri_document().action_retry()

    def action_l10n_ec_sri_mark_voided(self):
        self.ensure_one()
        return self._l10n_ec_sri_document().action_open_void_wizard()

    def action_l10n_ec_sri_regenerate_ride(self):
        self.ensure_one()
        return self._l10n_ec_sri_document().action_regenerate_ride()

    def action_l10n_ec_sri_download_xml(self):
        self.ensure_one()
        document = self._l10n_ec_sri_document()
        attachment = document.authorized_attachment_id or document.signed_attachment_id
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % attachment.id,
            "target": "self",
        }

    # --- error banner --------------------------------------------------------------

    def _l10n_ec_sri_error_html(self, document):
        return document._error_html()

    @api.depends(
        "l10n_ec_sri_document_id.state",
        "l10n_ec_sri_document_id.answer_batch",
        "l10n_ec_sri_document_id.sri_message_ids",
    )
    def _compute_l10n_ec_sri_error_help(self):
        for move in self:
            document = move.l10n_ec_sri_document_id.sudo()
            if document and document.state in ("rejected", "not_authorized", "pending"):
                move.l10n_ec_sri_error_help = move._l10n_ec_sri_error_html(document)
            else:
                move.l10n_ec_sri_error_help = False

    # --- RIDE ----------------------------------------------------------------------

    def _l10n_ec_sri_ride_values(self):
        """Values printed by the RIDE: read from the signed XML, never from the live
        records, so the PDF always says what the SRI authorized."""
        self.ensure_one()
        return self._l10n_ec_sri_document()._ride_values()

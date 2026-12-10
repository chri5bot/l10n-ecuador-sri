from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .mapping import core_reimbursement, money

SUPPLIER_ID_TYPES = [
    ("04", "RUC"),
    ("05", "Cédula"),
    ("06", "Passport"),
    ("08", "Foreign ID"),
]
SUPPLIER_TYPES = [("01", "Individual (persona natural)"), ("02", "Company (sociedad)")]
# Tipo de comprobante of the ATS catalogue that a reimbursed supplier document can be.
DOCUMENT_TYPES = [
    ("01", "Invoice (factura)"),
    ("02", "Sales note (nota de venta RISE)"),
    ("03", "Purchase settlement (liquidación de compra)"),
    ("11", "Tickets (pasajes)"),
    ("12", "Document issued by a financial institution"),
    ("19", "Payment of fees or contributions"),
    ("20", "Public service document"),
    ("21", "Air waybill (carta de porte aéreo)"),
]


class _DraftOnly(models.AbstractModel):
    """Rows that can only change while their invoice is in draft.

    The guard reads the invoices with sudo, so each override checks the model access
    first: a user without rights must get the AccessError, not an answer that tells
    whether a given invoice is in draft.
    """

    _name = "l10n_ec.sri.draft.only"
    _description = "Rows editable only on a draft invoice"

    @api.model
    def _check_moves_are_draft(self, moves):
        issued = moves.sudo().filtered(lambda move: move.state != "draft")
        if issued:
            raise UserError(
                _(
                    "The reimbursements of %s can only be changed while it is in "
                    "draft.",
                    ", ".join(issued.mapped("display_name")),
                )
            )

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access_rights("create")
        self._check_moves_are_draft(self._moves_of(vals_list))
        return super().create(vals_list)

    def write(self, vals):
        self.check_access_rights("write")
        moves = self._current_moves() | self._moves_of([vals])
        self._check_moves_are_draft(moves)
        return super().write(vals)

    def unlink(self):
        self.check_access_rights("unlink")
        self._check_moves_are_draft(self._current_moves())
        return super().unlink()


class SriReimbursement(models.Model):
    """A supplier document the company paid on behalf of its customer.

    It becomes one ``reembolsoDetalle`` of the factura (or liquidación de compra), whose
    ``codDocReembolso`` is then 41. Rows can only change while the invoice is in draft.
    """

    _name = "l10n_ec.sri.reimbursement"
    _inherit = ["l10n_ec.sri.draft.only"]
    _description = "SRI Reimbursed Document"
    _order = "move_id, sequence, id"

    move_id = fields.Many2one(
        "account.move", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        related="move_id.company_id", store=True, index=True, readonly=True
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    sequence = fields.Integer(default=10)
    supplier_id_type = fields.Selection(
        SUPPLIER_ID_TYPES, string="Supplier ID Type", required=True, default="04"
    )
    supplier_identification = fields.Char(
        string="Supplier ID", size=20, required=True, copy=False
    )
    supplier_type = fields.Selection(SUPPLIER_TYPES, required=True, default="02")
    country_code = fields.Char(
        string="Payment Country",
        size=3,
        default="593",
        help="Country code of the payment to the supplier (ficha técnica table 25). 593 is Ecuador.",
    )
    document_type = fields.Selection(DOCUMENT_TYPES, required=True, default="01")
    establishment = fields.Char(size=3, required=True)
    emission_point = fields.Char(size=3, required=True)
    sequential = fields.Char(size=9, required=True, help="Nine digits, e.g. 000000008.")
    issue_date = fields.Date(required=True)
    authorization_number = fields.Char(
        string="Authorization No.",
        size=49,
        required=True,
        help="Authorization number of the supplier's document (10 to 49 digits).",
    )
    tax_ids = fields.One2many(
        "l10n_ec.sri.reimbursement.tax", "reimbursement_id", string="Taxes", copy=True
    )
    taxable_base = fields.Monetary(
        string="Base",
        currency_field="currency_id",
        compute="_compute_totals",
        store=True,
    )
    tax_amount = fields.Monetary(
        string="Tax",
        currency_field="currency_id",
        compute="_compute_totals",
        store=True,
    )

    @api.depends("tax_ids.base", "tax_ids.amount")
    def _compute_totals(self):
        for record in self:
            record.taxable_base = sum(record.tax_ids.mapped("base"))
            record.tax_amount = sum(record.tax_ids.mapped("amount"))

    @api.constrains(
        "supplier_id_type",
        "supplier_identification",
        "supplier_type",
        "country_code",
        "document_type",
        "establishment",
        "emission_point",
        "sequential",
        "issue_date",
        "authorization_number",
        "tax_ids",
    )
    def _check_sri_rules(self):
        """The core owns the format rules: refuse a row it would reject."""
        for record in self:
            core_reimbursement(record)

    def _moves_of(self, vals_list):
        return self.env["account.move"].browse(
            [vals["move_id"] for vals in vals_list if vals.get("move_id")]
        )

    def _current_moves(self):
        return self.move_id


class SriReimbursementTax(models.Model):
    """One tax row of a reimbursed document (detalleImpuesto)."""

    _name = "l10n_ec.sri.reimbursement.tax"
    _inherit = ["l10n_ec.sri.draft.only"]
    _description = "SRI Reimbursed Document Tax"
    _order = "reimbursement_id, id"

    reimbursement_id = fields.Many2one(
        "l10n_ec.sri.reimbursement", required=True, ondelete="cascade", index=True
    )
    move_id = fields.Many2one(
        related="reimbursement_id.move_id", store=True, index=True, readonly=True
    )
    company_id = fields.Many2one(
        related="reimbursement_id.company_id", store=True, index=True, readonly=True
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    tax_id = fields.Many2one(
        "account.tax",
        string="Tax",
        required=True,
        domain="[('type_tax_use', '=', 'purchase')]",
    )
    base = fields.Monetary(currency_field="currency_id", required=True)
    amount = fields.Monetary(
        string="Tax Amount",
        currency_field="currency_id",
        compute="_compute_amount",
        store=True,
        readonly=False,
        help="Computed from the base and the tax; adjust it to match the supplier's "
        "document when it differs by a cent.",
    )

    @api.depends("base", "tax_id")
    def _compute_amount(self):
        for row in self:
            tax = row.tax_id
            if tax and tax.amount_type == "percent":
                row.amount = float(money(row.base * tax.amount / 100.0))
            else:
                row.amount = 0.0

    @api.constrains("tax_id", "base", "amount", "reimbursement_id")
    def _check_sri_rules(self):
        for reimbursement in self.reimbursement_id:
            core_reimbursement(reimbursement)

    def _moves_of(self, vals_list):
        reimbursements = self.env["l10n_ec.sri.reimbursement"].browse(
            [v["reimbursement_id"] for v in vals_list if v.get("reimbursement_id")]
        )
        return reimbursements.move_id

    def _current_moves(self):
        return self.move_id

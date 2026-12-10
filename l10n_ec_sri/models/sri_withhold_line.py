from odoo import _, api, fields, models
from odoo.exceptions import UserError
from sri_ec.catalogs import RetentionTax
from sri_ec.documents import normalize_rate, withheld_amount

from .mapping import money

KINDS = [
    (RetentionTax.RENTA.value, "Income tax (renta)"),
    (RetentionTax.IVA.value, "VAT (IVA)"),
]


class SriWithholdLine(models.Model):
    """One row of a comprobante de retención (retención in the XML).

    The row freezes the SRI data (code and percentage) when the withholding is issued,
    so later edits of the tax never change what was sent to the SRI. Rows can only be
    created, changed or deleted while their withholding entry is in draft; billers
    only read them (the wizard creates them).
    """

    _name = "l10n_ec.sri.withhold.line"
    _description = "SRI Withholding Line"
    _order = "move_id, sequence, id"

    move_id = fields.Many2one(
        "account.move", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        related="move_id.company_id", store=True, index=True, readonly=True
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    sequence = fields.Integer(default=10)
    tax_id = fields.Many2one("account.tax", string="Tax", required=True)
    kind = fields.Selection(KINDS, string="Withheld Tax", required=True)
    code = fields.Char(
        string="SRI Code", size=5, required=True, help="codigoRetencion (Table 20)."
    )
    base = fields.Monetary(currency_field="currency_id")
    rate = fields.Float(string="Percentage", digits=(5, 2))
    amount = fields.Monetary(
        string="Withheld",
        currency_field="currency_id",
        compute="_compute_amount",
        store=True,
    )

    @api.depends("base", "rate")
    def _compute_amount(self):
        for line in self:
            line.amount = float(
                withheld_amount(money(line.base), normalize_rate(line.rate))
            )

    # --- draft-only guard --------------------------------------------------------

    @api.model
    def _check_moves_are_draft(self, moves):
        issued = moves.sudo().filtered(lambda move: move.state != "draft")
        if issued:
            raise UserError(
                _(
                    "The withheld taxes of %s can only be changed while it is in "
                    "draft.",
                    ", ".join(issued.mapped("display_name")),
                )
            )

    # The draft guard reads the moves with sudo, so each override checks the model
    # access itself first: a user without rights must get the AccessError, not an
    # answer that tells whether a given move is in draft.
    @api.model_create_multi
    def create(self, vals_list):
        self.check_access_rights("create")
        moves = self.env["account.move"].browse(
            [vals["move_id"] for vals in vals_list if vals.get("move_id")]
        )
        self._check_moves_are_draft(moves)
        return super().create(vals_list)

    def write(self, vals):
        self.check_access_rights("write")
        moves = self.move_id
        if vals.get("move_id"):
            moves |= self.env["account.move"].browse(vals["move_id"])
        self._check_moves_are_draft(moves)
        return super().write(vals)

    def unlink(self):
        self.check_access_rights("unlink")
        self._check_moves_are_draft(self.move_id)
        return super().unlink()

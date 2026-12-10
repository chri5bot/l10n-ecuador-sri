from odoo import fields, models


class SriVoidWizard(models.TransientModel):
    _name = "l10n_ec.sri.void.wizard"
    _description = "Mark an SRI Document as Voided"

    document_id = fields.Many2one(
        "l10n_ec.sri.document", string="SRI Document", required=True, readonly=True
    )
    voided_date = fields.Date(
        string="Voided On",
        required=True,
        default=fields.Date.context_today,
        help="Date the document was voided in the SRI portal.",
    )
    reference = fields.Char(
        string="Reference or Reason",
        help="Optional: the reason, or any reference the SRI portal gave you.",
    )

    def action_confirm(self):
        self.ensure_one()
        self.document_id.mark_voided(self.voided_date, self.reference)
        return {"type": "ir.actions.act_window_close"}

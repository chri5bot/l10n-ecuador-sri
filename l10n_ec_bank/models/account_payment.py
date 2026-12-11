from odoo import fields, models


class AccountPayment(models.Model):
    _inherit = "account.payment"

    l10n_ec_bank_export_date = fields.Date(
        string="Bank file exported on", readonly=True, copy=False
    )
    l10n_ec_bank_attachment_id = fields.Many2one(
        "ir.attachment",
        string="Bank payment file",
        readonly=True,
        copy=False,
        ondelete="set null",
    )

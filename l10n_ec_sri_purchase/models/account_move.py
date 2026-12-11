from odoo import fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    l10n_ec_sri_received_id = fields.Many2one(
        "l10n_ec.sri.received.document",
        string="Received Voucher",
        copy=False,
        readonly=True,
        index="btree_not_null",
        ondelete="set null",
    )
    l10n_ec_sri_received_mismatch = fields.Boolean(
        string="Differs from the Voucher", copy=False, readonly=True
    )

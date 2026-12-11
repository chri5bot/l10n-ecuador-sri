from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    l10n_ec_sri_purchase_online_check = fields.Boolean(
        related="company_id.l10n_ec_sri_purchase_online_check", readonly=False
    )
    l10n_ec_sri_purchase_expense_account_id = fields.Many2one(
        related="company_id.l10n_ec_sri_purchase_expense_account_id", readonly=False
    )
    l10n_ec_sri_purchase_support_code = fields.Selection(
        related="company_id.l10n_ec_sri_purchase_support_code", readonly=False
    )

from odoo import fields, models


class ResPartnerBank(models.Model):
    _inherit = "res.partner.bank"

    l10n_ec_account_type = fields.Selection(
        [("savings", "Savings"), ("checking", "Checking")],
        string="Account type",
        help="Required to pay this account through a bank payment file.",
    )

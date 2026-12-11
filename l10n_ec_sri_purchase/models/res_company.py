from odoo import fields, models
from odoo.addons.l10n_ec_sri.models.account_move import SUPPORT_CODES
from sri_ec.catalogs import DEFAULT_SUPPORT_CODE


class ResCompany(models.Model):
    _inherit = "res.company"

    l10n_ec_sri_purchase_online_check = fields.Boolean(
        string="Check Received Vouchers at the SRI",
        default=True,
        help="Query the SRI for the access key of every imported XML to discard "
        "vouchers that are not authorized or were voided. Disable it only when the "
        "SRI is unreachable.",
    )
    l10n_ec_sri_purchase_expense_account_id = fields.Many2one(
        "account.account",
        string="Default Expense Account",
        check_company=True,
        domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]",
        help="Account of the bill lines whose product is unknown. Leave empty to use "
        "the default account of the purchase journal.",
    )
    l10n_ec_sri_purchase_support_code = fields.Selection(
        SUPPORT_CODES,
        string="Default Support Type (SRI)",
        default=DEFAULT_SUPPORT_CODE,
        required=True,
        help="codSustento set on the imported bills (ATS table 5). Editable on each bill.",
    )

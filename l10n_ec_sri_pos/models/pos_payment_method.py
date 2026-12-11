from odoo import api, fields, models


class PosPaymentMethod(models.Model):
    _inherit = "pos.payment.method"

    l10n_ec_sri_payment_id = fields.Many2one(
        "l10n_ec.sri.payment",
        string="Payment Method (SRI)",
        compute="_compute_l10n_ec_sri_payment_id",
        store=True,
        readonly=False,
        help="The forma de pago the SRI invoice states when this method pays the "
        "largest part of an order. Cash methods default to 01, no use of the "
        "financial system.",
    )

    @api.depends("is_cash_count")
    def _compute_l10n_ec_sri_payment_id(self):
        no_financial_system = self.env["l10n_ec.sri.payment"].search(
            [("code", "=", "01")], limit=1
        )
        for method in self:
            if method.is_cash_count and not method.l10n_ec_sri_payment_id:
                method.l10n_ec_sri_payment_id = no_financial_system
            else:
                method.l10n_ec_sri_payment_id = method.l10n_ec_sri_payment_id

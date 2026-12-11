from odoo import fields, models


class ResBank(models.Model):
    _inherit = "res.bank"

    l10n_ec_ifi_code = fields.Char(
        string="Financial institution code",
        help="Code of the bank in Ecuadorian bank payment files.",
    )
    l10n_ec_payment_format = fields.Selection(
        [
            ("pichincha", "Banco Pichincha"),
            ("internacional", "Banco Internacional"),
            ("bgr", "Banco General Rumiñahui"),
        ],
        string="Payment file format",
        help="Set only on the bank that issues the payments: the format of its file.",
    )

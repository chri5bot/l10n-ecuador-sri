from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    l10n_ec_sri_dispatch_email_template_id = fields.Many2one(
        "mail.template",
        string="Authorized Dispatch Guide Email",
        domain="[('model', '=', 'stock.picking')]",
        default=lambda self: self.env.ref(
            "l10n_ec_sri_stock.mail_template_dispatch_authorized",
            raise_if_not_found=False,
        ),
    )

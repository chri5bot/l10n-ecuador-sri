from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    l10n_ec_sri_related_party = fields.Boolean(
        string="Related Party (SRI)",
        help="Printed as <parteRel> in the withholdings (retenciones) issued to this "
        "supplier.",
        copy=False,
    )

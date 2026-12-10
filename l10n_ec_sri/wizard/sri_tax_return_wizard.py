from odoo import api, fields, models

from ..models.sri_tax_return import FORM_CHOICES, MONTHS


class SriTaxReturnWizard(models.TransientModel):
    """Calculate the form 104 or 103 of one company and month."""

    _name = "l10n_ec.sri.tax.return.wizard"
    _description = "Calculate an SRI Tax Form"

    form = fields.Selection(FORM_CHOICES, required=True, default="104")
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        domain="[('partner_id.country_id.code', '=', 'EC')]",
    )
    year = fields.Char(required=True, default=lambda s: s._default_period()[0])
    month = fields.Selection(
        MONTHS, required=True, default=lambda s: s._default_period()[1]
    )

    @api.model
    def _default_period(self):
        return self.env["l10n_ec.sri.tax.return"]._default_period()

    def action_compute(self):
        """Create (or find) the return of the period, calculate it and open it."""
        self.ensure_one()
        returns = self.env["l10n_ec.sri.tax.return"]
        returns._check_wizard_access(self.company_id)
        ret = returns.search(
            [
                ("company_id", "=", self.company_id.id),
                ("form", "=", self.form),
                ("year", "=", self.year.strip()),
                ("month", "=", self.month),
            ]
        ) or returns.create(
            {
                "company_id": self.company_id.id,
                "form": self.form,
                "year": self.year.strip(),
                "month": self.month,
            }
        )
        ret.action_compute()
        return {
            "type": "ir.actions.act_window",
            "res_model": returns._name,
            "res_id": ret.id,
            "view_mode": "form",
        }

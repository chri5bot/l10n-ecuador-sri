from odoo import fields, models
from odoo.exceptions import UserError


class L10nEcPayrollParameterCopy(models.TransientModel):
    _name = "l10n_ec.payroll.parameter.copy"
    _description = "Copy Ecuador payroll parameters to another company or year"

    source_id = fields.Many2one(
        "l10n_ec.payroll.parameter",
        required=True,
        default=lambda self: self.env.context.get("active_id"),
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        domain="[('id', 'in', allowed_company_ids)]",
    )
    year = fields.Integer(required=True, default=lambda self: self._default_year())

    def _default_year(self):
        active_id = self.env.context.get("active_id")
        return (
            self.env["l10n_ec.payroll.parameter"].browse(active_id).year
            if active_id
            else 0
        )

    def action_copy(self):
        self.ensure_one()
        if (
            self.company_id not in self.env.companies
            or self.source_id.company_id not in self.env.companies
        ):
            raise UserError(
                self.env._(
                    "You can only copy parameters between companies you are allowed to use."
                )
            )
        # The core (PayrollParameters) refuses earlier years: never save an unusable copy.
        if self.year < 2020:
            raise UserError(self.env._("Year must be 2020 or later."))
        Parameter = self.env["l10n_ec.payroll.parameter"]
        if Parameter.search_count(
            [("year", "=", self.year), ("company_id", "=", self.company_id.id)]
        ):
            raise UserError(
                self.env._(
                    "Payroll parameters for %(year)s and %(company)s already exist.",
                    year=self.year,
                    company=self.company_id.display_name,
                )
            )
        # A copy is unchecked by definition: someone must confirm it for its company and year.
        copied = self.source_id.copy(
            {"company_id": self.company_id.id, "year": self.year, "to_verify": True}
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": copied._name,
            "res_id": copied.id,
            "view_mode": "form",
            "target": "current",
        }

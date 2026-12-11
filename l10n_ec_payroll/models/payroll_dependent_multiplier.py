from odoo import fields, models


class L10nEcPayrollDependentMultiplier(models.Model):
    _name = "l10n_ec.payroll.dependent.multiplier"
    _description = "Personal expense limit multiplier by number of dependents"
    _order = "dependents, id"

    parameter_id = fields.Many2one(
        "l10n_ec.payroll.parameter",
        required=True,
        ondelete="cascade",
        index=True,
    )
    dependents = fields.Integer(
        string="Dependents (from)",
        required=True,
        help="Number of family dependents; use 5 for five or more.",
    )
    multiplier = fields.Float(
        string="Basic basket multiplier",
        digits=(16, 2),
        required=True,
    )

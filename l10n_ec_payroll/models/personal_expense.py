from odoo import api, fields, models
from odoo.exceptions import ValidationError


class L10nEcPayrollPersonalExpense(models.Model):
    _name = "l10n_ec.payroll.personal.expense"
    _description = "Projected personal expenses (Formulario de gastos personales)"
    _order = "year desc, employee_id"

    employee_id = fields.Many2one(
        "hr.employee",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        related="employee_id.company_id",
        store=True,
        index=True,
    )
    year = fields.Integer(required=True, index=True)
    projected_amount = fields.Float(
        string="Projected annual expenses (USD)",
        digits=(16, 2),
        required=True,
        help="Total used for the monthly income tax withholding. "
        "The RDEP and Form 107 report the category amounts below.",
    )
    housing = fields.Float(
        digits=(16, 2),
        help="RDEP deducVivienda / Form 107 box 361.",
    )
    tourism = fields.Float(
        digits=(16, 2),
        help="RDEP deduccionTurismo / Form 107 box 362.",
    )
    health = fields.Float(
        digits=(16, 2),
        help="RDEP deducSalud / Form 107 box 363.",
    )
    education_art_culture = fields.Float(
        string="Education, art and culture",
        digits=(16, 2),
        help="RDEP deducEducartcult / Form 107 box 365.",
    )
    food = fields.Float(
        digits=(16, 2),
        help="RDEP deducAliement / Form 107 box 367.",
    )
    clothing = fields.Float(
        digits=(16, 2),
        help="RDEP deducVestim / Form 107 box 369.",
    )
    dependents = fields.Integer(
        string="Family dependents",
        default=0,
    )
    catastrophic = fields.Boolean(
        string="Catastrophic / rare / orphan disease",
        help="Contributor or a dependent has a catastrophic, rare or orphan disease.",
    )

    _employee_year_unique = models.Constraint(
        "UNIQUE(employee_id, year)",
        "Only one personal expense projection per employee and year.",
    )

    @api.constrains("year")
    def _check_year(self):
        for record in self:
            if record.year < 2020:
                raise ValidationError(self.env._("Year must be 2020 or later."))

    @api.constrains("dependents", "projected_amount")
    def _check_non_negative(self):
        for record in self:
            if record.dependents < 0:
                raise ValidationError(self.env._("Dependents must not be negative."))
            if record.projected_amount < 0:
                raise ValidationError(
                    self.env._("Projected amount must not be negative.")
                )

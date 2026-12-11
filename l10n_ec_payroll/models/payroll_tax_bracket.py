from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .payroll_parameter import DEFER_BRACKET_CONTIGUITY_CTX


class L10nEcPayrollTaxBracket(models.Model):
    _name = "l10n_ec.payroll.tax.bracket"
    _description = "Ecuador income tax bracket (annual)"
    _order = "lower, id"

    parameter_id = fields.Many2one(
        "l10n_ec.payroll.parameter",
        required=True,
        ondelete="cascade",
    )
    lower = fields.Float(
        string="Lower bound (USD/year)",
        required=True,
        digits=(16, 2),
    )
    upper = fields.Float(
        string="Upper bound (USD/year)",
        digits=(16, 2),
        help="Leave empty on the last bracket (no upper limit).",
    )
    base_tax = fields.Float(
        string="Base tax (USD)",
        required=True,
        digits=(16, 2),
        default=0.0,
    )
    rate = fields.Float(
        string="Marginal rate",
        required=True,
        digits=(16, 6),
        help="Decimal fraction (e.g. 0.05 for 5%).",
    )

    @api.constrains("lower", "upper", "rate")
    def _check_bracket_fields(self):
        for bracket in self:
            if bracket.rate < 0 or bracket.rate > 1:
                raise ValidationError(
                    self.env._("Bracket marginal rate must be between 0 and 1.")
                )
            if bracket.upper and bracket.upper <= bracket.lower:
                raise ValidationError(
                    self.env._(
                        "Bracket upper bound must be greater than the lower bound."
                    )
                )

    def _check_brackets_after_save_unless_deferred(self):
        if self.env.context.get(DEFER_BRACKET_CONTIGUITY_CTX):
            return
        self.parameter_id._check_brackets_after_save()

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._check_brackets_after_save_unless_deferred()
        return records

    def write(self, vals):
        res = super().write(vals)
        self._check_brackets_after_save_unless_deferred()
        return res

    def unlink(self):
        parameters = self.parameter_id
        res = super().unlink()
        if not self.env.context.get(DEFER_BRACKET_CONTIGUITY_CTX):
            parameters.filtered("bracket_ids")._check_brackets_after_save()
        return res

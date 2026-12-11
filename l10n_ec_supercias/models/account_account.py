from odoo import api, fields, models
from odoo.exceptions import ValidationError
from sri_ec.supercias.crosswalk import default_code
from sri_ec.supercias.plan import Statement, has_code


class AccountAccount(models.Model):
    _inherit = "account.account"

    l10n_ec_supercias_code = fields.Char(
        string="Supercias code",
        help="Row of the Supercias 2023 plan (ESF or ERI) this account reports to. "
        "Leave it empty to use the default code.",
    )
    l10n_ec_supercias_code_default = fields.Char(
        string="Default Supercias code",
        compute="_compute_l10n_ec_supercias_code_default",
        help="The Supercias 2023 code of this account in the Ecuadorian chart, or of "
        "its longest mapped prefix.",
    )

    @api.depends("code")
    @api.depends_context("company")
    def _compute_l10n_ec_supercias_code_default(self):
        for account in self:
            account.l10n_ec_supercias_code_default = default_code(account.code) or False

    @api.constrains("l10n_ec_supercias_code")
    def _check_l10n_ec_supercias_code(self):
        for account in self:
            code = (account.l10n_ec_supercias_code or "").strip()
            if code and not (
                has_code(Statement.ESF, code) or has_code(Statement.ERI, code)
            ):
                raise ValidationError(
                    self.env._(
                        "%(code)s is not a code of the Supercias 2023 plan (ESF or "
                        "ERI).",
                        code=code,
                    )
                )

    def _l10n_ec_supercias_effective_code(self):
        """The typed Supercias code, else the default one; ``None`` without either."""
        self.ensure_one()
        typed = (self.l10n_ec_supercias_code or "").strip()
        return typed or self.l10n_ec_supercias_code_default or None

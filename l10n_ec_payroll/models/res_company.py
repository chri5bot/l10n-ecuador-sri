from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    l10n_ec_payroll_journal_id = fields.Many2one(
        "account.journal",
        string="Payroll journal",
        domain="[('type', '=', 'general')]",
    )
    l10n_ec_payroll_rounding_account_id = fields.Many2one(
        "account.account",
        string="Payroll rounding account",
    )
    l10n_ec_iess_branch_code = fields.Char(
        string="IESS branch code",
        default="0001",
        size=4,
        help="Four-digit IESS sucursal code for batch uploads.",
    )
    l10n_ec_iess_employer_type_code = fields.Char(
        string="IESS employer type",
        default="2",
        size=1,
        help="One-digit código de tipo de empleador (IESS batch annex).",
    )
    l10n_ec_iess_work_relation_code = fields.Char(
        string="IESS work relation",
        default="06",
        size=2,
        help="Two-digit relación de trabajo code (IESS batch annex).",
    )
    l10n_ec_iess_social_insurance_code = fields.Selection(
        selection=[
            ("R", "General social security (Ley 21)"),
            ("M", "Mixed insurance"),
        ],
        string="IESS social insurance code",
        default="R",
    )
    l10n_ec_iess_payment_origin = fields.Selection(
        selection=[
            ("P", "Own funds"),
            ("E", "State budget"),
        ],
        string="IESS payment origin",
        default="P",
    )

    def _l10n_ec_ensure_payroll_journal(self):
        self.ensure_one()
        if self.l10n_ec_payroll_journal_id:
            return self.l10n_ec_payroll_journal_id
        journal = self.env["account.journal"].search(
            [
                ("company_id", "=", self.id),
                ("code", "=", "PAYEC"),
            ],
            limit=1,
        )
        if not journal:
            journal = self.env["account.journal"].create(
                {
                    "name": "Payroll",
                    "code": "PAYEC",
                    "type": "general",
                    "company_id": self.id,
                }
            )
        self.l10n_ec_payroll_journal_id = journal
        return journal

from odoo import fields, models

from ..tools.accounts import D14_SIERRA_PROVISION

# debit code, credit code. Absent codes are left for the user to set.
CHART_SUGGESTIONS = {
    "BASIC": ("52010101", "21070401"),
    "OT50": ("52010102", "21070401"),
    "OT100": ("52010102", "21070401"),
    "OTHER_TAX": ("52010101", "21070401"),
    "NON_TAX": ("52010101", "21070401"),
    "D13": ("52010301", "21070401"),
    "D14": ("52010302", "21070401"),
    "RF": ("52010202", "21070401"),
    "IESS_PER": ("21070401", "21070304"),
    "INC_TAX": ("21070401", "21070103"),
    "IESS_ER": ("52010201", "21070303"),
    "IECE": ("52010201", "21070306"),
    "SECAP": ("52010201", "21070306"),
    "D13_PROV": ("52010301", "2105010102"),
    "D14_PROV": ("52010302", D14_SIERRA_PROVISION),
    "RF_EMP": ("52010202", "21070305"),
    "VAC_PROV": ("52010303", "2105010101"),
    "PROFIT_10": ("210705", "21070401"),
    "PROFIT_5": ("210705", "21070401"),
    "PENDING_SAL": ("52010101", "21070401"),
    "D13_PROP": ("2105010102", "21070401"),
    "D14_PROP": (D14_SIERRA_PROVISION, "21070401"),
    "RF_PROP": ("52010202", "21070401"),
    "VAC_COMP": ("2105010101", "21070401"),
    "DESAHUCIO": ("52010305", "21070401"),
    "DISMISSAL": ("52010304", "21070401"),
}

ANNUAL_SUGGESTIONS = {
    "D13": ("2105010102", "21070401"),
    "D14": (D14_SIERRA_PROVISION, "21070401"),
}

# xmlid -> field -> (old suggested code, new code or None to clear)
# Applied only when that side still holds the old code.
SUGGESTION_REPLACEMENTS = {
    "l10n_ec_payroll.l10n_ec_salary_rule_ot50": {
        "l10n_ec_debit_account_id": ("52010101", "52010102"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_ot100": {
        "l10n_ec_debit_account_id": ("52010101", "52010102"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_inc_tax": {
        "l10n_ec_credit_account_id": ("21070301", "21070103"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_other_ded": {
        "l10n_ec_debit_account_id": ("21070401", None),
        "l10n_ec_credit_account_id": ("21070301", None),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_vac_prov": {
        "l10n_ec_debit_account_id": ("52010101", "52010303"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_iess_er": {
        "l10n_ec_debit_account_id": ("52010101", "52010201"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_iece": {
        "l10n_ec_debit_account_id": ("52010101", "52010201"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_secap": {
        "l10n_ec_debit_account_id": ("52010101", "52010201"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_rf": {
        "l10n_ec_debit_account_id": ("52010101", "52010202"),
        "l10n_ec_credit_account_id": ("21070305", "21070401"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_rf_emp": {
        "l10n_ec_debit_account_id": ("52010101", "52010202"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_profit_10": {
        "l10n_ec_debit_account_id": ("52010303", "210705"),
    },
    "l10n_ec_payroll.l10n_ec_salary_rule_profit_5": {
        "l10n_ec_debit_account_id": ("52010303", "210705"),
    },
}


class HrSalaryRule(models.Model):
    _inherit = "hr.salary.rule"

    l10n_ec_debit_account_id = fields.Many2one(
        "account.account",
        string="Payroll debit account",
        company_dependent=True,
    )
    l10n_ec_credit_account_id = fields.Many2one(
        "account.account",
        string="Payroll credit account",
        company_dependent=True,
    )

    def _l10n_ec_apply_suggestion_map(self, company, mapping):
        account_model = self.env["account.account"].with_company(company)
        for rule in self:
            codes = mapping.get(rule.code)
            if not codes:
                continue
            debit = account_model.search([("code", "=", codes[0])], limit=1)
            credit = account_model.search([("code", "=", codes[1])], limit=1)
            if not debit or not credit:
                continue
            rule_company = rule.with_company(company)
            if (
                rule_company.l10n_ec_debit_account_id
                or rule_company.l10n_ec_credit_account_id
            ):
                continue
            rule_company.write(
                {
                    "l10n_ec_debit_account_id": debit.id,
                    "l10n_ec_credit_account_id": credit.id,
                }
            )

    def _l10n_ec_suggest_accounts_from_chart(self, company):
        """Set debit/credit accounts from the Ecuador chart when codes exist."""
        self._l10n_ec_apply_suggestion_map(company, CHART_SUGGESTIONS)

    def _l10n_ec_suggest_annual_accounts_from_chart(self, company):
        """Annual décimo payment: debit provision liability, credit salaries payable."""
        self._l10n_ec_apply_suggestion_map(company, ANNUAL_SUGGESTIONS)

    @classmethod
    def l10n_ec_suggest_accounts_all_companies(cls, env):
        account_model = env["account.account"]
        structures = (
            (
                "l10n_ec_payroll.l10n_ec_payroll_structure_monthly",
                "_l10n_ec_suggest_accounts_from_chart",
            ),
            (
                "l10n_ec_payroll.l10n_ec_payroll_structure_d13",
                "_l10n_ec_suggest_annual_accounts_from_chart",
            ),
            (
                "l10n_ec_payroll.l10n_ec_payroll_structure_d14",
                "_l10n_ec_suggest_annual_accounts_from_chart",
            ),
            (
                "l10n_ec_payroll.l10n_ec_payroll_structure_profit",
                "_l10n_ec_suggest_accounts_from_chart",
            ),
            (
                "l10n_ec_payroll.l10n_ec_payroll_structure_settlement",
                "_l10n_ec_suggest_accounts_from_chart",
            ),
        )
        company_ids = account_model.search(
            [("company_ids", "!=", False)]
        ).company_ids.ids
        for company in env["res.company"].search([("id", "in", company_ids)]):
            if not account_model.search_count(
                [("company_ids", "in", company.id)], limit=1
            ):
                continue
            for xmlid, method_name in structures:
                structure = env.ref(xmlid, raise_if_not_found=False)
                if structure:
                    getattr(structure.rule_ids, method_name)(company)

    @classmethod
    def l10n_ec_migrate_suggested_accounts(cls, env):
        """Replace leftover default suggestions. Leave any other account alone."""
        account_model = env["account.account"]
        company_ids = account_model.search(
            [("company_ids", "!=", False)]
        ).company_ids.ids
        companies = env["res.company"].search([("id", "in", company_ids)])
        for company in companies:
            if not account_model.search_count(
                [("company_ids", "in", company.id)], limit=1
            ):
                continue
            accounts = {
                account.code: account
                for account in account_model.with_company(company).search([])
                if account.code
            }
            for xmlid, sides in SUGGESTION_REPLACEMENTS.items():
                rule = env.ref(xmlid, raise_if_not_found=False)
                if not rule:
                    continue
                rule_company = rule.with_company(company)
                vals = {}
                for field_name, (old_code, new_code) in sides.items():
                    current = rule_company[field_name]
                    if not current or current.code != old_code:
                        continue
                    if new_code is None:
                        vals[field_name] = False
                        continue
                    replacement = accounts.get(new_code)
                    if replacement:
                        vals[field_name] = replacement.id
                if vals:
                    rule_company.write(vals)
        cls._l10n_ec_suggest_empty_settlement_rules(env, companies)

    @classmethod
    def _l10n_ec_suggest_empty_settlement_rules(cls, env, companies):
        """Settlement rules shipped without suggestions. Fill only untouched ones."""
        settlement = env.ref(
            "l10n_ec_payroll.l10n_ec_payroll_structure_settlement",
            raise_if_not_found=False,
        )
        if not settlement:
            return
        account_model = env["account.account"]
        for company in companies:
            if not account_model.search_count(
                [("company_ids", "in", company.id)], limit=1
            ):
                continue
            empty = env["hr.salary.rule"]
            for rule in settlement.rule_ids:
                rule_company = rule.with_company(company)
                if (
                    rule_company.l10n_ec_debit_account_id
                    or rule_company.l10n_ec_credit_account_id
                ):
                    continue
                empty |= rule
            if empty:
                empty._l10n_ec_suggest_accounts_from_chart(company)

from datetime import date

from odoo.tests import TransactionCase, tagged

STRUCTURES = (
    "l10n_ec_payroll.l10n_ec_payroll_structure_monthly",
    "l10n_ec_payroll.l10n_ec_payroll_structure_d13",
    "l10n_ec_payroll.l10n_ec_payroll_structure_d14",
    "l10n_ec_payroll.l10n_ec_payroll_structure_profit",
    "l10n_ec_payroll.l10n_ec_payroll_structure_settlement",
)

MONTHLY = {
    "BASIC": ("52010101", "21070401"),
    "OT50": ("52010102", "21070401"),
    "OT100": ("52010102", "21070401"),
    "OTHER_TAX": ("52010101", "21070401"),
    "NON_TAX": ("52010101", "21070401"),
    "IESS_BASE": (False, False),
    "D13": ("52010301", "21070401"),
    "D13_PROV": ("52010301", "2105010102"),
    "D14": ("52010302", "21070401"),
    "D14_PROV": ("52010302", "2105010103"),
    "RF": ("52010202", "21070401"),
    "RF_EMP": ("52010202", "21070305"),
    "IESS_PER": ("21070401", "21070304"),
    "INC_TAX": ("21070401", "21070103"),
    "OTHER_DED": (False, False),
    "IESS_ER": ("52010201", "21070303"),
    "IECE": ("52010201", "21070306"),
    "SECAP": ("52010201", "21070306"),
    "VAC_PROV": ("52010303", "2105010101"),
    "NET": (False, False),
}

ANNUAL_D13 = {
    "D13": ("2105010102", "21070401"),
    "NET": (False, False),
}

ANNUAL_D14 = {
    "D14": ("2105010103", "21070401"),
    "NET": (False, False),
}

PROFIT = {
    "PROFIT_10": ("210705", "21070401"),
    "PROFIT_5": ("210705", "21070401"),
    "NET": (False, False),
}

SETTLEMENT = {
    "PENDING_SAL": ("52010101", "21070401"),
    "D13_PROP": ("2105010102", "21070401"),
    "D14_PROP": ("2105010103", "21070401"),
    "RF_PROP": ("52010202", "21070401"),
    "VAC_COMP": ("2105010101", "21070401"),
    "DESAHUCIO": ("52010305", "21070401"),
    "DISMISSAL": ("52010304", "21070401"),
    "IESS_PER": ("21070401", "21070304"),
    "INC_TAX": ("21070401", "21070103"),
    "ADVANCES": (False, False),
    "NET": (False, False),
}


@tagged("post_install", "-at_install")
class TestPayrollPolish(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Demo data installs the Ecuador chart on its own company. The default
        # company keeps generic_coa, whose codes are not the SRI chart.
        company = cls.env["res.company"].search(
            [("chart_template", "=", "ec")], limit=1
        )
        if not company:
            company = cls.env["res.company"].create(
                {
                    "name": "EC Payroll Test",
                    "country_id": cls.env.ref("base.ec").id,
                }
            )
            cls.env["account.chart.template"].try_loading(
                "ec", company, install_demo=False
            )
        cls.env = cls.env(
            context={**cls.env.context, "allowed_company_ids": [company.id]}
        )
        cls.company = cls.env.company
        cls.monthly = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        cls.d13 = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_d13")
        cls.d14 = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_d14")
        cls.profit = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_profit")
        cls.settlement = cls.env.ref(
            "l10n_ec_payroll.l10n_ec_payroll_structure_settlement"
        )
        cls.calendar = cls.company.resource_calendar_id
        cls._copy_parameters()
        cls._clear_and_suggest()

    @classmethod
    def _copy_parameters(cls):
        """Legal parameters ship on the main company. Payslips need them here."""
        Parameter = cls.env["l10n_ec.payroll.parameter"]
        if Parameter.search(
            [("year", "=", 2026), ("company_id", "=", cls.company.id)], limit=1
        ):
            return
        source = Parameter.search([("year", "=", 2026)], limit=1)
        if not source:
            raise AssertionError("2026 payroll parameters are not installed")
        # Brackets and multipliers are copy=True, so they come along.
        source.copy({"company_id": cls.company.id})

    @classmethod
    def _clear_and_suggest(cls):
        for xmlid in STRUCTURES:
            rules = cls.env.ref(xmlid).rule_ids
            rules.sudo().with_company(cls.company).write(
                {
                    "l10n_ec_debit_account_id": False,
                    "l10n_ec_credit_account_id": False,
                }
            )
        cls.env["hr.salary.rule"].l10n_ec_suggest_accounts_all_companies(cls.env)

    def _account(self, code):
        account = (
            self.env["account.account"]
            .sudo()
            .with_company(self.company)
            .search([("code", "=", code)], limit=1)
        )
        self.assertTrue(account, f"Missing chart account {code}")
        return account

    def _side(self, rule, field_name):
        account = rule.sudo().with_company(self.company)[field_name]
        return account.code if account else False

    def _assert_structure(self, structure, expected):
        for code, (debit, credit) in expected.items():
            rule = structure.rule_ids.filtered(lambda item, c=code: item.code == c)
            self.assertEqual(len(rule), 1, code)
            self.assertEqual(self._side(rule, "l10n_ec_debit_account_id"), debit, code)
            self.assertEqual(
                self._side(rule, "l10n_ec_credit_account_id"), credit, code
            )

    def test_suggested_accounts_match_ecuador_chart(self):
        self._assert_structure(self.monthly, MONTHLY)
        self._assert_structure(self.d13, ANNUAL_D13)
        self._assert_structure(self.d14, ANNUAL_D14)
        self._assert_structure(self.profit, PROFIT)
        self._assert_structure(self.settlement, SETTLEMENT)

    def _employee(self, name, region):
        employee = self.env["hr.employee"].create(
            {
                "name": name,
                "resource_calendar_id": self.calendar.id,
            }
        )
        employee.version_id.write(
            {
                "name": name,
                "wage": 800.0,
                "struct_id": self.monthly.id,
                "contract_date_start": date(2024, 1, 1),
                "l10n_ec_hire_date": date(2024, 1, 1),
                "l10n_ec_region": region,
                "l10n_ec_thirteenth_monthly": False,
                "l10n_ec_fourteenth_monthly": False,
                "l10n_ec_reserve_fund_monthly": False,
                "resource_calendar_id": self.calendar.id,
            }
        )
        return employee

    def _done_monthly(self, employee):
        payslip = self.env["hr.payslip"].create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.monthly.id,
                "date_from": date(2026, 3, 1),
                "date_to": date(2026, 3, 31),
            }
        )
        payslip.compute_sheet()
        provision = payslip.line_ids.filtered(lambda line: line.code == "D14_PROV")
        self.assertTrue(provision)
        self.assertGreater(abs(provision.total), 0)
        payslip.action_payslip_done()
        return payslip

    def test_costa_d14_provision_uses_costa_account(self):
        costa = self._done_monthly(self._employee("Costa Worker", "costa_galapagos"))
        sierra = self._done_monthly(self._employee("Sierra Worker", "sierra_amazonia"))
        costa_move = costa.l10n_ec_move_id
        sierra_move = sierra.l10n_ec_move_id
        self.assertTrue(
            costa_move.line_ids.filtered(
                lambda line: line.account_id.code == "2105010104"
            )
        )
        self.assertFalse(
            costa_move.line_ids.filtered(
                lambda line: line.account_id.code == "2105010103"
            )
        )
        self.assertTrue(
            sierra_move.line_ids.filtered(
                lambda line: line.account_id.code == "2105010103"
            )
        )
        rule = self.monthly.rule_ids.filtered(lambda item: item.code == "D14_PROV")
        self.assertEqual(
            self._side(rule, "l10n_ec_credit_account_id"),
            "2105010103",
        )

    def test_grouped_move_lines_use_account_or_rule_name(self):
        payslip = self._done_monthly(self._employee("Label Worker", "sierra_amazonia"))
        move = payslip.l10n_ec_move_id
        wages = self._account("52010101")
        payable = self._account("21070401")
        wage_lines = move.line_ids.filtered(lambda line: line.account_id == wages)
        payable_lines = move.line_ids.filtered(lambda line: line.account_id == payable)
        self.assertEqual(len(wage_lines), 1)
        self.assertEqual(wage_lines.name, "Basic salary")
        self.assertEqual(len(payable_lines), 1)
        self.assertEqual(payable_lines.name, payable.name)
        self.assertNotEqual(payable_lines.name, "Basic salary")

    def test_migration_replaces_old_suggestion_and_keeps_user_account(self):
        inc_tax = self.env.ref("l10n_ec_payroll.l10n_ec_salary_rule_inc_tax")
        overtime = self.env.ref("l10n_ec_payroll.l10n_ec_salary_rule_ot50")
        other = self.env.ref("l10n_ec_payroll.l10n_ec_salary_rule_other_ded")
        desahucio = self.env.ref(
            "l10n_ec_payroll.l10n_ec_salary_rule_settlement_desahucio"
        )
        old_loan = self._account("21070301")
        user_expense = self._account("52010408")
        user_advance = self._account("11020705")
        inc_tax.sudo().with_company(self.company).write(
            {"l10n_ec_credit_account_id": old_loan.id}
        )
        overtime.sudo().with_company(self.company).write(
            {"l10n_ec_debit_account_id": user_expense.id}
        )
        other.sudo().with_company(self.company).write(
            {
                "l10n_ec_debit_account_id": user_advance.id,
                "l10n_ec_credit_account_id": old_loan.id,
            }
        )
        desahucio.sudo().with_company(self.company).write(
            {
                "l10n_ec_debit_account_id": False,
                "l10n_ec_credit_account_id": False,
            }
        )
        self.env["hr.salary.rule"].l10n_ec_migrate_suggested_accounts(self.env)
        self.assertEqual(self._side(inc_tax, "l10n_ec_credit_account_id"), "21070103")
        self.assertEqual(self._side(overtime, "l10n_ec_debit_account_id"), "52010408")
        self.assertEqual(self._side(other, "l10n_ec_debit_account_id"), "11020705")
        self.assertFalse(self._side(other, "l10n_ec_credit_account_id"))
        self.assertEqual(self._side(desahucio, "l10n_ec_debit_account_id"), "52010305")
        self.assertEqual(self._side(desahucio, "l10n_ec_credit_account_id"), "21070401")

    def test_decimo_dates_and_year_widget(self):
        employee = self._employee("Visibility Worker", "sierra_amazonia")
        monthly = self.env["hr.payslip"].create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.monthly.id,
                "date_from": date(2026, 3, 1),
                "date_to": date(2026, 3, 31),
            }
        )
        annual = self.env["hr.payslip"].create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.d14.id,
                "date_from": date(2026, 3, 1),
                "date_to": date(2026, 3, 15),
                "l10n_ec_payment_year": 2026,
            }
        )
        self.assertFalse(monthly.l10n_ec_is_annual_decimo)
        self.assertTrue(annual.l10n_ec_is_annual_decimo)
        payslip_view = self.env.ref("l10n_ec_payroll.hr_payslip_view_form_l10n_ec")
        self.assertIn('invisible="not l10n_ec_is_annual_decimo"', payslip_view.arch)
        self.assertIn("'enable_formatting': false", payslip_view.arch)
        wizard_view = self.env.ref(
            "l10n_ec_payroll.l10n_ec_sri_annual_wizard_view_form"
        )
        self.assertIn("'enable_formatting': false", wizard_view.arch)

    def test_es_ec_wizard_title_and_rule_names(self):
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_payroll"], ["es_EC"], overwrite=True
        )
        # The importer writes translations with SQL. Rules already cached in
        # setUpClass would keep the English name.
        self.env.invalidate_all()
        action = self.env.ref("l10n_ec_payroll.l10n_ec_sri_annual_wizard_action")
        self.assertEqual(
            action.with_context(lang="es_EC").name,
            "Reportes anuales del SRI",
        )
        other = self.env.ref("l10n_ec_payroll.l10n_ec_salary_rule_other_tax")
        base = self.env.ref("l10n_ec_payroll.l10n_ec_salary_rule_iess_base")
        self.assertEqual(
            other.with_context(lang="es_EC").name,
            "Otros ingresos gravados",
        )
        self.assertEqual(
            base.with_context(lang="es_EC").name,
            "Base imponible IESS",
        )

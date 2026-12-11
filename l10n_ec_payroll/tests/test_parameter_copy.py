from datetime import date

from lxml import etree
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestParameterCopy(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Parameter = cls.env["l10n_ec.payroll.parameter"]
        cls.Wizard = cls.env["l10n_ec.payroll.parameter.copy"]
        cls.main = cls.env.ref("base.main_company")
        cls.second = cls.env["res.company"].create({"name": "Second EC company"})
        cls.source = cls.env.ref("l10n_ec_payroll.payroll_parameter_2026")

    def _copy(self, company, year):
        wizard = self.Wizard.with_context(active_id=self.source.id).create(
            {"company_id": company.id, "year": year}
        )
        action = wizard.action_copy()
        return self.Parameter.browse(action["res_id"])

    def test_copy_to_second_company_lets_it_run_payroll(self):
        with self.assertRaises(UserError):
            self.Parameter.get_for_year(2026, self.second)

        copied = self._copy(self.second, 2026)

        self.assertEqual(self.Parameter.get_for_year(2026, self.second), copied)
        self.assertEqual(copied.company_id, self.second)
        self.assertEqual(copied.sbu, self.source.sbu)
        self.assertEqual(copied.iess_personal_rate, self.source.iess_personal_rate)
        self.assertEqual(
            copied.source_url_income_tax, self.source.source_url_income_tax
        )
        self.assertEqual(
            copied.bracket_ids.mapped(lambda b: (b.lower, b.upper, b.base_tax, b.rate)),
            self.source.bracket_ids.mapped(
                lambda b: (b.lower, b.upper, b.base_tax, b.rate)
            ),
        )
        self.assertEqual(
            copied.dependent_multiplier_ids.mapped(
                lambda m: (m.dependents, m.multiplier)
            ),
            self.source.dependent_multiplier_ids.mapped(
                lambda m: (m.dependents, m.multiplier)
            ),
        )
        # The copy owns its lines: the source keeps its own.
        self.assertFalse(copied.bracket_ids & self.source.bracket_ids)
        self.assertTrue(copied.dependent_multiplier_ids)
        self.assertFalse(
            copied.dependent_multiplier_ids & self.source.dependent_multiplier_ids
        )
        self.assertEqual(self.Parameter.get_for_year(2026, self.main), self.source)

    def _march_payslip(self, company):
        env = self.env(
            context={**self.env.context, "allowed_company_ids": [company.id]}
        )
        structure = env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        calendar = company.resource_calendar_id
        employee = env["hr.employee"].create(
            {
                "name": f"Worker of {company.name}",
                "company_id": company.id,
                "resource_calendar_id": calendar.id,
            }
        )
        employee.version_id.write(
            {
                "name": "EC contract",
                "wage": 1200.0,
                "struct_id": structure.id,
                "contract_date_start": date(2024, 1, 1),
                "l10n_ec_hire_date": date(2024, 1, 1),
                "l10n_ec_fourteenth_monthly": True,
                "resource_calendar_id": calendar.id,
            }
        )
        return env["hr.payslip"].create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": structure.id,
                "date_from": date(2026, 3, 1),
                "date_to": date(2026, 3, 31),
            }
        )

    def _fourteenth(self, payslip):
        payslip.compute_sheet()
        return payslip.line_ids.filtered(lambda line: line.code == "D14").total

    def test_second_company_payslip_uses_its_own_copied_parameters(self):
        payslip = self._march_payslip(self.second)
        self.assertEqual(payslip.company_id, self.second)
        with self.assertRaisesRegex(UserError, "No Ecuador payroll parameters"):
            payslip.compute_sheet()

        copied = self._copy(self.second, 2026)
        # A made-up SBU tells the two companies apart: monthly D14 is SBU / 12.
        copied.sbu = 600.0

        self.assertAlmostEqual(self._fourteenth(payslip), 50.0, places=2)
        self.assertAlmostEqual(
            self._fourteenth(self._march_payslip(self.main)),
            self.source.sbu / 12,
            places=2,
        )

    def test_copy_to_new_year_is_marked_to_verify(self):
        self.source.to_verify = False
        copied = self._copy(self.main, 2098)

        self.assertEqual(copied.year, 2098)
        self.assertEqual(copied.company_id, self.main)
        self.assertTrue(copied.to_verify)
        self.assertEqual(copied.sbu, self.source.sbu)

    def test_copy_to_existing_year_and_company_is_refused(self):
        with self.assertRaisesRegex(UserError, "already exist"):
            self._copy(self.main, 2026)

    def test_copy_to_a_year_the_core_rejects_is_refused(self):
        count = self.Parameter.search_count([])
        with self.assertRaisesRegex(UserError, "2020 or later"):
            self._copy(self.second, 2019)
        self.assertEqual(self.Parameter.search_count([]), count)

    def test_wizard_defaults_to_the_source_year(self):
        wizard = self.Wizard.with_context(active_id=self.source.id).create(
            {"company_id": self.second.id}
        )
        self.assertEqual(wizard.year, 2026)
        self.assertEqual(wizard.source_id, self.source)

    def _manager(self):
        return new_test_user(
            self.env,
            login="payroll_copy_manager",
            groups="base.group_user,payroll.group_payroll_manager",
            company_id=self.main.id,
            company_ids=[(6, 0, [self.main.id])],
        )

    def _as_manager(self, source):
        user = self._manager()
        return self.Wizard.with_user(user).with_context(
            active_id=source.id, allowed_company_ids=[self.main.id]
        )

    def test_manager_cannot_copy_into_a_company_they_are_not_allowed_to_use(self):
        wizard = self._as_manager(self.source).create(
            {"company_id": self.second.id, "year": 2026}
        )
        with self.assertRaisesRegex(UserError, "companies you are allowed"):
            wizard.action_copy()

    def test_manager_cannot_copy_a_record_of_a_company_they_cannot_use(self):
        foreign = self.source.copy({"company_id": self.second.id, "year": 2097})
        wizard = self._as_manager(foreign).create(
            {"company_id": self.main.id, "year": 2096}
        )
        with self.assertRaisesRegex(UserError, "companies you are allowed"):
            wizard.action_copy()

    def test_manager_copies_within_their_company_to_a_new_year(self):
        copied = self.Parameter.browse(
            self._as_manager(self.source)
            .create({"company_id": self.main.id, "year": 2095})
            .action_copy()["res_id"]
        )
        self.assertEqual((copied.year, copied.company_id), (2095, self.main))

    def test_plain_payroll_user_gets_no_copy_button_and_no_wizard(self):
        user = new_test_user(
            self.env, login="payroll_copy_user", groups="payroll.group_payroll_user"
        )
        view = self.Parameter.with_user(user).get_view(view_type="form")
        arch = etree.fromstring(view["arch"])
        self.assertFalse(arch.xpath("//header/button[@type='action']"))
        with self.assertRaises(AccessError):
            self.Wizard.with_user(user).with_context(active_id=self.source.id).create(
                {"company_id": self.main.id, "year": 2094}
            )

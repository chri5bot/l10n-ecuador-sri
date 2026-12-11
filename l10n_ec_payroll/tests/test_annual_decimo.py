from datetime import date
from decimal import Decimal

from odoo.addons.l10n_ec_payroll.tools.annual_bonus import accrual_window
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestAnnualDecimo(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Payslip = cls.env["hr.payslip"]
        cls.monthly_struct = cls.env.ref(
            "l10n_ec_payroll.l10n_ec_payroll_structure_monthly"
        )
        cls.struct_d13 = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_d13")
        cls.struct_d14 = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_d14")
        cls.calendar = cls.env.company.resource_calendar_id
        cls.param = cls.env["l10n_ec.payroll.parameter"].get_for_year(
            2026, cls.env.company
        )
        cls._ensure_payroll_year(2025)

    @classmethod
    def _ensure_payroll_year(cls, year):
        Parameter = cls.env["l10n_ec.payroll.parameter"]
        existing = Parameter.search(
            [("year", "=", year), ("company_id", "=", cls.env.company.id)],
            limit=1,
        )
        if existing and existing.bracket_ids:
            return
        if existing:
            existing.unlink()
        base = Parameter.get_for_year(2026, cls.env.company)
        new_param = base.copy(
            {
                "year": year,
                "bracket_ids": False,
                "dependent_multiplier_ids": False,
            }
        )
        new_param.write(
            {
                "bracket_ids": [
                    (
                        0,
                        0,
                        {
                            "lower": b.lower,
                            "upper": b.upper,
                            "base_tax": b.base_tax,
                            "rate": b.rate,
                        },
                    )
                    for b in base.bracket_ids
                ],
                "dependent_multiplier_ids": [
                    (
                        0,
                        0,
                        {
                            "dependents": row.dependents,
                            "multiplier": row.multiplier,
                        },
                    )
                    for row in base.dependent_multiplier_ids
                ],
            }
        )

    def _line_total(self, payslip, code):
        line = payslip.line_ids.filtered(lambda ln: ln.code == code)
        self.assertEqual(len(line), 1, f"Missing payslip line {code}")
        return Decimal(str(line.total))

    def _create_employee(self, name, **contract_vals):
        employee = self.env["hr.employee"].create(
            {
                "name": name,
                "resource_calendar_id": self.calendar.id,
            }
        )
        defaults = {
            "name": f"{name} contract",
            "wage": 1200.0,
            "struct_id": self.monthly_struct.id,
            "contract_date_start": date(2024, 1, 1),
            "l10n_ec_hire_date": date(2024, 1, 1),
            "l10n_ec_thirteenth_monthly": False,
            "l10n_ec_fourteenth_monthly": False,
            "l10n_ec_reserve_fund_monthly": False,
            "resource_calendar_id": self.calendar.id,
        }
        defaults.update(contract_vals)
        employee.version_id.write(defaults)
        return employee

    def _monthly_payslip(self, employee, date_from, date_to, done=False):
        slip = self.Payslip.create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.monthly_struct.id,
                "date_from": date_from,
                "date_to": date_to,
            }
        )
        slip.compute_sheet()
        if done:
            slip.action_payslip_done()
        return slip

    def _twelve_months_iess_base(self, employee, year_start_month=12, year_start=2025):
        """Accrual Dec 2025–Nov 2026: create monthly slips with full wage."""
        months = []
        y, m = year_start, year_start_month
        for _ in range(12):
            if m == 12:
                date_from = date(y, m, 1)
                date_to = date(y, m, 31)
            else:
                date_from = date(y, m, 1)
                last = 28 if m == 2 else 30 if m in (4, 6, 9, 11) else 31
                date_to = date(y, m, last)
            months.append((date_from, date_to))
            m += 1
            if m > 12:
                m = 1
                y += 1
        for date_from, date_to in months:
            self._monthly_payslip(employee, date_from, date_to, done=True)

    def test_thirteenth_equals_sum_iess_base_over_twelve_months(self):
        employee = self._create_employee("Annual D13")
        self._twelve_months_iess_base(employee)
        accrual_start, accrual_end, _deadline = accrual_window(
            "thirteenth",
            employee.version_id,
            2026,
            self.param,
        )
        self.assertEqual(accrual_start, date(2025, 12, 1))
        self.assertEqual(accrual_end, date(2026, 11, 30))

        annual = self.Payslip.create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.struct_d13.id,
                "date_from": accrual_start,
                "date_to": accrual_end,
                "l10n_ec_payment_year": 2026,
            }
        )
        annual.compute_sheet()
        self.assertEqual(self._line_total(annual, "D13"), Decimal("1200.00"))
        self.assertEqual(self._line_total(annual, "NET"), Decimal("1200.00"))

    def test_monthly_paid_thirteenth_gets_zero(self):
        employee = self._create_employee("Monthly D13", l10n_ec_thirteenth_monthly=True)
        self._twelve_months_iess_base(employee)
        annual = self.Payslip.create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.struct_d13.id,
                "date_from": date(2025, 12, 1),
                "date_to": date(2026, 11, 30),
                "l10n_ec_payment_year": 2026,
            }
        )
        annual.compute_sheet()
        self.assertEqual(self._line_total(annual, "D13"), Decimal("0"))

    def test_costa_and_sierra_fourteenth_accrual_periods_differ(self):
        costa = self._create_employee("Costa D14", l10n_ec_region="costa_galapagos")
        sierra = self._create_employee("Sierra D14", l10n_ec_region="sierra_amazonia")
        costa_window = accrual_window("fourteenth", costa.version_id, 2026, self.param)
        sierra_window = accrual_window(
            "fourteenth", sierra.version_id, 2026, self.param
        )
        self.assertEqual(costa_window[0], date(2025, 3, 1))
        self.assertEqual(costa_window[1], date(2026, 2, 28))
        self.assertEqual(sierra_window[0], date(2025, 8, 1))
        self.assertEqual(sierra_window[1], date(2026, 7, 31))

    def test_mid_period_hire_proportional_fourteenth(self):
        employee = self._create_employee(
            "Mid hire D14",
            contract_date_start=date(2026, 1, 1),
            l10n_ec_hire_date=date(2026, 1, 1),
        )
        self._monthly_payslip(employee, date(2026, 1, 1), date(2026, 1, 31), done=True)
        accrual_start, accrual_end, _deadline = accrual_window(
            "fourteenth",
            employee.version_id,
            2026,
            self.param,
        )
        annual = self.Payslip.create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.struct_d14.id,
                "date_from": accrual_start,
                "date_to": accrual_end,
                "l10n_ec_payment_year": 2026,
            }
        )
        annual.compute_sheet()
        # 30 commercial days in Jan only: 482 * 30 / 360 = 40.17
        self.assertEqual(self._line_total(annual, "D14"), Decimal("40.17"))

    def test_wizard_generates_one_payslip_per_eligible_employee(self):
        eligible_a = self._create_employee("Wizard A")
        eligible_b = self._create_employee("Wizard B")
        monthly_employee = self._create_employee(
            "Wizard monthly", l10n_ec_thirteenth_monthly=True
        )

        wizard = self.env["l10n_ec.payroll.annual.decimo.wizard"].create(
            {
                "company_id": self.env.company.id,
                "payment_year": 2026,
                "decimo_kind": "thirteenth",
            }
        )
        wizard.action_generate_payslips()
        ours = wizard.payslip_ids.filtered(
            lambda slip, a=eligible_a, b=eligible_b, m=monthly_employee: (
                slip.employee_id in (a, b, m)
            )
        )
        self.assertEqual(len(ours), 2)
        self.assertTrue(all(s.struct_id == self.struct_d13 for s in ours))
        self.assertNotIn(monthly_employee, ours.mapped("employee_id"))

    def test_annual_thirteenth_appears_on_rol_report(self):
        employee = self._create_employee("Rol D13 annual")
        self._twelve_months_iess_base(employee)
        annual = self.Payslip.create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.struct_d13.id,
                "date_from": date(2025, 12, 1),
                "date_to": date(2026, 11, 30),
                "l10n_ec_payment_year": 2026,
            }
        )
        annual.compute_sheet()
        report = self.env["ir.actions.report"]._get_report_from_name(
            "l10n_ec_payroll.report_payslip_rol"
        )
        html, _kind = report._render_qweb_html(report.report_name, annual.ids)
        self.assertIn(b"1200.00", html)

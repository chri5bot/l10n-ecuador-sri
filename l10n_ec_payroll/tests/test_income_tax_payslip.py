from datetime import date
from decimal import Decimal

from odoo.tests import TransactionCase, tagged
from sri_ec.payroll.income_tax import compute_income_tax_withholding


@tagged("post_install", "-at_install")
class TestIncomeTaxPayslip(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Payslip = cls.env["hr.payslip"]
        cls.PersonalExpense = cls.env["l10n_ec.payroll.personal.expense"]
        cls.structure = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        cls.calendar = cls.env.company.resource_calendar_id
        cls.employee = cls.env["hr.employee"].create(
            {
                "name": "Income tax employee",
                "resource_calendar_id": cls.calendar.id,
            }
        )
        cls.employee.version_id.write(
            {
                "name": "EC income tax contract",
                "wage": 2000.0,
                "struct_id": cls.structure.id,
                "contract_date_start": date(2024, 1, 1),
                "l10n_ec_hire_date": date(2024, 1, 1),
                "l10n_ec_thirteenth_monthly": False,
                "l10n_ec_fourteenth_monthly": False,
                "l10n_ec_reserve_fund_monthly": False,
                "resource_calendar_id": cls.calendar.id,
            }
        )

    def _line_total(self, payslip, code):
        line = payslip.line_ids.filtered(lambda ln: ln.code == code)
        self.assertEqual(len(line), 1, f"Missing payslip line {code}")
        return Decimal(str(line.total))

    def _create_payslip(self, date_from, date_to):
        payslip = self.Payslip.create(
            {
                "employee_id": self.employee.id,
                "contract_id": self.employee.version_id.id,
                "struct_id": self.structure.id,
                "date_from": date_from,
                "date_to": date_to,
            }
        )
        payslip.compute_sheet()
        return payslip

    def test_january_withholds_nothing(self):
        # RALRTI art. 104 (DE 876): no withholding on January pay.
        payslip = self._create_payslip(date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual(self._line_total(payslip, "INC_TAX"), 0)

    def test_personal_expense_projection_reduces_withholding(self):
        without = self._create_payslip(date(2026, 2, 1), date(2026, 2, 28))
        wh_without = abs(self._line_total(without, "INC_TAX"))

        self.PersonalExpense.create(
            {
                "employee_id": self.employee.id,
                "year": 2026,
                "projected_amount": 99999.0,
                "dependents": 0,
            }
        )
        with_expense = self._create_payslip(date(2026, 3, 1), date(2026, 3, 31))
        wh_with = abs(self._line_total(with_expense, "INC_TAX"))
        self.assertLess(wh_with, wh_without)

    def test_second_month_uses_ytd_from_first_done_payslip(self):
        january = self._create_payslip(date(2026, 1, 1), date(2026, 1, 31))
        january.action_payslip_done()
        jan_wh = abs(self._line_total(january, "INC_TAX"))

        february = self._create_payslip(date(2026, 2, 1), date(2026, 2, 28))
        param = self.env["l10n_ec.payroll.parameter"].get_for_year(
            2026, self.env.company
        )
        expected = compute_income_tax_withholding(
            month=2,
            current_month_taxable_base=Decimal("1811.00"),
            ytd_taxable_base=Decimal("1811.00"),
            ytd_tax_withheld=jan_wh,
            projected_personal_expenses=Decimal("0"),
            dependents=0,
            catastrophic=False,
            parameters=param.to_core(),
        ).monthly_withholding
        self.assertEqual(self._line_total(february, "INC_TAX"), -expected)

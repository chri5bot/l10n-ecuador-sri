from datetime import date
from decimal import Decimal

from odoo.addons.l10n_ec_payroll.tools.income_tax import (
    income_tax_withholding_from_payslip,
)
from odoo.addons.l10n_ec_payroll.tools.monthly import monthly_input_from_payslip
from odoo.tests import TransactionCase, tagged
from sri_ec.payroll.monthly import compute_monthly, line_amount


@tagged("post_install", "-at_install")
class TestMonthlyPayslip(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Payslip = cls.env["hr.payslip"]
        cls.structure = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        cls.calendar = cls.env.company.resource_calendar_id
        cls.employee = cls.env["hr.employee"].create(
            {
                "name": "Monthly Ecuador",
                "resource_calendar_id": cls.calendar.id,
            }
        )
        cls.employee.version_id.write(
            {
                "name": "EC monthly contract",
                "wage": 1200.0,
                "struct_id": cls.structure.id,
                "contract_date_start": date(2024, 1, 1),
                "l10n_ec_hire_date": date(2024, 1, 1),
                "l10n_ec_thirteenth_monthly": True,
                "l10n_ec_fourteenth_monthly": True,
                "l10n_ec_reserve_fund_monthly": True,
                "resource_calendar_id": cls.calendar.id,
            }
        )

    def _line_total(self, payslip, code):
        line = payslip.line_ids.filtered(lambda ln: ln.code == code)
        self.assertEqual(len(line), 1, f"Missing payslip line {code}")
        return Decimal(str(line.total))

    def test_compute_sheet_matches_core(self):
        payslip = self.Payslip.create(
            {
                "employee_id": self.employee.id,
                "contract_id": self.employee.version_id.id,
                "struct_id": self.structure.id,
                "date_from": date(2026, 3, 1),
                "date_to": date(2026, 3, 31),
            }
        )
        payslip.worked_days_line_ids = [
            (
                0,
                0,
                {
                    "name": "Normal Working Days paid at 100%",
                    "code": "WORK100",
                    "number_of_days": 30,
                    "contract_id": self.employee.version_id.id,
                },
            )
        ]
        contract_id = self.employee.version_id.id
        payslip.input_line_ids = [
            (
                0,
                0,
                {
                    "name": "OT50H",
                    "code": "OT50H",
                    "amount": 10.0,
                    "contract_id": contract_id,
                },
            ),
            (
                0,
                0,
                {
                    "name": "OT100H",
                    "code": "OT100H",
                    "amount": 5.0,
                    "contract_id": contract_id,
                },
            ),
            (
                0,
                0,
                {
                    "name": "OTHER_TAX",
                    "code": "OTHER_TAX",
                    "amount": 100.0,
                    "contract_id": contract_id,
                },
            ),
            (
                0,
                0,
                {
                    "name": "NON_TAX",
                    "code": "NON_TAX",
                    "amount": 50.0,
                    "contract_id": contract_id,
                },
            ),
            (
                0,
                0,
                {
                    "name": "OTHER_DED",
                    "code": "OTHER_DED",
                    "amount": 25.0,
                    "contract_id": contract_id,
                },
            ),
        ]
        payslip.compute_sheet()

        core_input = monthly_input_from_payslip(payslip)
        core_result = compute_monthly(core_input)

        for code in (
            "BASIC",
            "OT50",
            "OT100",
            "OTHER_TAX",
            "NON_TAX",
            "IESS_PER",
            "D13",
            "D14",
            "RF",
            "OTHER_DED",
        ):
            expected = line_amount(core_result, code)
            if code in ("IESS_PER", "OTHER_DED"):
                expected = -expected
            self.assertEqual(self._line_total(payslip, code), expected)

        inc_tax = income_tax_withholding_from_payslip(payslip)
        self.assertEqual(self._line_total(payslip, "INC_TAX"), -inc_tax)
        self.assertEqual(
            self._line_total(payslip, "NET"),
            core_result.net_pay - inc_tax,
        )

    def _create_monthly_payslip(self, date_from, date_to, worked_days=None):
        payslip = self.Payslip.create(
            {
                "employee_id": self.employee.id,
                "contract_id": self.employee.version_id.id,
                "struct_id": self.structure.id,
                "date_from": date_from,
                "date_to": date_to,
            }
        )
        if worked_days is not None:
            payslip.worked_days_line_ids = [
                (
                    0,
                    0,
                    {
                        "name": "Normal Working Days paid at 100%",
                        "code": "WORK100",
                        "number_of_days": worked_days,
                        "contract_id": self.employee.version_id.id,
                    },
                )
            ]
        return payslip

    def test_full_month_basic_ignores_work100_working_days(self):
        """OCA WORK100 reflects calendar working days (~22), not commercial days."""
        payslip = self._create_monthly_payslip(
            date(2026, 3, 1),
            date(2026, 3, 31),
            worked_days=22,
        )
        payslip.compute_sheet()
        self.assertEqual(self._line_total(payslip, "BASIC"), Decimal("1200"))

    def test_february_full_month_basic_equals_wage(self):
        payslip = self._create_monthly_payslip(
            date(2026, 2, 1),
            date(2026, 2, 28),
        )
        payslip.compute_sheet()
        self.assertEqual(self._line_total(payslip, "BASIC"), Decimal("1200"))

    def test_unpaid_days_30_zeros_basic(self):
        payslip = self._create_monthly_payslip(
            date(2026, 3, 1),
            date(2026, 3, 31),
            worked_days=22,
        )
        payslip.input_line_ids = [
            (
                0,
                0,
                {
                    "name": "UNPAID_DAYS",
                    "code": "UNPAID_DAYS",
                    "amount": 30.0,
                    "contract_id": self.employee.version_id.id,
                },
            )
        ]
        payslip.compute_sheet()
        self.assertEqual(self._line_total(payslip, "BASIC"), Decimal("0"))

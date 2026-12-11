from datetime import date
from decimal import Decimal

from odoo.addons.l10n_ec_payroll.tools.dependent_multipliers import (
    DEFAULT_DEPENDENT_MULTIPLIER_ROWS,
    backfill_dependent_multipliers,
)
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDependentMultipliers(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Parameter = cls.env["l10n_ec.payroll.parameter"]
        cls.Payslip = cls.env["hr.payslip"]
        cls.PersonalExpense = cls.env["l10n_ec.payroll.personal.expense"]
        cls.structure = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        cls.calendar = cls.env.company.resource_calendar_id
        cls.employee = cls.env["hr.employee"].create(
            {
                "name": "No multipliers employee",
                "resource_calendar_id": cls.calendar.id,
            }
        )
        cls.employee.version_id.write(
            {
                "name": "EC contract",
                "wage": 2000.0,
                "struct_id": cls.structure.id,
                "contract_date_start": date(2024, 1, 1),
                "l10n_ec_hire_date": date(2024, 1, 1),
                "resource_calendar_id": cls.calendar.id,
            }
        )

    def _parameter_without_multipliers(self, year=2088):
        return self.Parameter.create(
            {
                "year": year,
                "company_id": self.env.company.id,
                "sbu": 482.0,
                "iess_personal_rate": 0.0945,
                "iess_employer_rate": 0.1115,
                "iece_rate": 0.005,
                "secap_rate": 0.005,
                "reserve_fund_rate": 0.0833,
                "personal_expense_rebate_rate": 0.18,
                "personal_expense_basic_basket": 821.80,
                "personal_expense_max_0_dependents": 5752.60,
                "personal_expense_catastrophic_multiplier": 100.0,
                "bracket_ids": [
                    (
                        0,
                        0,
                        {
                            "lower": 0.0,
                            "upper": 12208.0,
                            "base_tax": 0.0,
                            "rate": 0.0,
                        },
                    ),
                    (
                        0,
                        0,
                        {
                            "lower": 12208.0,
                            "upper": False,
                            "base_tax": 0.0,
                            "rate": 0.05,
                        },
                    ),
                ],
                "to_verify": True,
            }
        )

    def _line_total(self, payslip, code):
        line = payslip.line_ids.filtered(lambda ln: ln.code == code)
        self.assertEqual(len(line), 1, f"Missing payslip line {code}")
        return Decimal(str(line.total))

    def test_parameter_without_multipliers_maps_to_empty_core(self):
        param = self._parameter_without_multipliers()
        core = param.to_core()
        self.assertEqual(core.personal_expense_dependent_multipliers, ())

    def test_payslip_computes_without_multiplier_rows(self):
        self._parameter_without_multipliers()
        payslip = self.Payslip.create(
            {
                "employee_id": self.employee.id,
                "contract_id": self.employee.version_id.id,
                "struct_id": self.structure.id,
                "date_from": date(2088, 2, 1),
                "date_to": date(2088, 2, 29),
            }
        )
        payslip.compute_sheet()
        self.assertLess(self._line_total(payslip, "IESS_PER"), Decimal("0"))
        self.assertLess(self._line_total(payslip, "INC_TAX"), Decimal("0"))
        self.assertGreater(self._line_total(payslip, "NET"), Decimal("0"))

    def test_personal_expense_without_multipliers_raises_user_error(self):
        self._parameter_without_multipliers()
        self.PersonalExpense.create(
            {
                "employee_id": self.employee.id,
                "year": 2088,
                "projected_amount": 5000.0,
                "dependents": 0,
            }
        )
        payslip = self.Payslip.create(
            {
                "employee_id": self.employee.id,
                "contract_id": self.employee.version_id.id,
                "struct_id": self.structure.id,
                "date_from": date(2088, 2, 1),
                "date_to": date(2088, 2, 28),
            }
        )
        with self.assertRaises(UserError):
            payslip.compute_sheet()

    def test_backfill_creates_default_multiplier_rows(self):
        param = self._parameter_without_multipliers(year=2087)
        self.assertFalse(param.dependent_multiplier_ids)
        backfill_dependent_multipliers(self.env)
        param.invalidate_recordset()
        rows = param.dependent_multiplier_ids.sorted("dependents")
        self.assertEqual(len(rows), len(DEFAULT_DEPENDENT_MULTIPLIER_ROWS))
        for row, (deps, mult) in zip(
            rows, DEFAULT_DEPENDENT_MULTIPLIER_ROWS, strict=True
        ):
            self.assertEqual(row.dependents, deps)
            self.assertEqual(row.multiplier, mult)
        self.assertTrue(param.to_verify)

from datetime import date, timedelta
from decimal import Decimal

from odoo.addons.l10n_ec_payroll.tools.iess_export import (
    build_ent_rows,
    build_ins_rows,
    overtime_extra_total,
)
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestIessExport(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Payslip = cls.env["hr.payslip"]
        cls.structure = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        cls.calendar = cls.env.company.resource_calendar_id
        cls.env.company.write(
            {
                "vat": "1700000019001",
                "l10n_ec_iess_branch_code": "0001",
                "l10n_ec_iess_employer_type_code": "2",
                "l10n_ec_iess_work_relation_code": "06",
                "l10n_ec_iess_social_insurance_code": "R",
                "l10n_ec_iess_payment_origin": "P",
            }
        )

    def _create_employee(self, name, vat10, **contract_vals):
        partner = self.env["res.partner"].create(
            {"name": name, "vat": vat10, "company_id": False}
        )
        employee = self.env["hr.employee"].create(
            {
                "name": name,
                "resource_calendar_id": self.calendar.id,
                "work_contact_id": partner.id,
            }
        )
        defaults = {
            "name": f"{name} contract",
            "wage": 1200.0,
            "struct_id": self.structure.id,
            "contract_date_start": date(2024, 1, 1),
            "l10n_ec_hire_date": date(2024, 1, 1),
            "l10n_ec_iess_sector_code": "1608551004148",
            "resource_calendar_id": self.calendar.id,
        }
        defaults.update(contract_vals)
        employee.version_id.write(defaults)
        return employee

    def _monthly_payslip(self, employee, year, month, **inputs):
        date_from = date(year, month, 1)
        if month == 12:
            date_to = date(year, 12, 31)
        else:
            date_to = date(year, month + 1, 1) - timedelta(days=1)
        payslip = self.Payslip.create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.structure.id,
                "date_from": date_from,
                "date_to": date_to,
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
                    "contract_id": employee.version_id.id,
                },
            )
        ]
        input_lines = []
        for code, amount in inputs.items():
            input_lines.append(
                (
                    0,
                    0,
                    {
                        "name": code,
                        "code": code,
                        "amount": amount,
                        "contract_id": employee.version_id.id,
                    },
                )
            )
        if input_lines:
            payslip.input_line_ids = input_lines
        payslip.compute_sheet()
        payslip.action_payslip_done()
        return payslip

    def test_overtime_extra_total_from_payslip(self):
        employee = self._create_employee("OT Worker", "1760999920")
        payslip = self._monthly_payslip(employee, 2026, 3, OT50H=10.0, OT100H=5.0)
        total = overtime_extra_total(payslip)
        ot50 = payslip.line_ids.filtered(lambda ln: ln.code == "OT50").total
        ot100 = payslip.line_ids.filtered(lambda ln: ln.code == "OT100").total
        self.assertEqual(total, Decimal(str(ot50)) + Decimal(str(ot100)))

    def test_build_ent_and_ins_rows_for_two_employees(self):
        hire = date(2026, 3, 10)
        new_hire = self._create_employee(
            "New Hire",
            "1700000019",
            contract_date_start=hire,
            l10n_ec_hire_date=hire,
        )
        ot_worker = self._create_employee("OT Worker", "1760999920")
        self._monthly_payslip(new_hire, 2026, 3)
        ot_slip = self._monthly_payslip(ot_worker, 2026, 3, OT50H=8.0, OT100H=0.0)

        ent_rows = build_ent_rows(self.env.company, 2026, 3)
        self.assertEqual(len(ent_rows), 1)
        self.assertEqual(ent_rows[0].employee_id, "1700000019")
        self.assertEqual(ent_rows[0].hire_date, "20260310")

        ins_rows = build_ins_rows(self.env.company, 2026, 3)
        self.assertEqual(len(ins_rows), 1)
        self.assertEqual(ins_rows[0].employee_id, "1760999920")
        self.assertEqual(ins_rows[0].extra_amount, overtime_extra_total(ot_slip))

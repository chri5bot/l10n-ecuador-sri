import base64
from datetime import date

from odoo.tests import TransactionCase, tagged
from sri_ec.payroll.iess_files import write_ent_file, write_ins_file


@tagged("post_install", "-at_install")
class TestIessExportWizard(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Payslip = cls.env["hr.payslip"]
        cls.Wizard = cls.env["l10n_ec.payroll.iess.export.wizard"]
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

    def _employee(self, name, vat10, **contract_vals):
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
        vals = {
            "name": f"{name} contract",
            "wage": 900.0,
            "struct_id": self.structure.id,
            "contract_date_start": date(2024, 1, 1),
            "l10n_ec_hire_date": date(2024, 1, 1),
            "l10n_ec_iess_sector_code": "1608551004148",
            "resource_calendar_id": self.calendar.id,
        }
        vals.update(contract_vals)
        employee.version_id.write(vals)
        return employee

    def _done_payslip(self, employee, year, month, **inputs):
        date_from = date(year, month, 1)
        date_to = date(year, month, 28)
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
                    "name": "Work",
                    "code": "WORK100",
                    "number_of_days": 30,
                    "contract_id": employee.version_id.id,
                },
            )
        ]
        if inputs:
            payslip.input_line_ids = [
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
                for code, amount in inputs.items()
            ]
        payslip.compute_sheet()
        payslip.action_payslip_done()
        return payslip

    def test_wizard_downloads_ent_and_ins_files(self):
        hire = date(2026, 4, 5)
        new_hire = self._employee(
            "Hire A",
            "1700000019",
            contract_date_start=hire,
            l10n_ec_hire_date=hire,
            wage=800.0,
        )
        ot_worker = self._employee("Hire B", "1760999920", wage=1000.0)
        self._done_payslip(new_hire, 2026, 4)
        self._done_payslip(ot_worker, 2026, 4, OT50H=4.0)

        from ..tools.iess_export import (
            build_ent_rows,
            build_ins_rows,
        )

        ent_wizard = self.Wizard.create(
            {
                "company_id": self.env.company.id,
                "period_month": date(2026, 4, 1),
                "file_type": "ent",
            }
        )
        action = ent_wizard.action_export()
        attachment = self.env["ir.attachment"].browse(action["res_id"])
        expected_ent = write_ent_file(build_ent_rows(self.env.company, 2026, 4))
        self.assertEqual(base64.b64decode(attachment.datas), expected_ent)

        ins_wizard = self.Wizard.create(
            {
                "company_id": self.env.company.id,
                "period_month": date(2026, 4, 1),
                "file_type": "ins",
            }
        )
        action = ins_wizard.action_export()
        attachment = self.env["ir.attachment"].browse(action["res_id"])
        expected_ins = write_ins_file(build_ins_rows(self.env.company, 2026, 4))
        self.assertEqual(base64.b64decode(attachment.datas), expected_ins)

import re
from datetime import date

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestRolReport(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Payslip = cls.env["hr.payslip"]
        cls.structure = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        cls.calendar = cls.env.company.resource_calendar_id
        cls.employee = cls.env["hr.employee"].create(
            {
                "name": "Rol Report Employee",
                "resource_calendar_id": cls.calendar.id,
            }
        )
        cls.employee.version_id.write(
            {
                "name": "EC rol contract",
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

    def _render_rol_html(self, payslip, lang="es_EC"):
        self.env["res.lang"]._activate_lang(lang)
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_payroll"], [lang], overwrite=True
        )
        report = self.env["ir.actions.report"]._get_report_from_name(
            "l10n_ec_payroll.report_payslip_rol"
        )
        payslip = payslip.with_context(lang=lang)
        html, _kind = report.with_context(lang=lang)._render_qweb_html(
            report.report_name, payslip.ids
        )
        return html.decode()

    def test_rol_report_shows_net_employee_and_spanish_label(self):
        payslip = self.Payslip.create(
            {
                "employee_id": self.employee.id,
                "contract_id": self.employee.version_id.id,
                "struct_id": self.structure.id,
                "date_from": date(2026, 3, 1),
                "date_to": date(2026, 3, 31),
            }
        )
        payslip.compute_sheet()
        net_line = payslip.line_ids.filtered(lambda ln: ln.code == "NET")
        self.assertEqual(len(net_line), 1)
        net_amount = net_line.total

        self._render_rol_html(payslip)  # loads es_EC terms
        labels = payslip.with_context(lang="es_EC")._l10n_ec_rol_labels()
        self.assertEqual(labels["net_pay"], "Neto a recibir", labels)

        html = self._render_rol_html(payslip)
        self.assertIn("Rol Report Employee", html)
        self.assertIn(labels["net_pay"], html)
        self.assertRegex(html, re.compile(rf"{net_amount:.2f}"))

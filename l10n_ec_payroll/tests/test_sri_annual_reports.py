import base64
import re
from datetime import date
from decimal import Decimal

from odoo.addons.l10n_ec_payroll.tools.annual_reports import annual_report_rows
from odoo.tests import TransactionCase, tagged
from sri_ec.xsd.validate import validate_rdep


@tagged("post_install", "-at_install")
class TestSriAnnualReports(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Payslip = cls.env["hr.payslip"]
        cls.Wizard = cls.env["l10n_ec.payroll.sri.annual.wizard"]
        cls.structure = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        cls.calendar = cls.env.company.resource_calendar_id
        cls.env.company.write({"vat": "1700000019001"})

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
            "wage": 800.0,
            "struct_id": self.structure.id,
            "contract_date_start": date(2024, 1, 1),
            "l10n_ec_hire_date": date(2024, 1, 1),
            "l10n_ec_thirteenth_monthly": False,
            "resource_calendar_id": self.calendar.id,
        }
        vals.update(contract_vals)
        employee.version_id.write(vals)
        return employee

    def _done_month(self, employee, year, month):
        payslip = self.Payslip.create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.structure.id,
                "date_from": date(year, month, 1),
                "date_to": date(year, month, 28),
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
        payslip.compute_sheet()
        payslip.action_payslip_done()
        return payslip

    def _sum(self, payslips, code, *, deduction=False):
        total = Decimal("0.00")
        for payslip in payslips:
            for line in payslip.line_ids.filtered(lambda ln: ln.code == code):
                total += Decimal(str(line.total))
        if deduction:
            total = -total
        return total.quantize(Decimal("0.01"))

    def _render_107(self, line):
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_payroll"], ["es_EC"], overwrite=True
        )
        report = self.env["ir.actions.report"]._get_report_from_name(
            "l10n_ec_payroll.report_form_107"
        )
        line = line.with_context(lang="es_EC")
        html, _kind = report.with_context(lang="es_EC")._render_qweb_html(
            report.report_name, line.ids
        )
        return html.decode()

    def test_two_employees_summary_rdep_and_form_107(self):
        ana = self._employee(
            "LOPEZ ANA",
            "1700000019",
            wage=2000.0,
            l10n_ec_thirteenth_monthly=True,
        )
        luis = self._employee("PEREZ LUIS", "1760999920", wage=450.0)
        ana_slips = [
            self._done_month(ana, 2026, 1),
            self._done_month(ana, 2026, 2),
        ]
        luis_slips = [self._done_month(luis, 2026, 3)]
        self.env["l10n_ec.payroll.personal.expense"].create(
            {
                "employee_id": ana.id,
                "year": 2026,
                "projected_amount": 250.0,
                "housing": 250.0,
                "dependents": 0,
            }
        )

        wizard = self.Wizard.create({"company_id": self.env.company.id, "year": 2026})
        wizard.action_compute()
        ana_line = wizard.line_ids.filtered(lambda ln: ln.employee_id == ana)
        luis_line = wizard.line_ids.filtered(lambda ln: ln.employee_id == luis)
        self.assertEqual(len(ana_line), 1)
        self.assertEqual(len(luis_line), 1)

        ana_iess = self._sum(ana_slips, "IESS_BASE")
        ana_tax = self._sum(ana_slips, "INC_TAX", deduction=True)
        ana_d13 = self._sum(ana_slips, "D13")
        luis_iess = self._sum(luis_slips, "IESS_BASE")
        luis_tax = self._sum(luis_slips, "INC_TAX", deduction=True)
        self.assertGreater(ana_tax, Decimal("0.00"))
        self.assertEqual(luis_tax, Decimal("0.00"))
        self.assertEqual(Decimal(str(ana_line.suel_sal)), ana_iess)
        self.assertEqual(Decimal(str(ana_line.income_tax_withheld)), ana_tax)
        self.assertEqual(Decimal(str(ana_line.thirteenth)), ana_d13)
        self.assertGreater(ana_d13, Decimal("0.00"))
        self.assertEqual(Decimal(str(luis_line.suel_sal)), luis_iess)
        self.assertEqual(Decimal(str(luis_line.income_tax_withheld)), luis_tax)
        self.assertEqual(Decimal(str(luis_line.thirteenth)), Decimal("0.00"))
        self.assertGreater(ana_iess, luis_iess)
        self.assertEqual(
            Decimal(str(wizard.withholding_total)),
            (ana_tax + luis_tax).quantize(Decimal("0.01")),
        )
        self.assertEqual(Decimal(str(ana_line.expense_housing)), Decimal("250.00"))

        action = wizard.action_download_rdep()
        attachment = self.env["ir.attachment"].browse(action["res_id"])
        xml = base64.b64decode(attachment.datas)
        validate_rdep(xml)
        self.assertIn(b"1700000019", xml)
        self.assertIn(b"1760999920", xml)
        self.assertIn(b"250.00", xml)
        self.assertIn(b"<valRet>0.00</valRet>", xml)

        html = self._render_107(ana_line)
        self.assertIn("LOPEZ ANA", html)
        self.assertIn("2026", html)
        self.assertIn(f"{ana_tax:.2f}", html)
        self.assertIn("Formulario 107", html)
        self.assertRegex(html, re.compile(r"407"))

    def _done_annual(self, employee, xmlid, date_from, date_to, payment_year):
        payslip = self.Payslip.create(
            {
                "employee_id": employee.id,
                "contract_id": employee.version_id.id,
                "struct_id": self.env.ref(xmlid).id,
                "date_from": date_from,
                "date_to": date_to,
                "l10n_ec_payment_year": payment_year,
            }
        )
        payslip.compute_sheet()
        payslip.action_payslip_done()
        return payslip

    def test_annual_decimos_are_reported_in_the_year_they_are_paid(self):
        # RDEP ficha (SRI, 2024, vigente 2025): décimo tercero and cuarto are
        # "el valor percibido por el trabajador durante el período informado".
        employee = self._employee("MORA EVA", "1700000068", wage=1200.0)
        months = [self._done_month(employee, 2026, m) for m in (1, 2, 3)]
        d13 = self._done_annual(
            employee,
            "l10n_ec_payroll.l10n_ec_payroll_structure_d13",
            date(2025, 12, 1),
            date(2026, 11, 30),
            2026,
        )
        d14 = self._done_annual(
            employee,
            "l10n_ec_payroll.l10n_ec_payroll_structure_d14",
            date(2025, 8, 1),
            date(2026, 7, 31),
            2026,
        )
        paid_d13 = self._sum(d13, "D13")
        paid_d14 = self._sum(d14, "D14")
        self.assertGreater(paid_d13, Decimal("0.00"))
        self.assertGreater(paid_d14, Decimal("0.00"))

        wizard = self.Wizard.create({"company_id": self.env.company.id, "year": 2026})
        wizard.action_compute()
        line = wizard.line_ids.filtered(lambda ln: ln.employee_id == employee)

        self.assertEqual(Decimal(str(line.suel_sal)), self._sum(months, "IESS_BASE"))
        self.assertEqual(Decimal(str(line.thirteenth)), paid_d13)
        self.assertEqual(Decimal(str(line.fourteenth)), paid_d14)

    def test_annual_d13_without_payment_year_falls_back_to_deadline_or_end(self):
        employee = self._employee("PAZ LUIS", "1700000050", wage=1200.0)
        self._done_month(employee, 2026, 1)
        d13 = self._done_annual(
            employee,
            "l10n_ec_payroll.l10n_ec_payroll_structure_d13",
            date(2025, 12, 1),
            date(2026, 11, 30),
            2026,
        )
        paid_d13 = self._sum(d13, "D13")
        self.assertGreater(paid_d13, Decimal("0.00"))

        def thirteenth(year):
            _report, pairs = annual_report_rows(self.env.company, year)
            return [summary.thirteenth for emp, summary in pairs if emp == employee]

        # Payment year unset (payslips stored before the field existed): date_to.
        d13.write({"l10n_ec_payment_year": 0, "l10n_ec_payment_deadline": False})
        self.assertEqual(thirteenth(2026), [paid_d13])
        self.assertEqual(thirteenth(2025), [])

        # Payment year unset, deadline set: the deadline's year wins over date_to's.
        d13.write({"l10n_ec_payment_deadline": date(2027, 1, 10)})
        self.assertEqual(thirteenth(2027), [paid_d13])
        self.assertEqual(thirteenth(2026), [Decimal("0.00")])

    def _ensure_payroll_year(self, year):
        Parameter = self.env["l10n_ec.payroll.parameter"]
        existing = Parameter.search(
            [("year", "=", year), ("company_id", "=", self.env.company.id)],
            limit=1,
        )
        if existing and existing.bracket_ids:
            return existing
        if existing:
            existing.unlink()
        base = Parameter.get_for_year(2026, self.env.company)
        copied = base.copy(
            {
                "year": year,
                "bracket_ids": False,
                "dependent_multiplier_ids": False,
            }
        )
        copied.write(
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
        return copied

    def test_costa_annual_fourteenth_is_reported_in_payment_year(self):
        employee = self._employee(
            "VERA ROSA",
            "1700000043",
            wage=1000.0,
            l10n_ec_region="costa_galapagos",
            l10n_ec_fourteenth_monthly=False,
        )
        d14 = self._done_annual(
            employee,
            "l10n_ec_payroll.l10n_ec_payroll_structure_d14",
            date(2025, 3, 1),
            date(2026, 2, 28),
            2026,
        )
        paid_d14 = self._sum(d14, "D14")
        self.assertGreater(paid_d14, Decimal("0.00"))

        wizard = self.Wizard.create({"company_id": self.env.company.id, "year": 2026})
        wizard.action_compute()
        line = wizard.line_ids.filtered(lambda ln: ln.employee_id == employee)
        self.assertEqual(len(line), 1)
        self.assertEqual(Decimal(str(line.fourteenth)), paid_d14)

        _report_2025, pairs_2025 = annual_report_rows(self.env.company, 2025)
        self.assertEqual(pairs_2025, [])

    def test_profit_sharing_is_reported_in_the_year_it_is_paid(self):
        self._ensure_payroll_year(2025)
        employee = self._employee("RUIZ DIEGO", "1700000027", wage=1200.0)
        self.env["l10n_ec.payroll.personal.expense"].create(
            {
                "employee_id": employee.id,
                "year": 2025,
                "projected_amount": 1000.0,
                "dependents": 1,
            }
        )
        record = self.env["l10n_ec.payroll.profit.sharing"].create(
            {
                "company_id": self.env.company.id,
                "fiscal_year": 2025,
                "liquid_profit": 100000.0,
            }
        )
        record.action_compute()
        record.action_done()
        ps_line = record.line_ids.filtered(lambda ln: ln.employee_id == employee)
        self.assertEqual(len(ps_line), 1)
        slip = ps_line.payslip_id
        self.assertEqual(slip.date_from, date(2025, 1, 1))
        self.assertEqual(slip.l10n_ec_payment_deadline, date(2026, 4, 15))
        slip.action_payslip_done()

        profit_10 = self._sum(slip, "PROFIT_10")
        profit_5 = self._sum(slip, "PROFIT_5")
        paid_profit = profit_10 + profit_5
        self.assertGreater(profit_10, Decimal("0.00"))
        self.assertGreater(profit_5, Decimal("0.00"))

        wizard = self.Wizard.create({"company_id": self.env.company.id, "year": 2026})
        wizard.action_compute()
        line = wizard.line_ids.filtered(lambda ln: ln.employee_id == employee)
        self.assertEqual(len(line), 1)
        self.assertEqual(Decimal(str(line.profit_sharing)), paid_profit)

        action = wizard.action_download_rdep()
        xml = base64.b64decode(self.env["ir.attachment"].browse(action["res_id"]).datas)
        validate_rdep(xml)
        self.assertIn(f"<partUtil>{paid_profit:.2f}</partUtil>".encode(), xml)

        _report_2025, pairs_2025 = annual_report_rows(self.env.company, 2025)
        self.assertEqual(pairs_2025, [])

        # Fallback when payment deadline is empty: fiscal year + 1 (date_from.year + 1).
        slip.write({"l10n_ec_payment_deadline": False})
        wizard_fallback = self.Wizard.create(
            {"company_id": self.env.company.id, "year": 2026}
        )
        wizard_fallback.action_compute()
        line_fallback = wizard_fallback.line_ids.filtered(
            lambda ln: ln.employee_id == employee
        )
        self.assertEqual(Decimal(str(line_fallback.profit_sharing)), paid_profit)
        _report_2025, pairs_2025 = annual_report_rows(self.env.company, 2025)
        self.assertEqual(pairs_2025, [])

    def test_monthly_payslips_stay_in_the_year_of_their_month(self):
        self._ensure_payroll_year(2025)
        employee = self._employee("SOTO CARLOS", "1718923456", wage=1000.0)
        dec_2025 = self._done_month(employee, 2025, 12)
        jan_2026 = self._done_month(employee, 2026, 1)

        wizard_2026 = self.Wizard.create(
            {"company_id": self.env.company.id, "year": 2026}
        )
        wizard_2026.action_compute()
        line_2026 = wizard_2026.line_ids.filtered(lambda ln: ln.employee_id == employee)
        self.assertEqual(len(line_2026), 1)
        self.assertEqual(
            Decimal(str(line_2026.suel_sal)), self._sum(jan_2026, "IESS_BASE")
        )

        wizard_2025 = self.Wizard.create(
            {"company_id": self.env.company.id, "year": 2025}
        )
        wizard_2025.action_compute()
        line_2025 = wizard_2025.line_ids.filtered(lambda ln: ln.employee_id == employee)
        self.assertEqual(len(line_2025), 1)
        self.assertEqual(
            Decimal(str(line_2025.suel_sal)), self._sum(dec_2025, "IESS_BASE")
        )

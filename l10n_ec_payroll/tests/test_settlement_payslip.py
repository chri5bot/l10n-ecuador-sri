from datetime import date
from decimal import Decimal

from odoo.addons.l10n_ec_payroll.tools.settlement import settlement_input_from_payslip
from odoo.tests import TransactionCase, tagged
from sri_ec.payroll.settlement import compute_settlement, line_amount

D = Decimal


@tagged("post_install", "-at_install")
class TestSettlementPayslip(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Payslip = cls.env["hr.payslip"]
        cls.structure = cls.env.ref(
            "l10n_ec_payroll.l10n_ec_payroll_structure_settlement"
        )
        cls.calendar = cls.env.company.resource_calendar_id
        cls.company = cls.env.company
        cls.company.write({"vat": "1700000019001"})
        cls.employee = cls.env["hr.employee"].create(
            {
                "name": "Settlement Test Worker",
                "resource_calendar_id": cls.calendar.id,
            }
        )
        cls.employee.work_contact_id.write({"vat": "1760999920001"})

    def _write_contract(self, **vals):
        defaults = {
            "name": "EC settlement contract",
            "wage": 1200.0,
            "struct_id": self.structure.id,
            "contract_date_start": date(2024, 1, 1),
            "l10n_ec_hire_date": date(2024, 1, 1),
            "l10n_ec_thirteenth_monthly": False,
            "l10n_ec_fourteenth_monthly": False,
            "l10n_ec_reserve_fund_monthly": False,
            "resource_calendar_id": self.calendar.id,
        }
        defaults.update(vals)
        self.employee.version_id.write(defaults)
        return self.employee.version_id

    def _create_settlement_payslip(self, contract, exit_date, inputs=()):
        payslip = self.Payslip.create(
            {
                "employee_id": self.employee.id,
                "contract_id": contract.id,
                "struct_id": self.structure.id,
                "date_from": exit_date.replace(day=1),
                "date_to": exit_date,
            }
        )
        contract_id = contract.id
        payslip.input_line_ids = [
            (
                0,
                0,
                {
                    "name": code,
                    "code": code,
                    "amount": amount,
                    "contract_id": contract_id,
                },
            )
            for code, amount in inputs
        ]
        payslip.compute_sheet()
        return payslip

    def _line_total(self, payslip, code):
        line = payslip.line_ids.filtered(lambda ln: ln.code == code)
        self.assertEqual(len(line), 1, f"Missing payslip line {code}")
        return Decimal(str(line.total))

    def test_resignation_matches_core(self):
        contract = self._write_contract(
            contract_date_start=date(2022, 1, 1),
            l10n_ec_hire_date=date(2022, 1, 1),
            l10n_ec_exit_date=date(2026, 6, 15),
            l10n_ec_settlement_exit_cause="voluntary_resignation",
            l10n_ec_vacation_days_taken=0.0,
        )
        payslip = self._create_settlement_payslip(
            contract,
            date(2026, 6, 15),
            inputs=(
                ("LAST_YEAR_REM", 14400.0),
                ("D13_IESS_TOTAL", 7200.0),
                ("D14_COMM_DAYS", 180.0),
            ),
        )
        core_inp = settlement_input_from_payslip(payslip)
        core = compute_settlement(core_inp)
        self.assertEqual(
            self._line_total(payslip, "PENDING_SAL"), line_amount(core, "PENDING_SAL")
        )
        self.assertEqual(
            self._line_total(payslip, "D13_PROP"), line_amount(core, "D13_PROP")
        )
        self.assertEqual(
            self._line_total(payslip, "D14_PROP"), line_amount(core, "D14_PROP")
        )
        self.assertEqual(
            self._line_total(payslip, "VAC_COMP"), line_amount(core, "VAC_COMP")
        )
        # Arts. 184-185 CT: 25% x 1200 x 4 completed years (2022-01-01 to 2026-06-15).
        self.assertEqual(self._line_total(payslip, "DESAHUCIO"), Decimal("1200.00"))
        self.assertEqual(self._line_total(payslip, "NET"), core.net_pay)

    def test_dismissal_matches_core(self):
        contract = self._write_contract(
            l10n_ec_exit_date=date(2026, 6, 15),
            l10n_ec_settlement_exit_cause="dismissal_without_cause",
            l10n_ec_vacation_days_taken=30.0,
            wage=1200.0,
        )
        payslip = self._create_settlement_payslip(
            contract,
            date(2026, 6, 15),
            inputs=(
                ("LAST_YEAR_REM", 14400.0),
                ("UNPAID_DAYS", 30.0),
            ),
        )
        core = compute_settlement(settlement_input_from_payslip(payslip))
        self.assertEqual(
            self._line_total(payslip, "DISMISSAL"), line_amount(core, "DISMISSAL")
        )
        self.assertEqual(
            self._line_total(payslip, "DESAHUCIO"), line_amount(core, "DESAHUCIO")
        )

    def test_finiquito_report_spanish_title(self):
        contract = self._write_contract(
            l10n_ec_exit_date=date(2026, 6, 15),
            l10n_ec_settlement_exit_cause="voluntary_resignation",
        )
        payslip = self._create_settlement_payslip(
            contract,
            date(2026, 6, 15),
            inputs=(("LAST_YEAR_REM", 14400.0), ("D13_IESS_TOTAL", 7200.0)),
        )
        self.env["res.lang"]._activate_lang("es_EC")
        report = self.env["ir.actions.report"]._get_report_from_name(
            "l10n_ec_payroll.report_payslip_finiquito"
        )
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_payroll"], ["es_EC"], overwrite=True
        )
        html, _kind = report.with_context(lang="es_EC")._render_qweb_html(
            report.report_name, payslip.ids
        )
        html = html.decode()
        self.assertIn("Settlement Test Worker", html)
        self.assertIn("acta de finiquito", html.lower())
        net = payslip._l10n_ec_rol_net_amount()
        decimals = f"{net:.2f}".split(".")[1]
        self.assertIn(f",{decimals}", html)

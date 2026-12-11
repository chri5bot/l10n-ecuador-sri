from datetime import date
from decimal import Decimal

from odoo.addons.l10n_ec_payroll.tools.profit_sharing import compute_from_contracts
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestProfitSharing(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ProfitSharing = cls.env["l10n_ec.payroll.profit.sharing"]
        cls.monthly_struct = cls.env.ref(
            "l10n_ec_payroll.l10n_ec_payroll_structure_monthly"
        )
        cls.struct_profit = cls.env.ref(
            "l10n_ec_payroll.l10n_ec_payroll_structure_profit"
        )
        cls.calendar = cls.env.company.resource_calendar_id
        cls.param = cls.env["l10n_ec.payroll.parameter"].get_for_year(
            2026, cls.env.company
        )
        cls.env.company.write({"vat": "1700000019001"})

    def _create_employee(self, name, **contract_vals):
        employee = self.env["hr.employee"].create(
            {
                "name": name,
                "resource_calendar_id": self.calendar.id,
            }
        )
        employee.work_contact_id.write({"vat": "1760999920001"})
        defaults = {
            "name": f"{name} contract",
            "wage": 1200.0,
            "struct_id": self.monthly_struct.id,
            "contract_date_start": date(2026, 1, 1),
            "l10n_ec_hire_date": date(2026, 1, 1),
            "resource_calendar_id": self.calendar.id,
        }
        defaults.update(contract_vals)
        employee.version_id.write(defaults)
        return employee

    def _personal_expense(self, employee, dependents):
        self.env["l10n_ec.payroll.personal.expense"].create(
            {
                "employee_id": employee.id,
                "year": 2026,
                "projected_amount": 1000.0,
                "dependents": dependents,
            }
        )

    def test_seeded_cap_is_off(self):
        # Art. 97.1 cap declared unconstitutional (Sentencia 002-18-SIN-CC).
        self.assertEqual(self.param.profit_sharing_cap_sbu_multiplier, 0)

    def test_core_adapter_matches_three_workers(self):
        """Same scenario as core tests: partial year + cargas on one worker."""
        e_full = self._create_employee("Worker Alpha")
        e_partial = self._create_employee(
            "Worker Beta",
            contract_date_start=date(2026, 7, 1),
            l10n_ec_hire_date=date(2026, 7, 1),
        )
        e_cargas = self._create_employee("Worker Gamma")
        self._personal_expense(e_cargas, 2)

        rows = []
        for employee in (e_full, e_partial, e_cargas):
            contract = employee.version_id
            from ..tools.profit_sharing import (
                commercial_days_in_fiscal_year,
                family_loads_for_employee,
            )

            rows.append(
                (
                    employee,
                    contract,
                    commercial_days_in_fiscal_year(contract, 2026),
                    family_loads_for_employee(employee, 2026),
                )
            )

        result = compute_from_contracts(
            Decimal("100000"),
            rows,
            self.param,
        )
        self.assertEqual(result.pool_total, Decimal("15000.00"))
        self.assertEqual(
            result.total_payable + result.total_cap_excess,
            Decimal("15000.00"),
        )
        by_emp = {int(line.worker_id): line for line in result.lines}
        self.assertEqual(by_emp[e_cargas.id].share_five_percent, Decimal("5000.00"))
        self.assertEqual(by_emp[e_full.id].share_five_percent, Decimal("0.00"))

    def test_archived_employee_who_left_in_year_is_included(self):
        e_left = self._create_employee(
            "Worker Theta", contract_date_end=date(2026, 6, 30)
        )
        e_left.write({"active": False})
        record = self.ProfitSharing.create(
            {
                "company_id": self.env.company.id,
                "fiscal_year": 2026,
                "liquid_profit": 100000.0,
            }
        )
        record.action_compute()
        line = record.line_ids.filtered(lambda ln: ln.employee_id == e_left)
        self.assertEqual(len(line), 1)
        self.assertEqual(line.days_worked, 180)

    def test_compute_and_done_creates_payslips(self):
        e_full = self._create_employee("Worker Delta")
        e_partial = self._create_employee(
            "Worker Epsilon",
            contract_date_start=date(2026, 7, 1),
            l10n_ec_hire_date=date(2026, 7, 1),
        )
        e_cargas = self._create_employee("Worker Zeta")
        self._personal_expense(e_cargas, 1)

        record = self.ProfitSharing.create(
            {
                "company_id": self.env.company.id,
                "fiscal_year": 2026,
                "liquid_profit": 100000.0,
            }
        )
        created = e_full | e_partial | e_cargas
        record.action_compute()
        self.assertEqual(record.state, "computed")
        lines = record.line_ids.filtered(lambda ln: ln.employee_id in created)
        self.assertEqual(len(lines), 3)
        self.assertAlmostEqual(record.pool_total, 15000.0, places=2)
        self.assertAlmostEqual(
            record.total_payable + record.total_cap_excess,
            15000.0,
            places=2,
        )
        record.action_done()
        self.assertEqual(record.state, "done")
        slips = lines.mapped("payslip_id")
        self.assertEqual(len(slips), 3)
        for slip in slips:
            self.assertEqual(slip.struct_id, self.struct_profit)
            net = slip.line_ids.filtered(lambda ln: ln.code == "NET")
            self.assertEqual(len(net), 1)
            line = slip.l10n_ec_profit_sharing_line_id
            self.assertAlmostEqual(net.total, line.payable, places=2)

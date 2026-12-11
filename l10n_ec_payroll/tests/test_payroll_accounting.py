from datetime import date
from decimal import Decimal

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPayrollAccounting(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param(
            "payroll.allow_cancel_payslips", True
        )
        cls.company = cls.env.company
        cls.Payslip = cls.env["hr.payslip"]
        cls.structure = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        cls.calendar = cls.company.resource_calendar_id
        account_env = cls.env["account.account"].sudo().with_company(cls.company)
        cls.expense_account = account_env.search(
            [("account_type", "=", "expense")], limit=1
        )
        cls.payable_account = account_env.search(
            [("account_type", "=", "liability_payable")], limit=1
        )
        cls.iess_payable = account_env.search(
            [("account_type", "=", "liability_current")], limit=1
        )
        if not (cls.expense_account and cls.payable_account and cls.iess_payable):
            raise AssertionError("Chart accounts not found for payroll tests")
        cls.employee = cls.env["hr.employee"].create(
            {
                "name": "Accounting Employee",
                "resource_calendar_id": cls.calendar.id,
            }
        )
        cls.employee.work_contact_id.write({"vat": "1700000035001"})
        cls.employee.version_id.write(
            {
                "name": "EC accounting contract",
                "wage": 1200.0,
                "struct_id": cls.structure.id,
                "contract_date_start": date(2024, 1, 1),
                "l10n_ec_hire_date": date(2024, 1, 1),
                "l10n_ec_thirteenth_monthly": False,
                "l10n_ec_fourteenth_monthly": False,
                "l10n_ec_reserve_fund_monthly": False,
                "resource_calendar_id": cls.calendar.id,
            }
        )
        cls._configure_rule_accounts()

    @classmethod
    def _configure_rule_accounts(cls):
        structure = cls.env.ref("l10n_ec_payroll.l10n_ec_payroll_structure_monthly")
        for rule in structure.rule_ids:
            rule.sudo().with_company(cls.company).write(
                {
                    "l10n_ec_debit_account_id": False,
                    "l10n_ec_credit_account_id": False,
                }
            )
        mapping = {
            "BASIC": (cls.expense_account, cls.payable_account),
            "IESS_PER": (cls.payable_account, cls.iess_payable),
        }
        for code, (debit, credit) in mapping.items():
            rule = structure.rule_ids.filtered(lambda r, c=code: r.code == c)
            rule.sudo().with_company(cls.company).write(
                {
                    "l10n_ec_debit_account_id": debit.id,
                    "l10n_ec_credit_account_id": credit.id,
                }
            )

    def _create_payslip(self):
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
        return payslip

    def _line_total(self, payslip, code):
        line = payslip.line_ids.filtered(lambda ln: ln.code == code)
        self.assertEqual(len(line), 1, f"Missing payslip line {code}")
        return Decimal(str(line.total))

    def test_confirm_creates_balanced_posted_move(self):
        payslip = self._create_payslip()
        basic = self._line_total(payslip, "BASIC")
        iess = abs(self._line_total(payslip, "IESS_PER"))

        payslip.action_payslip_done()
        self.assertEqual(payslip.state, "done")
        move = payslip.l10n_ec_move_id
        self.assertTrue(move)
        self.assertEqual(move.state, "posted")

        debits = sum(move.line_ids.mapped("debit"))
        credits = sum(move.line_ids.mapped("credit"))
        self.assertAlmostEqual(debits, credits, places=2)
        expense_lines = move.line_ids.filtered(
            lambda ln: ln.account_id == self.expense_account
        )
        self.assertAlmostEqual(
            sum(expense_lines.mapped("debit")), float(basic), places=2
        )
        if iess:
            iess_lines = move.line_ids.filtered(
                lambda ln: ln.account_id == self.iess_payable
            )
            self.assertAlmostEqual(
                sum(iess_lines.mapped("credit")), float(iess), places=2
            )

        partner = self.employee.work_contact_id
        payable_lines = move.line_ids.filtered(
            lambda ln: ln.account_id == self.payable_account
        )
        self.assertTrue(all(ln.partner_id == partner for ln in payable_lines))

    def _net_by_account(self, moves):
        nets = {}
        for move in moves:
            for line in move.line_ids:
                account = line.account_id
                nets[account] = nets.get(account, 0.0) + line.debit - line.credit
        return nets

    def test_refund_payslip_nets_payroll_moves_to_zero_per_account(self):
        payslip = self._create_payslip()
        payslip.action_payslip_done()
        payslip.refund_sheet()
        refund = payslip.refunded_id
        self.assertTrue(refund)
        self.assertEqual(refund.state, "done")
        self.assertTrue(refund.credit_note)
        original_move = payslip.l10n_ec_move_id
        refund_move = refund.l10n_ec_move_id
        self.assertTrue(original_move and refund_move)
        nets = self._net_by_account(original_move | refund_move)
        for account, net in nets.items():
            self.assertAlmostEqual(
                net,
                0.0,
                places=2,
                msg=f"Account {account.display_name} net {net}",
            )

    def test_cancel_draft_reconfirm_creates_new_posted_move(self):
        payslip = self._create_payslip()
        payslip.action_payslip_done()
        original_move = payslip.l10n_ec_move_id
        payslip.action_payslip_cancel()
        self.assertFalse(payslip.l10n_ec_move_id)
        payslip.action_payslip_draft()
        payslip.action_payslip_done()
        new_move = payslip.l10n_ec_move_id
        self.assertTrue(new_move)
        self.assertNotEqual(new_move, original_move)
        self.assertEqual(new_move.state, "posted")
        debits = sum(new_move.line_ids.mapped("debit"))
        credits = sum(new_move.line_ids.mapped("credit"))
        self.assertAlmostEqual(debits, credits, places=2)

    def test_cancel_reverses_move(self):
        payslip = self._create_payslip()
        payslip.action_payslip_done()
        move = payslip.l10n_ec_move_id
        payslip.action_payslip_cancel()
        self.assertEqual(payslip.state, "cancel")
        self.assertFalse(payslip.l10n_ec_move_id)
        reversal = self.env["account.move"].search(
            [("reversed_entry_id", "=", move.id)], limit=1
        )
        self.assertTrue(reversal or move.state == "cancel")

    def test_rules_without_accounts_are_skipped(self):
        rule = self.env["hr.salary.rule"].search([("code", "=", "OT50")], limit=1)
        rule.sudo().with_company(self.company).write(
            {
                "l10n_ec_debit_account_id": False,
                "l10n_ec_credit_account_id": False,
            }
        )
        payslip = self._create_payslip()
        payslip.input_line_ids = [
            (
                0,
                0,
                {
                    "name": "OT50H",
                    "code": "OT50H",
                    "amount": 10.0,
                    "contract_id": self.employee.version_id.id,
                },
            )
        ]
        payslip.compute_sheet()
        payslip.action_payslip_done()
        move = payslip.l10n_ec_move_id
        self.assertFalse(
            move.line_ids.filtered(lambda ln: ln.name and "Overtime 50%" in ln.name)
        )

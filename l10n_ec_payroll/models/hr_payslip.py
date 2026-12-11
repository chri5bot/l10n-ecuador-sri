from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError
from sri_ec.payroll.monthly import LineCategory, compute_monthly

from ..tools.accounts import (
    D14_COSTA_PROVISION,
    D14_SIERRA_PROVISION,
)
from ..tools.annual_bonus import (
    accrual_window,
    annual_decimo_amount,
)
from ..tools.income_tax import (
    income_tax_withholding_from_payslip,
)
from ..tools.monthly import monthly_input_from_payslip
from ..tools.settlement import (
    SETTLEMENT_LINE_CODES,
    settlement_line_amount,
)


class HrPayslip(models.Model):
    _inherit = "hr.payslip"

    journal_id = fields.Many2one(
        "account.journal",
        string="Payroll journal",
        domain="[('type', '=', 'general')]",
        copy=False,
        default=lambda self: self.env.company._l10n_ec_ensure_payroll_journal().id,
    )
    l10n_ec_move_id = fields.Many2one(
        "account.move",
        string="Payroll journal entry",
        readonly=True,
        copy=False,
    )
    l10n_ec_payment_year = fields.Integer(
        string="Décimo payment year",
        copy=False,
        help="Calendar year when the annual décimo is paid (accrual rules use this).",
    )
    l10n_ec_payment_deadline = fields.Date(
        string="Décimo payment deadline",
        copy=False,
    )
    l10n_ec_profit_sharing_line_id = fields.Many2one(
        "l10n_ec.payroll.profit.sharing.line",
        string="Profit sharing line",
        copy=False,
        ondelete="set null",
    )
    l10n_ec_is_annual_decimo = fields.Boolean(
        string="Annual décimo payslip",
        compute="_compute_l10n_ec_is_annual_decimo",
    )

    @api.depends("struct_id.code")
    def _compute_l10n_ec_is_annual_decimo(self):
        for payslip in self:
            payslip.l10n_ec_is_annual_decimo = payslip.struct_id.code in (
                "EC_D13",
                "EC_D14",
            )

    def compute_sheet(self):
        cache = {}
        return super(
            HrPayslip, self.with_context(l10n_ec_monthly_cache=cache)
        ).compute_sheet()

    def _l10n_ec_monthly_cache_key(self):
        self.ensure_one()
        return self.id or id(self)

    def _l10n_ec_monthly_result(self):
        """Run the core monthly calculation once per payslip computation."""
        self.ensure_one()
        cache = self.env.context.get("l10n_ec_monthly_cache")
        key = self._l10n_ec_monthly_cache_key()
        if cache is not None:
            if key not in cache:
                cache[key] = compute_monthly(monthly_input_from_payslip(self))
            return cache[key]
        return compute_monthly(monthly_input_from_payslip(self))

    def _l10n_ec_income_tax_withheld(self):
        self.ensure_one()
        return income_tax_withholding_from_payslip(self)

    def _l10n_ec_annual_decimo_kind(self):
        self.ensure_one()
        code = self.struct_id.code
        if code == "EC_D13":
            return "thirteenth"
        if code == "EC_D14":
            return "fourteenth"
        return None

    def _l10n_ec_is_settlement(self):
        self.ensure_one()
        return self.struct_id.code == "EC_SETTLEMENT"

    def _l10n_ec_is_profit_sharing(self):
        self.ensure_one()
        return self.struct_id.code == "EC_PROFIT"

    def _l10n_ec_profit_sharing_line_amount(self, code):
        self.ensure_one()
        line = self.l10n_ec_profit_sharing_line_id
        if not line:
            return 0.0
        mapping = {
            "PROFIT_10": float(line.share_ten_percent),
            "PROFIT_5": float(line.share_five_percent),
            "PROFIT": float(line.payable),
            "NET": float(line.payable),
        }
        return mapping.get(code, 0.0)

    def _l10n_ec_annual_line_amount(self, code):
        self.ensure_one()
        kind = self._l10n_ec_annual_decimo_kind()
        if not kind:
            return 0.0
        amount = float(annual_decimo_amount(self, kind))
        if code in ("D13", "D14"):
            return amount
        if code == "NET":
            return amount
        return 0.0

    def _l10n_ec_monthly_line_amount(self, code):
        """Amount for salary rule ``code`` (deductions returned negative for Odoo)."""
        self.ensure_one()
        if self._l10n_ec_is_settlement():
            if code in SETTLEMENT_LINE_CODES:
                return settlement_line_amount(self, code)
            return 0.0
        if self._l10n_ec_is_profit_sharing():
            return self._l10n_ec_profit_sharing_line_amount(code)
        kind = self._l10n_ec_annual_decimo_kind()
        if kind:
            return self._l10n_ec_annual_line_amount(code)
        if code == "INC_TAX":
            return -float(self._l10n_ec_income_tax_withheld())
        result = self._l10n_ec_monthly_result()
        if code == "NET":
            return float(result.net_pay - self._l10n_ec_income_tax_withheld())
        line = result.lines_by_code.get(code)
        if not line:
            return 0.0
        amount = float(line.amount)
        if line.category == LineCategory.DEDUCTION:
            return -amount
        return amount

    def action_payslip_done(self):
        res = super().action_payslip_done()
        for payslip in self.filtered(
            lambda slip: slip.state == "done" and not slip._l10n_ec_has_active_move()
        ):
            payslip._l10n_ec_create_account_move()
        return res

    def action_payslip_cancel(self):
        for payslip in self:
            move = payslip.l10n_ec_move_id
            if move and move.state == "posted":
                move.sudo()._reverse_moves(cancel=True)
            elif move and move.state == "draft":
                move.sudo().button_cancel()
            payslip.l10n_ec_move_id = False
        return super().action_payslip_cancel()

    def _l10n_ec_has_active_move(self):
        self.ensure_one()
        move = self.l10n_ec_move_id
        if not move or move.state != "posted":
            return False
        reversed_count = self.env["account.move"].search_count(
            [
                ("reversed_entry_id", "=", move.id),
                ("state", "=", "posted"),
            ]
        )
        return not reversed_count

    def _l10n_ec_payroll_partner(self):
        self.ensure_one()
        return self.employee_id.work_contact_id

    def _l10n_ec_account_for_d14_region(self, account):
        """Swap the sierra décimo cuarto provision for the costa one.

        The salary rule stores 2105010103. Costa and Galápagos contracts post
        2105010104 instead, and only when the rule still uses that sierra account.
        """
        self.ensure_one()
        if not account:
            return account
        if account.with_company(self.company_id).code != D14_SIERRA_PROVISION:
            return account
        if self.contract_id.l10n_ec_region != "costa_galapagos":
            return account
        costa = (
            self.env["account.account"]
            .with_company(self.company_id)
            .search([("code", "=", D14_COSTA_PROVISION)], limit=1)
        )
        return costa or account

    def _l10n_ec_move_line_label(self, account_id, rule_ids):
        self.ensure_one()
        rules = self.env["hr.salary.rule"].browse(list(rule_ids))
        if len(rules) == 1:
            return rules.name
        account = self.env["account.account"].browse(account_id)
        return account.name or self.name

    def _l10n_ec_create_account_move(self):
        self.ensure_one()
        if self._l10n_ec_has_active_move():
            return self.l10n_ec_move_id
        if self.l10n_ec_move_id:
            self.l10n_ec_move_id = False
        journal = self.journal_id or self.company_id._l10n_ec_ensure_payroll_journal()
        partner = self._l10n_ec_payroll_partner()
        balance = defaultdict(float)
        contributors = defaultdict(set)

        company = self.company_id
        for line in self.line_ids:
            rule = line.salary_rule_id.sudo().with_company(company)
            debit_account = self._l10n_ec_account_for_d14_region(
                rule.l10n_ec_debit_account_id
            )
            credit_account = self._l10n_ec_account_for_d14_region(
                rule.l10n_ec_credit_account_id
            )
            if not debit_account or not credit_account:
                continue
            amount = abs(line.total)
            if amount < 1e-9:
                continue
            debit_acc, credit_acc = debit_account, credit_account
            if self.credit_note:
                debit_acc, credit_acc = credit_acc, debit_acc
            partner_id = partner.id if partner else False
            balance[(debit_acc.id, partner_id)] += amount
            balance[(credit_acc.id, partner_id)] -= amount
            contributors[(debit_acc.id, partner_id)].add(rule.id)
            contributors[(credit_acc.id, partner_id)].add(rule.id)

        if not balance:
            return self.env["account.move"]

        move_lines = []
        for (account_id, partner_id), net in balance.items():
            if abs(net) < 1e-9:
                continue
            vals = {
                "name": self._l10n_ec_move_line_label(
                    account_id, contributors[(account_id, partner_id)]
                ),
                "account_id": account_id,
                "partner_id": partner_id,
            }
            if net > 0:
                vals["debit"] = net
                vals["credit"] = 0.0
            else:
                vals["debit"] = 0.0
                vals["credit"] = -net
            move_lines.append((0, 0, vals))

        move = self.env["account.move"].create(
            {
                "ref": self.number or self.name,
                "journal_id": journal.id,
                "date": self.date_to,
                "line_ids": move_lines,
            }
        )
        debit_sum = sum(move.line_ids.mapped("debit"))
        credit_sum = sum(move.line_ids.mapped("credit"))
        diff = debit_sum - credit_sum
        rounding_account = self.company_id.l10n_ec_payroll_rounding_account_id
        if abs(diff) >= 0.01:
            if not rounding_account:
                raise UserError(
                    self.env._(
                        "Payroll entry for %(payslip)s is out of balance by "
                        "%(amount).2f; set a payroll rounding account on the "
                        "company.",
                        payslip=self.display_name,
                        amount=diff,
                    )
                )
            move.write(
                {
                    "line_ids": [
                        (
                            0,
                            0,
                            {
                                "name": self.env._("Payroll rounding"),
                                "account_id": rounding_account.id,
                                "debit": max(0.0, -diff),
                                "credit": max(0.0, diff),
                            },
                        )
                    ]
                }
            )
        move.action_post()
        self.l10n_ec_move_id = move.id
        return move

    def _l10n_ec_commercial_days(self):
        self.ensure_one()
        kind = self._l10n_ec_annual_decimo_kind()
        if kind == "fourteenth":
            from ..tools.annual_bonus import (
                accrual_days_for_fourteenth,
            )

            contract = self.contract_id
            param = self.env["l10n_ec.payroll.parameter"].get_for_year(
                self.l10n_ec_payment_year, self.company_id
            )
            accrual_start, accrual_end, _deadline = accrual_window(
                kind, contract, self.l10n_ec_payment_year, param
            )
            return accrual_days_for_fourteenth(
                self, contract, accrual_start, accrual_end
            )
        if kind == "thirteenth":
            return 0
        return monthly_input_from_payslip(self).worked_days

    def _l10n_ec_iess_base_amount(self):
        self.ensure_one()
        kind = self._l10n_ec_annual_decimo_kind()
        if kind == "thirteenth":
            from ..tools.annual_bonus import (
                sum_iess_base_in_accrual,
            )

            contract = self.contract_id
            param = self.env["l10n_ec.payroll.parameter"].get_for_year(
                self.l10n_ec_payment_year, self.company_id
            )
            accrual_start, accrual_end, _deadline = accrual_window(
                kind, contract, self.l10n_ec_payment_year, param
            )
            total = sum_iess_base_in_accrual(
                self,
                self.employee_id,
                self.company_id,
                accrual_start,
                accrual_end,
            )
            return float(total)
        line = self.line_ids.filtered(lambda ln: ln.code == "IESS_BASE")
        if line:
            return abs(line.total)
        result = self._l10n_ec_monthly_result()
        base_line = result.lines_by_code.get("IESS_BASE")
        return float(base_line.amount) if base_line else 0.0

    def _l10n_ec_rol_earning_lines(self):
        self.ensure_one()
        return self.line_ids.filtered(
            lambda ln: (
                ln.category_id.code == "EC_ALW"
                and ln.salary_rule_id.appears_on_payslip
                and abs(ln.total) >= 1e-9
            )
        )

    def _l10n_ec_rol_deduction_lines(self):
        self.ensure_one()
        return self.line_ids.filtered(
            lambda ln: ln.category_id.code == "EC_DED" and abs(ln.total) >= 1e-9
        )

    def _l10n_ec_rol_footer_lines(self):
        self.ensure_one()
        return self.line_ids.filtered(
            lambda ln: (
                ln.category_id.code in ("EC_EMP", "EC_PROV") and abs(ln.total) >= 1e-9
            )
        )

    def _l10n_ec_rol_earnings_total(self):
        return sum(self._l10n_ec_rol_earning_lines().mapped("total"))

    def _l10n_ec_rol_deductions_total(self):
        return sum(abs(v) for v in self._l10n_ec_rol_deduction_lines().mapped("total"))

    def _l10n_ec_rol_net_amount(self):
        self.ensure_one()
        net = self.line_ids.filtered(lambda ln: ln.code == "NET")
        return net.total if net else 0.0

    def _l10n_ec_employee_identification(self):
        self.ensure_one()
        partner = self.employee_id.work_contact_id
        return partner.vat if partner else ""

    def _l10n_ec_rol_labels(self):
        """Translated labels for the rol de pagos report (English source strings)."""
        self.ensure_one()
        return {
            "title": self.env._("Payroll slip"),
            "company": self.env._("Company:"),
            "tax_id": self.env._("Tax ID:"),
            "employee": self.env._("Employee:"),
            "identification": self.env._("Identification:"),
            "job": self.env._("Job:"),
            "period": self.env._("Period:"),
            "days_worked": self.env._("Days worked:"),
            "iess_base": self.env._("IESS base:"),
            "earnings": self.env._("Earnings"),
            "deductions": self.env._("Deductions"),
            "concept": self.env._("Concept"),
            "amount": self.env._("Amount"),
            "total_earnings": self.env._("Total earnings"),
            "total_deductions": self.env._("Total deductions"),
            "net_pay": self.env._("Net amount to receive"),
            "footer_title": self.env._(
                "Employer contributions and provisions (informational)"
            ),
            "signature": self.env._("Received in agreement"),
        }

    def _l10n_ec_employee_job_name(self):
        self.ensure_one()
        job = self.employee_id.job_id or self.contract_id.job_id
        return job.name if job else ""

    def _l10n_ec_finiquito_labels(self):
        self.ensure_one()
        return {
            "title": self.env._("Draft acta de finiquito"),
            "draft_notice": self.env._(
                "DRAFT — This document must be registered in the MDT SUT system "
                "before it has legal effect."
            ),
            "company": self.env._("Employer:"),
            "employee": self.env._("Employee:"),
            "identification": self.env._("Identification:"),
            "hire_date": self.env._("Hire date:"),
            "exit_date": self.env._("Exit date:"),
            "exit_cause": self.env._("Exit cause:"),
            "concept": self.env._("Concept"),
            "amount": self.env._("Amount"),
            "total": self.env._("Total to pay"),
            "employer_signature": self.env._("Employer signature"),
            "employee_signature": self.env._("Employee signature"),
        }

    def _l10n_ec_settlement_exit_cause_label(self):
        self.ensure_one()
        contract = self.contract_id
        if not contract:
            return ""
        selection = dict(
            contract._fields["l10n_ec_settlement_exit_cause"]._description_selection(
                contract.env
            )
        )
        return selection.get(contract.l10n_ec_settlement_exit_cause, "")

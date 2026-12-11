import calendar
from datetime import date
from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..tools.profit_sharing import (
    commercial_days_in_fiscal_year,
    compute_from_contracts,
    family_loads_for_employee,
    fiscal_year_bounds,
)


class L10nEcPayrollProfitSharing(models.Model):
    _name = "l10n_ec.payroll.profit.sharing"
    _description = "Worker profit sharing (utilidades)"
    _order = "fiscal_year desc, id desc"

    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    fiscal_year = fields.Integer(string="Fiscal year", required=True, index=True)
    liquid_profit = fields.Float(
        string="Liquid profit (USD)",
        digits=(16, 2),
        required=True,
        help="Taxable liquid profit for the fiscal year (from accounting / Form 104).",
    )
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("computed", "Computed"),
            ("done", "Done"),
        ],
        default="draft",
        required=True,
        readonly=True,
        string="Status",
    )
    line_ids = fields.One2many(
        "l10n_ec.payroll.profit.sharing.line",
        "profit_sharing_id",
        string="Workers",
    )
    payment_deadline = fields.Date(string="Payment deadline", readonly=True)
    pool_total = fields.Monetary(
        string="Profit-sharing pool",
        currency_field="currency_id",
        readonly=True,
    )
    total_payable = fields.Monetary(
        string="Total to pay",
        currency_field="currency_id",
        readonly=True,
    )
    total_cap_excess = fields.Monetary(
        string="Cap excess (IESS)",
        currency_field="currency_id",
        readonly=True,
    )
    currency_id = fields.Many2one(
        "res.currency",
        related="company_id.currency_id",
        readonly=True,
    )

    _year_company_unique = models.Constraint(
        "UNIQUE(fiscal_year, company_id)",
        "Only one profit sharing record per company and fiscal year.",
    )

    @api.constrains("liquid_profit", "fiscal_year")
    def _check_values(self):
        for record in self:
            if record.liquid_profit < 0:
                raise ValidationError(self.env._("Liquid profit must not be negative."))
            if record.fiscal_year < 2000:
                raise ValidationError(self.env._("Fiscal year is out of range."))

    def _parameter_for_year(self):
        self.ensure_one()
        return self.env["l10n_ec.payroll.parameter"].get_for_year(
            self.fiscal_year, self.company_id
        )

    def _payment_deadline_from_param(self, param):
        self.ensure_one()
        payment_year = self.fiscal_year + 1
        month = param.profit_sharing_payment_month
        day = min(
            param.profit_sharing_payment_day,
            calendar.monthrange(payment_year, month)[1],
        )
        return date(payment_year, month, day)

    def _eligible_contracts(self):
        """Current ``hr.version`` per employee overlapping the fiscal year."""
        self.ensure_one()
        year_start, year_end = fiscal_year_bounds(self.fiscal_year)
        # Include employees archived after leaving during the year.
        Employee = self.env["hr.employee"].with_context(active_test=False)
        contracts = self.env["hr.version"]
        for employee in Employee.search([("company_id", "=", self.company_id.id)]):
            contract = employee.version_id
            if not contract or contract.company_id != self.company_id:
                continue
            start = contract.contract_date_start
            if not start or start > year_end:
                continue
            end = contract.contract_date_end or contract.l10n_ec_exit_date or None
            if end and end < year_start:
                continue
            contracts |= contract
        return contracts

    def action_compute(self):
        for record in self:
            if record.state == "done":
                raise UserError(
                    self.env._("Cannot recompute a done profit sharing record.")
                )
            param = record._parameter_for_year()
            record.payment_deadline = record._payment_deadline_from_param(param)
            worker_rows = []
            Employee = record.env["hr.employee"].with_context(active_test=False)
            for contract in record._eligible_contracts():
                employee = Employee.search([("version_id", "=", contract.id)], limit=1)
                if not employee:
                    continue
                days = commercial_days_in_fiscal_year(contract, record.fiscal_year)
                if days <= 0:
                    continue
                loads = family_loads_for_employee(employee, record.fiscal_year)
                worker_rows.append((employee, contract, days, loads))

            if not worker_rows:
                raise UserError(
                    self.env._(
                        "No workers with days in fiscal year %(year)s.",
                        year=record.fiscal_year,
                    )
                )

            result = compute_from_contracts(
                Decimal(str(record.liquid_profit)),
                worker_rows,
                param,
            )
            by_employee = {int(line.worker_id): line for line in result.lines}
            commands = [(5, 0, 0)]
            for employee, contract, days, loads in worker_rows:
                core_line = by_employee[employee.id]
                commands.append(
                    (
                        0,
                        0,
                        {
                            "employee_id": employee.id,
                            "contract_id": contract.id,
                            "days_worked": days,
                            "family_loads": loads,
                            "share_ten_percent": core_line.share_ten_percent,
                            "share_five_percent": core_line.share_five_percent,
                            "total_before_cap": core_line.total_before_cap,
                            "cap_excess": core_line.cap_excess,
                            "payable": core_line.payable,
                        },
                    )
                )
            record.write(
                {
                    "line_ids": commands,
                    "pool_total": result.pool_total,
                    "total_payable": result.total_payable,
                    "total_cap_excess": result.total_cap_excess,
                    "state": "computed",
                }
            )
        return True

    def action_done(self):
        Payslip = self.env["hr.payslip"]
        structure = self.env.ref(
            "l10n_ec_payroll.l10n_ec_payroll_structure_profit",
            raise_if_not_found=False,
        )
        if not structure:
            raise UserError(
                self.env._("Profit sharing salary structure is not installed.")
            )
        year_start, year_end = None, None
        for record in self:
            if record.state != "computed":
                raise UserError(
                    self.env._("Compute profit sharing before marking done.")
                )
            year_start, year_end = fiscal_year_bounds(record.fiscal_year)
            for line in record.line_ids:
                if line.payslip_id and line.payslip_id.state != "cancel":
                    continue
                slip = Payslip.create(
                    {
                        "employee_id": line.employee_id.id,
                        "contract_id": line.contract_id.id,
                        "struct_id": structure.id,
                        "company_id": record.company_id.id,
                        "date_from": year_start,
                        "date_to": year_end,
                        "l10n_ec_profit_sharing_line_id": line.id,
                        "l10n_ec_payment_deadline": record.payment_deadline,
                    }
                )
                slip.compute_sheet()
                line.payslip_id = slip.id
            record.state = "done"
        return True

    def action_reset_draft(self):
        for record in self.filtered(lambda r: r.state != "done"):
            record.write({"state": "draft", "line_ids": [(5, 0, 0)]})
        return True


class L10nEcPayrollProfitSharingLine(models.Model):
    _name = "l10n_ec.payroll.profit.sharing.line"
    _description = "Profit sharing line per worker"
    _order = "employee_id"

    profit_sharing_id = fields.Many2one(
        "l10n_ec.payroll.profit.sharing",
        required=True,
        ondelete="cascade",
        index=True,
    )
    employee_id = fields.Many2one("hr.employee", required=True, index=True)
    contract_id = fields.Many2one("hr.version", required=True, ondelete="restrict")
    days_worked = fields.Integer(string="Days worked", required=True)
    family_loads = fields.Integer(string="Family loads (cargas)")
    share_ten_percent = fields.Monetary(
        string="10% share",
        currency_field="currency_id",
        readonly=True,
    )
    share_five_percent = fields.Monetary(
        string="5% share",
        currency_field="currency_id",
        readonly=True,
    )
    total_before_cap = fields.Monetary(
        string="Total before cap",
        currency_field="currency_id",
        readonly=True,
    )
    cap_excess = fields.Monetary(
        string="Cap excess",
        currency_field="currency_id",
        readonly=True,
    )
    payable = fields.Monetary(
        string="Amount to pay",
        currency_field="currency_id",
        readonly=True,
    )
    payslip_id = fields.Many2one(
        "hr.payslip",
        string="Payslip",
        readonly=True,
        copy=False,
    )
    currency_id = fields.Many2one(
        related="profit_sharing_id.currency_id",
        readonly=True,
    )

    _employee_profit_sharing_unique = models.Constraint(
        "UNIQUE(profit_sharing_id, employee_id)",
        "Each employee appears once per profit sharing record.",
    )

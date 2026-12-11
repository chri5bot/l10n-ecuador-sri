from datetime import date

from odoo import fields, models
from odoo.exceptions import UserError

from ..tools.annual_bonus import accrual_window


class L10nEcPayrollAnnualDecimoWizard(models.TransientModel):
    _name = "l10n_ec.payroll.annual.decimo.wizard"
    _description = "Generate annual décimo payslips"

    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
    )
    payment_year = fields.Integer(
        string="Payment year",
        required=True,
        default=lambda self: date.today().year,
    )
    decimo_kind = fields.Selection(
        selection=[
            ("thirteenth", "Thirteenth salary (décimo tercero)"),
            ("fourteenth", "Fourteenth salary (décimo cuarto)"),
        ],
        string="Décimo",
        required=True,
        default="thirteenth",
    )
    payslip_ids = fields.Many2many("hr.payslip", readonly=True)

    def _structure_for_kind(self):
        self.ensure_one()
        xmlid = (
            "l10n_ec_payroll.l10n_ec_payroll_structure_d13"
            if self.decimo_kind == "thirteenth"
            else "l10n_ec_payroll.l10n_ec_payroll_structure_d14"
        )
        structure = self.env.ref(xmlid, raise_if_not_found=False)
        if not structure:
            raise UserError(
                self.env._("Annual décimo salary structure is not installed.")
            )
        return structure

    def _eligible_contracts(self):
        self.ensure_one()
        Version = self.env["hr.version"]
        param = self.env["l10n_ec.payroll.parameter"].get_for_year(
            self.payment_year, self.company_id
        )
        domain = [("company_id", "=", self.company_id.id)]
        if self.decimo_kind == "thirteenth":
            domain.append(("l10n_ec_thirteenth_monthly", "=", False))
        else:
            domain.append(("l10n_ec_fourteenth_monthly", "=", False))

        eligible = Version.browse()
        for contract in Version.search(domain):
            accrual_start, accrual_end, _deadline = accrual_window(
                self.decimo_kind,
                contract,
                self.payment_year,
                param,
            )
            if (
                contract.contract_date_start
                and contract.contract_date_start > accrual_end
            ):
                continue
            if (
                contract.contract_date_end
                and contract.contract_date_end < accrual_start
            ):
                continue
            eligible |= contract
        return eligible

    def action_generate_payslips(self):
        self.ensure_one()
        structure = self._structure_for_kind()
        param = self.env["l10n_ec.payroll.parameter"].get_for_year(
            self.payment_year, self.company_id
        )
        contracts = self._eligible_contracts()
        if not contracts:
            raise UserError(
                self.env._(
                    "No eligible employees found for %(kind)s in %(year)s.",
                    kind=dict(self._fields["decimo_kind"].selection).get(
                        self.decimo_kind
                    ),
                    year=self.payment_year,
                )
            )

        Payslip = self.env["hr.payslip"]
        created = Payslip.browse()
        Employee = self.env["hr.employee"]
        for contract in contracts:
            employee = Employee.search([("version_id", "=", contract.id)], limit=1)
            if not employee:
                continue
            accrual_start, accrual_end, deadline = accrual_window(
                self.decimo_kind,
                contract,
                self.payment_year,
                param,
            )
            existing = Payslip.search(
                [
                    ("employee_id", "=", employee.id),
                    ("struct_id", "=", structure.id),
                    ("l10n_ec_payment_year", "=", self.payment_year),
                    ("state", "!=", "cancel"),
                ],
                limit=1,
            )
            if existing:
                continue
            slip = Payslip.create(
                {
                    "employee_id": employee.id,
                    "contract_id": contract.id,
                    "struct_id": structure.id,
                    "company_id": self.company_id.id,
                    "date_from": accrual_start,
                    "date_to": accrual_end,
                    "l10n_ec_payment_year": self.payment_year,
                    "l10n_ec_payment_deadline": deadline,
                }
            )
            slip.compute_sheet()
            created |= slip

        self.payslip_ids = created
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Annual décimo payslips"),
            "res_model": "hr.payslip",
            "view_mode": "list,form",
            "domain": [("id", "in", created.ids)],
        }

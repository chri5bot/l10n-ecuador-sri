import base64
from datetime import date

from odoo import fields, models
from odoo.exceptions import UserError
from sri_ec.payroll.annual_reports import build_rdep_xml

from ..tools.annual_reports import annual_report_rows


class L10nEcPayrollSriAnnualWizard(models.TransientModel):
    _name = "l10n_ec.payroll.sri.annual.wizard"
    _description = "SRI annual reports"

    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
    )
    year = fields.Integer(
        required=True,
        default=lambda self: date.today().year,
    )
    delivery_date = fields.Date(
        string="Delivery date",
        required=True,
        default=lambda self: date.today(),
    )
    withholding_total = fields.Float(
        string="Income tax withheld",
        digits=(16, 2),
        readonly=True,
    )
    line_ids = fields.One2many(
        "l10n_ec.payroll.sri.annual.line",
        "wizard_id",
        string="Employees",
        readonly=True,
    )
    rdep_file = fields.Binary(string="RDEP file", readonly=True)
    rdep_filename = fields.Char(readonly=True)

    def action_compute(self):
        self.ensure_one()
        if self.year < 2004:
            raise UserError(self.env._("Year must be 2004 or later."))
        try:
            report, pairs = annual_report_rows(self.company_id, self.year)
        except ValueError as error:
            raise UserError(str(error)) from error
        if not pairs:
            raise UserError(self.env._("No done payslips for this company and year."))
        xml = build_rdep_xml(report)
        self.line_ids.unlink()
        Line = self.env["l10n_ec.payroll.sri.annual.line"]
        for employee, summary in pairs:
            Line.create(_line_vals(self, employee, summary))
        self.write(
            {
                "withholding_total": float(report.withholding_total),
                "rdep_file": base64.b64encode(xml),
                "rdep_filename": f"RDEP_{report.ruc}_{self.year}.xml",
            }
        )
        return True

    def action_download_rdep(self):
        self.ensure_one()
        if not self.rdep_file:
            self.action_compute()
        attachment = self.env["ir.attachment"].create(
            {
                "name": self.rdep_filename or f"RDEP_{self.year}.xml",
                "type": "binary",
                "datas": self.rdep_file,
                "mimetype": "application/xml",
                "res_model": self._name,
                "res_id": self.id,
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attachment.id}?download=true",
            "target": "self",
            "res_id": attachment.id,
        }

    def action_print_form_107(self):
        self.ensure_one()
        if not self.line_ids:
            self.action_compute()
        return self.env.ref("l10n_ec_payroll.action_report_form_107").report_action(
            self.line_ids
        )


def _line_vals(wizard, employee, summary):
    expenses = summary.personal_expenses
    return {
        "wizard_id": wizard.id,
        "employee_id": employee.id,
        "employee_name": f"{summary.last_names} {summary.first_names}",
        "identification": summary.identification,
        "suel_sal": float(summary.suel_sal),
        "other_taxable": float(summary.other_taxable),
        "profit_sharing": float(summary.profit_sharing),
        "other_employer_taxable": float(summary.other_employer_taxable),
        "thirteenth": float(summary.thirteenth),
        "fourteenth": float(summary.fourteenth),
        "reserve_fund": float(summary.reserve_fund),
        "other_exempt": float(summary.other_exempt),
        "personal_iess": float(summary.personal_iess),
        "other_employer_iess": float(summary.other_employer_iess),
        "expense_housing": float(expenses.housing),
        "expense_tourism": float(expenses.tourism),
        "expense_health": float(expenses.health),
        "expense_education": float(expenses.education_art_culture),
        "expense_food": float(expenses.food),
        "expense_clothing": float(expenses.clothing),
        "disability_exemption": float(summary.disability_exemption),
        "senior_exemption": float(summary.senior_exemption),
        "tax_assumed_income": float(summary.tax_assumed_income),
        "taxable_base": float(summary.taxable_base),
        "income_tax_caused": float(summary.income_tax_caused),
        "personal_expense_rebate": float(summary.personal_expense_rebate),
        "tax_after_rebate": float(summary.tax_after_rebate),
        "other_employer_withheld": float(summary.other_employer_withheld),
        "tax_assumed_withheld": float(summary.tax_assumed_withheld),
        "income_tax_withheld": float(summary.income_tax_withheld),
        "taxable_with_this_employer": float(summary.taxable_with_this_employer),
    }


class L10nEcPayrollSriAnnualLine(models.TransientModel):
    _name = "l10n_ec.payroll.sri.annual.line"
    _description = "SRI annual report line"
    _order = "employee_name, id"

    wizard_id = fields.Many2one(
        "l10n_ec.payroll.sri.annual.wizard",
        required=True,
        ondelete="cascade",
    )
    employee_id = fields.Many2one("hr.employee", required=True)
    employee_name = fields.Char(string="Employee name", required=True)
    identification = fields.Char(required=True)
    suel_sal = fields.Float(string="Wages and salaries", digits=(16, 2))
    other_taxable = fields.Float(digits=(16, 2))
    profit_sharing = fields.Float(digits=(16, 2))
    other_employer_taxable = fields.Float(digits=(16, 2))
    thirteenth = fields.Float(string="Thirteenth salary", digits=(16, 2))
    fourteenth = fields.Float(digits=(16, 2))
    reserve_fund = fields.Float(digits=(16, 2))
    other_exempt = fields.Float(digits=(16, 2))
    personal_iess = fields.Float(string="Personal IESS", digits=(16, 2))
    other_employer_iess = fields.Float(digits=(16, 2))
    expense_housing = fields.Float(digits=(16, 2))
    expense_tourism = fields.Float(digits=(16, 2))
    expense_health = fields.Float(digits=(16, 2))
    expense_education = fields.Float(digits=(16, 2))
    expense_food = fields.Float(digits=(16, 2))
    expense_clothing = fields.Float(digits=(16, 2))
    disability_exemption = fields.Float(digits=(16, 2))
    senior_exemption = fields.Float(digits=(16, 2))
    tax_assumed_income = fields.Float(digits=(16, 2))
    taxable_base = fields.Float(digits=(16, 2))
    income_tax_caused = fields.Float(digits=(16, 2))
    personal_expense_rebate = fields.Float(digits=(16, 2))
    tax_after_rebate = fields.Float(digits=(16, 2))
    other_employer_withheld = fields.Float(digits=(16, 2))
    tax_assumed_withheld = fields.Float(digits=(16, 2))
    income_tax_withheld = fields.Float(string="Income tax withheld", digits=(16, 2))
    taxable_with_this_employer = fields.Float(digits=(16, 2))

    def _l10n_ec_money(self, amount):
        return f"{amount:.2f}"

    def _l10n_ec_form_107_labels(self):
        self.ensure_one()
        return {
            "title": self.env._("Income tax withholding certificate (Form 107)"),
            "year": self.env._("Fiscal year"),
            "delivery": self.env._("Delivery date"),
            "employer_ruc": self.env._("Employer RUC"),
            "employer_name": self.env._("Employer name"),
            "employee": self.env._("Employee"),
            "identification": self.env._("Identification"),
            "box": self.env._("Box"),
            "concept": self.env._("Concept"),
            "amount": self.env._("Amount"),
        }

    def _l10n_ec_form_107_rows(self):
        self.ensure_one()
        return [
            ("301", self.env._("Wages taxed for social security"), self.suel_sal),
            (
                "303",
                self.env._("Other taxed income outside social security"),
                self.other_taxable,
            ),
            ("305", self.env._("Profit sharing"), self.profit_sharing),
            (
                "307",
                self.env._("Taxed income from other employers"),
                self.other_employer_taxable,
            ),
            ("311", self.env._("Thirteenth salary"), self.thirteenth),
            ("313", self.env._("Fourteenth salary"), self.fourteenth),
            ("315", self.env._("Reserve fund"), self.reserve_fund),
            ("317", self.env._("Other employment income not taxed"), self.other_exempt),
            (
                "351",
                self.env._("Personal social security with this employer"),
                self.personal_iess,
            ),
            (
                "353",
                self.env._("Personal social security with other employers"),
                self.other_employer_iess,
            ),
            ("361", self.env._("Personal expenses, housing"), self.expense_housing),
            ("362", self.env._("Personal expenses, tourism"), self.expense_tourism),
            ("363", self.env._("Personal expenses, health"), self.expense_health),
            (
                "365",
                self.env._("Personal expenses, education, art and culture"),
                self.expense_education,
            ),
            ("367", self.env._("Personal expenses, food"), self.expense_food),
            ("369", self.env._("Personal expenses, clothing"), self.expense_clothing),
            ("371", self.env._("Disability exemption"), self.disability_exemption),
            ("373", self.env._("Senior exemption"), self.senior_exemption),
            (
                "381",
                self.env._("Income tax assumed by this employer"),
                self.tax_assumed_income,
            ),
            ("399", self.env._("Taxable base"), self.taxable_base),
            ("401", self.env._("Income tax caused"), self.income_tax_caused),
            (
                "402",
                self.env._("Personal expense rebate"),
                self.personal_expense_rebate,
            ),
            (
                "403",
                self.env._("Income tax after the personal expense rebate"),
                self.tax_after_rebate,
            ),
            (
                "404",
                self.env._("Tax withheld and assumed by other employers"),
                self.other_employer_withheld,
            ),
            (
                "405",
                self.env._("Tax assumed by this employer"),
                self.tax_assumed_withheld,
            ),
            (
                "407",
                self.env._("Income tax withheld by this employer"),
                self.income_tax_withheld,
            ),
            (
                "349",
                self.env._("Taxed income with this employer"),
                self.taxable_with_this_employer,
            ),
        ]

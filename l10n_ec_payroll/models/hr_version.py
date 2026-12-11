from odoo import api, fields, models
from odoo.exceptions import UserError

from ..tools.service import (
    reserve_fund_applies as core_reserve_fund_applies,
)


class HrVersion(models.Model):
    _inherit = "hr.version"

    l10n_ec_region = fields.Selection(
        selection=[
            ("sierra_amazonia", "Sierra and Amazonía"),
            ("costa_galapagos", "Coast and Galápagos"),
        ],
        string="Ecuador region",
        required=True,
        default="sierra_amazonia",
        help="Region for the décimo cuarto payment period.",
    )
    l10n_ec_thirteenth_monthly = fields.Boolean(
        string="Pay décimo tercero monthly",
        default=False,
        help="If unchecked, décimo tercero is accumulated and paid annually.",
    )
    l10n_ec_fourteenth_monthly = fields.Boolean(
        string="Pay décimo cuarto monthly",
        default=False,
        help="If unchecked, décimo cuarto is accumulated and paid by region.",
    )
    l10n_ec_reserve_fund_monthly = fields.Boolean(
        string="Pay reserve fund monthly",
        default=False,
        help="If unchecked, fondos de reserva are deposited with the IESS.",
    )
    l10n_ec_hire_date = fields.Date(
        string="Hire date (Ecuador)",
        help=(
            "Date used for seniority rules when earlier contracts exist "
            "with the same employer."
        ),
    )
    l10n_ec_iess_sector_code = fields.Char(
        string="IESS sector code",
        help="IESS código sectorial for this contract.",
    )
    l10n_ec_exit_date = fields.Date(
        string="Exit date",
        help="Last day of employment for settlement and IESS SAL files.",
    )
    l10n_ec_settlement_exit_cause = fields.Selection(
        selection=[
            ("voluntary_resignation", "Voluntary resignation"),
            ("employee_desahucio", "Desahucio by employee"),
            ("employer_desahucio", "Desahucio by employer"),
            ("dismissal_without_cause", "Dismissal without cause"),
            ("mutual_agreement", "Mutual agreement"),
            ("fixed_term_or_project_end", "End of fixed-term contract or project"),
            ("visto_bueno", "Visto bueno"),
            ("death", "Death"),
            ("other", "Other"),
        ],
        string="Settlement exit cause",
        help="Determines indemnities in the final settlement (liquidación de haberes).",
    )
    l10n_ec_vacation_days_taken = fields.Float(
        string="Vacation days taken",
        digits=(16, 2),
        help="Total vacation days already used (for unused vacation compensation).",
    )
    l10n_ec_iess_exit_cause = fields.Selection(
        selection=[
            ("T", "Contract termination"),
            ("V", "Voluntary resignation"),
            ("B", "Mutual agreement"),
            ("R", "Unilateral dismissal"),
            ("S", "Position suppression"),
            ("D", "Position removal"),
            ("I", "Permanent disability"),
            ("F", "Death"),
            ("A", "Voluntary abandonment"),
        ],
        string="IESS exit cause",
        help="Causa de salida for IESS SAL batch files.",
    )
    l10n_ec_iess_death_date = fields.Date(
        string="IESS death date",
        help="Required on SAL files when exit cause is death (F).",
    )
    l10n_ec_reserve_fund_applies = fields.Boolean(
        string="Reserve fund applies today",
        compute="_compute_l10n_ec_reserve_fund_applies",
        help="Whether fondos de reserva apply as of today (13th month of service).",
    )

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        if "l10n_ec_hire_date" in fields_list and not defaults.get("l10n_ec_hire_date"):
            start = defaults.get("contract_date_start")
            if start:
                defaults["l10n_ec_hire_date"] = start
        return defaults

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("l10n_ec_hire_date") and vals.get("contract_date_start"):
                vals["l10n_ec_hire_date"] = vals["contract_date_start"]
        return super().create(vals_list)

    def write(self, vals):
        res = super().write(vals)
        if "contract_date_start" in vals and "l10n_ec_hire_date" not in vals:
            to_fill = self.filtered(lambda v: not v.l10n_ec_hire_date)
            if to_fill:
                super(HrVersion, to_fill).write(
                    {"l10n_ec_hire_date": vals["contract_date_start"]}
                )
        return res

    @api.depends("l10n_ec_hire_date")
    def _compute_l10n_ec_reserve_fund_applies(self):
        today = fields.Date.today()
        for version in self:
            hire = version.l10n_ec_hire_date
            if not hire:
                version.l10n_ec_reserve_fund_applies = False
                continue
            if isinstance(hire, str):
                hire = fields.Date.from_string(hire)
            if hire > today:
                version.l10n_ec_reserve_fund_applies = False
                continue
            version.l10n_ec_reserve_fund_applies = core_reserve_fund_applies(
                hire, today
            )

    def action_l10n_ec_create_settlement_payslip(self):
        self.ensure_one()
        structure = self.env.ref(
            "l10n_ec_payroll.l10n_ec_payroll_structure_settlement",
            raise_if_not_found=False,
        )
        if not structure:
            raise UserError(self.env._("Settlement salary structure is not installed."))
        if not self.l10n_ec_exit_date:
            raise UserError(
                self.env._("Set the exit date before creating a settlement payslip.")
            )
        if not self.l10n_ec_settlement_exit_cause:
            raise UserError(
                self.env._(
                    "Set the settlement exit cause before creating a settlement payslip."
                )
            )
        exit_date = self.l10n_ec_exit_date
        period_start = exit_date.replace(day=1)
        payslip = self.env["hr.payslip"].create(
            {
                "name": self.env._(
                    "Settlement %(employee)s", employee=self.employee_id.name
                ),
                "employee_id": self.employee_id.id,
                "contract_id": self.id,
                "struct_id": structure.id,
                "date_from": period_start,
                "date_to": exit_date,
            }
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": "hr.payslip",
            "res_id": payslip.id,
            "view_mode": "form",
            "target": "current",
        }

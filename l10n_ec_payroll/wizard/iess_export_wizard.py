import base64
from datetime import date

from odoo import fields, models
from odoo.exceptions import UserError

from ..tools.iess_export import write_rows_for_file_type


class L10nEcPayrollIessExportWizard(models.TransientModel):
    _name = "l10n_ec.payroll.iess.export.wizard"
    _description = "Export IESS batch novelty file"

    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company,
    )
    period_month = fields.Date(
        string="Period month",
        required=True,
        default=lambda self: date.today().replace(day=1),
    )
    file_type = fields.Selection(
        selection=[
            ("ent", "Entry notice (ENT)"),
            ("sal", "Exit notice (SAL)"),
            ("msu", "New salary (MSU)"),
            ("ins", "Salary variation / extras (INS)"),
        ],
        required=True,
        default="ent",
    )

    def action_export(self):
        self.ensure_one()
        if not self.period_month:
            raise UserError(self.env._("Select a period month."))
        period = self.period_month
        if period.day != 1:
            period = period.replace(day=1)
        year, month = period.year, period.month
        try:
            content = write_rows_for_file_type(
                self.company_id, year, month, self.file_type
            )
        except ValueError as error:
            raise UserError(str(error)) from error
        if not content:
            raise UserError(
                self.env._("No rows to export for this period and file type.")
            )
        filename = f"iess_{self.file_type}_{year:04d}{month:02d}.txt"
        attachment = self.env["ir.attachment"].create(
            {
                "name": filename,
                "type": "binary",
                "datas": base64.b64encode(content),
                "mimetype": "text/plain",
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

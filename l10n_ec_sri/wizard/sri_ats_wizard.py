from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from sri_ec.ats import ats_zip, build_ats
from sri_ec.catalogs import PAYMENT_FORMS
from sri_ec.xsd.validate import XsdValidationError, validate_ats

from ..tools.ats import AtsCollector

MONTHS = [
    ("01", "January"),
    ("02", "February"),
    ("03", "March"),
    ("04", "April"),
    ("05", "May"),
    ("06", "June"),
    ("07", "July"),
    ("08", "August"),
    ("09", "September"),
    ("10", "October"),
    ("11", "November"),
    ("12", "December"),
]


class SriAtsWizard(models.TransientModel):
    """Export the ATS (Anexo Transaccional Simplificado) of one company and month."""

    _name = "l10n_ec.sri.ats.wizard"
    _description = "Export ATS"

    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        domain="[('partner_id.country_id.code', '=', 'EC')]",
    )
    year = fields.Integer(required=True, default=lambda s: s._default_period()[0])
    month = fields.Selection(
        MONTHS, required=True, default=lambda s: s._default_period()[1]
    )
    payment_form = fields.Selection(
        sorted(PAYMENT_FORMS.items()),
        string="Default Payment Form",
        required=True,
        default="20",
        help="Used for purchases and sales whose payment method is not an SRI payment form.",
    )
    state = fields.Selection(
        [("draft", "Draft"), ("done", "Generated")], default="draft", readonly=True
    )
    file_name = fields.Char(readonly=True)
    attachment_id = fields.Many2one("ir.attachment", readonly=True)
    warnings = fields.Text(readonly=True)
    summary = fields.Char(readonly=True)

    @api.model
    def _default_period(self):
        """The previous month: the ATS is filed the month after."""
        today = fields.Date.context_today(self)
        year, month = (
            (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        )
        return year, "%02d" % month

    def _check_manager(self):
        if not self.env.user.has_group("account.group_account_manager"):
            raise AccessError(
                self.env._("Only accounting managers can export the ATS.")
            )
        for wizard in self:
            if wizard.company_id not in self.env.companies:
                raise AccessError(
                    self.env._(
                        "You cannot export the ATS of %s.", wizard.company_id.name
                    )
                )

    def action_export(self):
        self.ensure_one()
        self._check_manager()
        if not 2000 <= self.year <= 9999:
            raise UserError(self.env._("The year must have four digits."))
        company = self.company_id.with_company(self.company_id)
        collector = AtsCollector(company, self.year, int(self.month), self.payment_form)
        data, warnings = collector.collect()
        xml = build_ats(data)
        try:
            validate_ats(xml)
        except XsdValidationError as exc:
            raise UserError(
                self.env._("The generated ATS does not match the SRI schema:\n%s", exc)
            ) from None
        file_name, archive = ats_zip(xml, self.year, int(self.month))
        attachment = self.env["ir.attachment"].create(
            {
                "name": file_name,
                "raw": archive,
                "mimetype": "application/zip",
                "res_model": self._name,
                "res_id": self.id,
            }
        )
        self.write(
            {
                "state": "done",
                "file_name": file_name,
                "attachment_id": attachment.id,
                "warnings": "\n".join(warnings) or False,
                "summary": self.env._(
                    "%(purchases)s purchases, %(sales)s sales rows, %(voided)s annulled",
                    purchases=len(data.purchases),
                    sales=len(
                        {(s.customer_id, s.doc_type, s.emission) for s in data.sales}
                    ),
                    voided=len(data.voided),
                ),
            }
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_download(self):
        self.ensure_one()
        self._check_manager()
        if not self.attachment_id:
            raise UserError(self.env._("Generate the ATS first."))
        return {
            "type": "ir.actions.act_url",
            "url": "/web/content/%s?download=true" % self.attachment_id.id,
            "target": "self",
        }

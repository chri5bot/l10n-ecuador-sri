import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = "res.company"

    l10n_ec_sri_environment = fields.Selection(
        [("pruebas", "Testing (pruebas)"), ("produccion", "Production (producción)")],
        string="SRI Environment",
        default="pruebas",
        required=True,
        help="Documents sent in the testing environment have no tax validity.",
    )
    l10n_ec_sri_provider_ruc = fields.Char(
        string="Provider RUC",
        size=13,
        help="RUC of the software provider. It is sent as the additional field "
        "'RUC Proveedor' of every document (SRI technical sheet, Annex 26).",
    )
    l10n_ec_sri_agente_retencion = fields.Char(
        string="Withholding Agent Resolution",
        help="Resolution number (without leading zeros) when the company is a "
        "designated withholding agent.",
    )
    l10n_ec_sri_contribuyente_especial = fields.Char(
        string="Special Taxpayer Number",
        help="Resolution number when the company is a special taxpayer.",
    )
    l10n_ec_sri_rimpe = fields.Selection(
        [
            ("none", "Not RIMPE"),
            ("emprendedor", "RIMPE - Emprendedor"),
            ("negocio_popular", "RIMPE - Negocio Popular"),
        ],
        string="RIMPE Regime",
        default="none",
        required=True,
    )
    l10n_ec_sri_obligado_contabilidad = fields.Boolean(
        string="Required to Keep Accounting"
    )
    l10n_ec_sri_gran_contribuyente = fields.Char(
        string="Large Taxpayer Resolution",
        help="Resolution number when the company is classified as a large "
        "taxpayer (Gran Contribuyente).",
    )
    l10n_ec_sri_send_email = fields.Boolean(
        string="Email Authorized Documents",
        default=True,
        help="Send the RIDE and the authorized XML to the customer once the SRI "
        "authorizes the document.",
    )
    l10n_ec_sri_dev_mode = fields.Boolean(
        string="SRI Development Mode",
        help="Allow redirecting the SRI web services to the URL in the environment "
        "variable SRI_FAKE_URL. Only honored in the testing environment.",
    )
    l10n_ec_sri_certificate_ids = fields.One2many(
        "l10n_ec.sri.certificate",
        "company_id",
        string="SRI Certificates",
        groups="l10n_ec_sri.group_sri_manager",
    )

    @api.constrains("currency_exchange_journal_id", "tax_cash_basis_journal_id")
    def _check_l10n_ec_sri_automatic_journals(self):
        """The journals of automatic entries cannot be SRI withholding journals."""
        for company in self:
            journals = (
                company.currency_exchange_journal_id | company.tax_cash_basis_journal_id
            )
            for journal in journals.sudo():
                if journal._l10n_ec_is_withhold_journal():
                    raise journal._l10n_ec_withhold_automatic_error()

    @api.constrains("l10n_ec_sri_provider_ruc")
    def _check_l10n_ec_sri_provider_ruc(self):
        for company in self:
            ruc = company.l10n_ec_sri_provider_ruc
            if ruc and not re.fullmatch(r"\d{13}", ruc):
                raise ValidationError(_("The provider RUC must have 13 digits."))

    @api.constrains("l10n_ec_sri_dev_mode", "l10n_ec_sri_environment")
    def _check_l10n_ec_sri_dev_mode(self):
        for company in self:
            if (
                company.l10n_ec_sri_dev_mode
                and company.l10n_ec_sri_environment != "pruebas"
            ):
                raise ValidationError(
                    _("Development mode is only allowed in the testing environment.")
                )

    def _l10n_ec_sri_get_certificate(self):
        """The active signing certificate of the company (empty record if none)."""
        self.ensure_one()
        return (
            self.env["l10n_ec.sri.certificate"]
            .sudo()
            .search([("company_id", "=", self.id), ("active", "=", True)], limit=1)
        )

import os

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from sri_ec.catalogs import Environment
from sri_ec.sri_client import SriClient

SRI_MANAGER = "l10n_ec_sri.group_sri_manager"


class ResCompany(models.Model):
    _inherit = "res.company"

    l10n_ec_sri_environment = fields.Selection(
        [("pruebas", "Testing (celcer)"), ("produccion", "Production")],
        string="SRI Environment",
        default="pruebas",
        required=True,
        groups=SRI_MANAGER,
    )
    l10n_ec_sri_certificate_ids = fields.One2many(
        "l10n_ec.sri.certificate",
        "company_id",
        string="SRI Certificates",
        groups=SRI_MANAGER,
    )
    l10n_ec_sri_certificate_id = fields.Many2one(
        "l10n_ec.sri.certificate",
        string="Active Signing Certificate",
        compute="_compute_l10n_ec_sri_certificate_id",
        groups=SRI_MANAGER,
    )
    l10n_ec_sri_provider_ruc = fields.Char(
        string="Provider RUC",
        size=13,
        help="RUC of the software provider printed as 'RUC Proveedor' (SRI Annex 26).",
    )
    l10n_ec_sri_trade_name = fields.Char(string="Trade Name")
    l10n_ec_sri_agente_retencion = fields.Char(
        string="Withholding Agent Resolution",
        size=8,
        help="Resolution number (digits only); leave empty if the company is not a "
        "withholding agent.",
    )
    l10n_ec_sri_contribuyente_especial = fields.Char(
        string="Special Taxpayer Number",
        help="Special taxpayer resolution number; empty if not applicable.",
    )
    l10n_ec_sri_gran_contribuyente = fields.Char(
        string="Large Taxpayer Resolution",
        help="Printed on the RIDE as 'GRAN CONTRIBUYENTE'.",
    )
    l10n_ec_sri_rimpe = fields.Selection(
        [
            ("none", "Not RIMPE"),
            ("emprendedor", "Emprendedor"),
            ("negocio_popular", "Negocio Popular"),
        ],
        string="RIMPE Regime",
        default="none",
        required=True,
    )
    l10n_ec_sri_obligado_contabilidad = fields.Boolean(
        string="Required to Keep Accounting"
    )
    l10n_ec_sri_base_url = fields.Char(
        string="SRI Endpoint Override",
        groups=SRI_MANAGER,
        help="Base URL replacing the official SRI hosts (testing against a simulator).",
    )
    l10n_ec_sri_use_fake = fields.Boolean(
        string="Use SRI Simulator (development)",
        groups=SRI_MANAGER,
        help="Development only: in the testing environment, send to the simulator "
        "named by the SRI_FAKE_URL environment variable.",
    )
    l10n_ec_sri_send_email = fields.Boolean(
        string="Email Authorized Documents", default=True
    )
    l10n_ec_sri_email_template_id = fields.Many2one(
        "mail.template",
        string="Authorized Document Email",
        domain="[('model', '=', 'account.move')]",
        default=lambda self: self.env.ref(
            "l10n_ec_sri.mail_template_authorized", raise_if_not_found=False
        ),
    )

    @api.depends("l10n_ec_sri_certificate_ids.is_active")
    def _compute_l10n_ec_sri_certificate_id(self):
        for company in self:
            company.l10n_ec_sri_certificate_id = (
                company.l10n_ec_sri_certificate_ids.filtered("is_active")[:1]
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
            if ruc and not (ruc.isascii() and ruc.isdigit() and len(ruc) == 13):
                raise ValidationError(
                    self.env._("The provider RUC must have exactly 13 digits.")
                )

    @api.constrains("l10n_ec_sri_agente_retencion")
    def _check_l10n_ec_sri_agente_retencion(self):
        for company in self:
            value = company.l10n_ec_sri_agente_retencion
            if value and not (value.isascii() and value.isdigit()):
                raise ValidationError(
                    self.env._(
                        "The withholding agent resolution must contain digits only."
                    )
                )

    @api.constrains("l10n_ec_sri_contribuyente_especial")
    def _check_l10n_ec_sri_contribuyente_especial(self):
        for company in self:
            value = company.l10n_ec_sri_contribuyente_especial
            if value and not 3 <= len(value) <= 13:
                raise ValidationError(
                    self.env._(
                        "The special taxpayer number must have 3 to 13 characters."
                    )
                )

    def _l10n_ec_sri_base_url(self):
        """Endpoint override, or the simulator in development, else None (official SRI)."""
        self.ensure_one()
        company = self.sudo()
        if company.l10n_ec_sri_base_url:
            return company.l10n_ec_sri_base_url.strip()
        fake = os.environ.get("SRI_FAKE_URL")
        if (
            fake
            and company.l10n_ec_sri_use_fake
            and company.l10n_ec_sri_environment == "pruebas"
        ):
            return fake
        return None

    def _l10n_ec_sri_client(self):
        """An SRI client for the endpoint of this company (anonymous queries only)."""
        self.ensure_one()
        company = self.sudo()
        params = self.env["ir.config_parameter"].sudo()
        return SriClient(
            Environment.PRODUCCION
            if company.l10n_ec_sri_environment == "produccion"
            else Environment.PRUEBAS,
            timeout=float(params.get_param("l10n_ec_sri.timeout", "30")),
            base_url=self._l10n_ec_sri_base_url(),
        )

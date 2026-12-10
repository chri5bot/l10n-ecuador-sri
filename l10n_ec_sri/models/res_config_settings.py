from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    l10n_ec_sri_country_code = fields.Char(
        related="company_id.account_fiscal_country_id.code", string="SRI country code"
    )
    l10n_ec_sri_environment = fields.Selection(
        related="company_id.l10n_ec_sri_environment", readonly=False
    )
    l10n_ec_sri_provider_ruc = fields.Char(
        related="company_id.l10n_ec_sri_provider_ruc", readonly=False
    )
    l10n_ec_sri_agente_retencion = fields.Char(
        related="company_id.l10n_ec_sri_agente_retencion", readonly=False
    )
    l10n_ec_sri_contribuyente_especial = fields.Char(
        related="company_id.l10n_ec_sri_contribuyente_especial", readonly=False
    )
    l10n_ec_sri_rimpe = fields.Selection(
        related="company_id.l10n_ec_sri_rimpe", readonly=False
    )
    l10n_ec_sri_obligado_contabilidad = fields.Boolean(
        related="company_id.l10n_ec_sri_obligado_contabilidad", readonly=False
    )
    l10n_ec_sri_gran_contribuyente = fields.Char(
        related="company_id.l10n_ec_sri_gran_contribuyente", readonly=False
    )
    l10n_ec_sri_send_email = fields.Boolean(
        related="company_id.l10n_ec_sri_send_email", readonly=False
    )
    l10n_ec_sri_dev_mode = fields.Boolean(
        related="company_id.l10n_ec_sri_dev_mode", readonly=False
    )

    def action_l10n_ec_sri_update_withholding_rates(self):
        """Settings button: align the income withholding taxes with the SRI table."""
        return self.env["account.tax"].action_l10n_ec_sri_update_withholding_rates()

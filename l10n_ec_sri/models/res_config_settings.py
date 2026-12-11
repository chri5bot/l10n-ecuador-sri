from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    l10n_ec_sri_environment = fields.Selection(
        related="company_id.l10n_ec_sri_environment", readonly=False
    )
    l10n_ec_sri_provider_ruc = fields.Char(
        related="company_id.l10n_ec_sri_provider_ruc", readonly=False
    )
    l10n_ec_sri_trade_name = fields.Char(
        related="company_id.l10n_ec_sri_trade_name", readonly=False
    )
    l10n_ec_sri_agente_retencion = fields.Char(
        related="company_id.l10n_ec_sri_agente_retencion", readonly=False
    )
    l10n_ec_sri_contribuyente_especial = fields.Char(
        related="company_id.l10n_ec_sri_contribuyente_especial", readonly=False
    )
    l10n_ec_sri_gran_contribuyente = fields.Char(
        related="company_id.l10n_ec_sri_gran_contribuyente", readonly=False
    )
    l10n_ec_sri_rimpe = fields.Selection(
        related="company_id.l10n_ec_sri_rimpe", readonly=False
    )
    l10n_ec_sri_obligado_contabilidad = fields.Boolean(
        related="company_id.l10n_ec_sri_obligado_contabilidad", readonly=False
    )
    l10n_ec_sri_send_email = fields.Boolean(
        related="company_id.l10n_ec_sri_send_email", readonly=False
    )
    l10n_ec_sri_email_template_id = fields.Many2one(
        related="company_id.l10n_ec_sri_email_template_id", readonly=False
    )
    l10n_ec_sri_base_url = fields.Char(
        related="company_id.l10n_ec_sri_base_url", readonly=False
    )
    l10n_ec_sri_use_fake = fields.Boolean(
        related="company_id.l10n_ec_sri_use_fake", readonly=False
    )
    l10n_ec_sri_certificate_id = fields.Many2one(
        related="company_id.l10n_ec_sri_certificate_id"
    )
    l10n_ec_sri_country_is_ec = fields.Boolean(
        compute="_compute_l10n_ec_sri_country_is_ec"
    )

    def _compute_l10n_ec_sri_country_is_ec(self):
        for settings in self:
            settings.l10n_ec_sri_country_is_ec = (
                settings.company_id.country_code == "EC"
            )

    def action_open_l10n_ec_sri_certificates(self):
        return self.env["ir.actions.actions"]._for_xml_id(
            "l10n_ec_sri.action_sri_certificate"
        )

    def action_l10n_ec_sri_update_withholding_rates(self):
        """Settings button: align the income withholding taxes with the SRI table."""
        return self.env["account.tax"].action_l10n_ec_sri_update_withholding_rates()

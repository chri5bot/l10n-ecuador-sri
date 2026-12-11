from odoo import api, models


class L10nLatamIdentificationType(models.Model):
    _name = "l10n_latam.identification.type"
    _inherit = ["l10n_latam.identification.type", "pos.load.mixin"]

    @api.model
    def _load_pos_data_domain(self, data, config):
        if not config._l10n_ec_sri_enabled():
            return super()._load_pos_data_domain(data, config)
        # Ecuador's types plus the generic ones (passport, foreign ID).
        return [("country_id", "in", [False, self.env.ref("base.ec").id])]

    @api.model
    def _load_pos_data_fields(self, config):
        if not config._l10n_ec_sri_enabled():
            return super()._load_pos_data_fields(config)
        return ["id", "name", "country_id"]

from odoo import api, models
from odoo.exceptions import UserError


class PosSession(models.Model):
    _inherit = "pos.session"

    @api.model
    def _load_pos_data_models(self, config):
        data = super()._load_pos_data_models(config)
        if config._l10n_ec_sri_enabled():
            data.append("l10n_latam.identification.type")
        return data

    def action_pos_session_open(self):
        for session in self.filtered(lambda s: s.state == "opening_control"):
            config = session.config_id
            if not config._l10n_ec_sri_enabled():
                continue
            missing = config.payment_method_ids.filtered(
                lambda method: not method.l10n_ec_sri_payment_id
            )
            if missing:
                raise UserError(
                    self.env._(
                        "Set the SRI payment method (forma de pago) of these "
                        "payment methods before opening the session: %s.",
                        ", ".join(missing.mapped("name")),
                    )
                )
        return super().action_pos_session_open()

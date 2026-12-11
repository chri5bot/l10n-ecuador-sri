from odoo import api, models
from odoo.exceptions import ValidationError


class PosConfig(models.Model):
    _inherit = "pos.config"

    def _l10n_ec_sri_enabled(self):
        """True when this point of sale invoices through the SRI: an Ecuadorian company
        and an invoice journal that signs and sends its documents."""
        self.ensure_one()
        return bool(
            self.company_id.sudo().country_code == "EC"
            and self.invoice_journal_id.l10n_ec_sri_enabled
        )

    @api.constrains("invoice_journal_id")
    def _check_l10n_ec_sri_series(self):
        for config in self:
            journal = config.invoice_journal_id
            if config._l10n_ec_sri_enabled() and not (
                journal.l10n_ec_entity and journal.l10n_ec_emission
            ):
                raise ValidationError(
                    self.env._(
                        "The invoice journal %s issues SRI documents: set its "
                        "establishment and emission point before using it in a "
                        "point of sale.",
                        journal.display_name,
                    )
                )

    def get_limited_partners_loading(self, offset=0):
        partner_ids = super().get_limited_partners_loading(offset)
        if self._l10n_ec_sri_enabled():
            final_consumer = self.env.ref("l10n_ec.ec_final_consumer")
            if (final_consumer.id,) not in partner_ids:
                partner_ids.append((final_consumer.id,))
        return partner_ids

    @api.model
    def _load_pos_data_read(self, records, config):
        read_records = super()._load_pos_data_read(records, config)
        if read_records:
            read_records[0]["_l10n_ec_sri_enabled"] = config._l10n_ec_sri_enabled()
            if read_records[0]["_l10n_ec_sri_enabled"]:
                read_records[0]["_l10n_ec_final_consumer_id"] = self.env.ref(
                    "l10n_ec.ec_final_consumer"
                ).id
        return read_records

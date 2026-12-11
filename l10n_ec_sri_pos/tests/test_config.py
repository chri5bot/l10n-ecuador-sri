from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import PosCommon


@tagged("post_install", "-at_install")
class TestConfig(PosCommon):
    def test_a_point_of_sale_is_sri_enabled_by_its_invoice_journal(self):
        self.assertTrue(self.config._l10n_ec_sri_enabled())
        self.journal.l10n_ec_sri_enabled = False
        self.assertFalse(self.config._l10n_ec_sri_enabled())

    def test_the_invoice_journal_must_carry_the_series(self):
        journal = self.env["account.journal"].create(
            {
                "name": "Sin serie",
                "code": "NOSER",
                "type": "sale",
                "company_id": self.company.id,
                "l10n_latam_use_documents": False,
                "l10n_ec_sri_enabled": True,
            }
        )
        with self.assertRaisesRegex(ValidationError, "Sin serie"):
            self.config.invoice_journal_id = journal

    def test_a_journal_that_is_not_sri_enabled_needs_no_series(self):
        journal = self.env["account.journal"].create(
            {
                "name": "Sin SRI",
                "code": "NOSRI",
                "type": "sale",
                "company_id": self.company.id,
                "l10n_latam_use_documents": False,
            }
        )
        self.config.invoice_journal_id = journal
        self.assertFalse(self.config._l10n_ec_sri_enabled())

    def test_the_client_is_told_the_final_consumer_and_the_mode(self):
        data = self.config._load_pos_data_read(self.config, self.config)[0]
        self.assertTrue(data["_l10n_ec_sri_enabled"])
        self.assertEqual(data["_l10n_ec_final_consumer_id"], self.final_consumer.id)

    def test_a_point_of_sale_without_sri_keeps_the_stock_data(self):
        self.journal.l10n_ec_sri_enabled = False
        data = self.config._load_pos_data_read(self.config, self.config)[0]
        self.assertFalse(data["_l10n_ec_sri_enabled"])
        self.assertNotIn("_l10n_ec_final_consumer_id", data)

    def test_a_point_of_sale_without_sri_keeps_the_stock_identification_fields(self):
        types = self.env["l10n_latam.identification.type"]
        self.assertEqual(
            types._load_pos_data_fields(self.config), ["id", "name", "country_id"]
        )
        self.journal.l10n_ec_sri_enabled = False
        self.assertEqual(types._load_pos_data_fields(self.config), [])

    def test_the_final_consumer_is_loaded_even_when_partners_are_limited(self):
        self.env["ir.config_parameter"].set_param(
            "point_of_sale.limited_customer_count", "1"
        )
        self.env["res.partner"].create({"name": "AAA first by name"})
        loaded = [row[0] for row in self.config.get_limited_partners_loading()]
        self.assertIn(self.final_consumer.id, loaded)

    def test_a_point_of_sale_without_sri_does_not_force_the_final_consumer(self):
        self.journal.l10n_ec_sri_enabled = False
        self.env["ir.config_parameter"].set_param(
            "point_of_sale.limited_customer_count", "1"
        )
        self.env["res.partner"].create({"name": "AAA first by name"})
        loaded = [row[0] for row in self.config.get_limited_partners_loading()]
        self.assertNotIn(self.final_consumer.id, loaded)

"""Hooks the received-vouchers addon (l10n_ec_sri_purchase) reads taxes and the SRI through."""

from odoo.tests import tagged
from sri_ec.sri_client import SriClient

from .common import WithholdCommon


@tagged("post_install", "-at_install")
class TestTaxLookup(WithholdCommon):
    def find(self, code, percentage_code, use="purchase", company=None):
        return self.env["account.tax"]._l10n_ec_sri_find_tax(
            company or self.company, use, code, percentage_code
        )

    def test_iva_15_resolves_to_the_purchase_tax(self):
        tax = self.find("2", "4")
        self.assertEqual(tax.type_tax_use, "purchase")
        self.assertEqual(tax.tax_group_id.l10n_ec_type, "vat15")
        self.assertEqual(tax.amount, 15)

    def test_iva_zero_and_not_subject_use_the_percentage_code(self):
        self.assertEqual(self.find("2", "0").tax_group_id.l10n_ec_type, "zero_vat")
        not_charged = self.find("2", "6")
        self.assertEqual(not_charged.tax_group_id.l10n_ec_type, "not_charged_vat")

    def test_sale_taxes_are_not_returned_for_purchases(self):
        self.assertEqual(self.find("2", "4", use="sale").type_tax_use, "sale")

    def test_unknown_code_returns_an_empty_recordset(self):
        self.assertFalse(self.find("2", "99"))
        self.assertFalse(self.find("3", "3051"))  # ICE without a configured tax

    def test_ice_tax_is_found_by_its_code(self):
        ice_group = self.env["account.tax.group"].search(
            [("l10n_ec_type", "=", "ice")], limit=1
        )
        if not ice_group:
            self.skipTest("the chart has no ICE tax group")
        ice = self.tax_buy_15.copy(
            {
                "name": "ICE 3051",
                "tax_group_id": ice_group.id,
                "l10n_ec_sri_ice_code": "3051",
                "amount": 10,
            }
        )
        self.assertEqual(self.find("3", "3051"), ice)

    def test_other_company_taxes_are_ignored(self):
        other = self.env["res.company"].create({"name": "Other SA"})
        self.assertFalse(self.find("2", "4", company=other))

    def test_company_builds_a_client_for_its_endpoint(self):
        client = self.company._l10n_ec_sri_client()
        self.assertIsInstance(client, SriClient)
        self.assertTrue(client.authorization_url.startswith(self.fake.url))

import re

from odoo.tests import tagged

from .common import PosCommon


@tagged("post_install", "-at_install")
class TestReceiptData(PosCommon):
    def setUp(self):
        super().setUp()
        self.open_session()

    def test_the_order_carries_the_invoice_data_of_the_receipt(self):
        order = self.sync(self.make_order(partner=self.buyer))
        invoice = order.account_move
        self.assertRegex(order.l10n_ec_sri_number, r"^\d{3}-\d{3}-\d{9}$")
        self.assertEqual(order.l10n_ec_sri_number, invoice.l10n_latam_document_number)
        self.assertRegex(order.l10n_ec_sri_access_key, r"^\d{49}$")
        self.assertEqual(order.l10n_ec_sri_access_key, invoice.l10n_ec_sri_access_key)
        self.assertEqual(order.l10n_ec_sri_state, invoice.l10n_ec_sri_state)
        self.assertEqual(order.l10n_ec_sri_environment, "pruebas")

    def test_the_environment_follows_the_company(self):
        self.company.l10n_ec_sri_environment = "produccion"
        order = self.sync(self.make_order(partner=self.buyer))
        self.assertEqual(order.l10n_ec_sri_environment, "produccion")

    def test_the_client_receives_the_data_after_the_sync(self):
        result = self.env["pos.order"].sync_from_ui(
            [self.make_order(partner=self.buyer)]
        )
        row = result["pos.order"][0]
        self.assertTrue(re.match(r"^\d{49}$", row["l10n_ec_sri_access_key"]))
        self.assertTrue(row["l10n_ec_sri_number"])
        self.assertEqual(row["l10n_ec_sri_environment"], "pruebas")

    def test_a_draft_order_has_no_invoice_data_yet(self):
        order = self.sync(self.make_order(partner=self.buyer, state="draft"))
        self.assertFalse(order.l10n_ec_sri_access_key)
        self.assertFalse(order.l10n_ec_sri_number)

    def test_the_backend_order_form_shows_the_invoice_and_its_state(self):
        arch = self.env["pos.order"].get_view(view_type="form")["arch"]
        for name in (
            "l10n_ec_sri_state",
            "l10n_ec_sri_access_key",
            "l10n_ec_sri_number",
        ):
            self.assertIn('name="%s"' % name, arch)

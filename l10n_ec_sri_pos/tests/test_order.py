from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import PosCommon

FINAL_CONSUMER_LIMIT = (
    "Sales to consumidor final cannot exceed USD 50. "
    "Identify the customer with a cédula, RUC or passport."
)
NEEDS_IDENTIFICATION = "This customer needs a cédula, RUC or passport for the invoice."


@tagged("post_install", "-at_install")
class TestOrder(PosCommon):
    def setUp(self):
        super().setUp()
        self.open_session()

    def test_a_paid_order_is_invoiced_even_if_the_client_did_not_ask(self):
        order = self.sync(self.make_order(partner=self.buyer, to_invoice=False))
        self.assertTrue(order.to_invoice)
        invoice = order.account_move
        self.assertEqual(invoice.state, "posted")
        self.assertEqual(invoice.journal_id, self.journal)
        self.assertEqual(invoice.l10n_ec_sri_document_id.doc_type, "01")

    def test_an_order_without_customer_goes_to_the_final_consumer(self):
        order = self.sync(self.make_order(partner=None))
        self.assertEqual(order.partner_id, self.final_consumer)
        self.assertEqual(order.account_move.partner_id, self.final_consumer)

    def test_final_consumer_may_buy_up_to_fifty_dollars(self):
        order = self.sync(self.make_order(subtotal=43.47, partner=self.final_consumer))
        self.assertEqual(order.amount_total, 49.99)
        exact = self.sync(
            self.make_order(
                subtotal=50.0,
                partner=self.final_consumer,
                payments=[(self.cash_method, 50.0)],
                amount_total=50.0,
                amount_tax=0.0,
                lines=[(0, 0, {
                    "product_id": self.pos_product.id,
                    "price_unit": 50.0,
                    "qty": 1,
                    "price_subtotal": 50.0,
                    "price_subtotal_incl": 50.0,
                    "tax_ids": [(6, 0, self.tax_0.ids)],
                    "pack_lot_ids": [],
                })],
            )
        )  # fmt: skip
        self.assertEqual(exact.amount_total, 50.0)
        self.assertEqual(exact.account_move.state, "posted")

    def test_final_consumer_above_fifty_dollars_is_refused_and_nothing_is_stored(self):
        order = self.make_order(subtotal=50.0, partner=self.final_consumer)
        with self.assertRaises(UserError) as caught:
            self.sync(order)
        self.assertEqual(caught.exception.args[0], FINAL_CONSUMER_LIMIT)
        self.assertFalse(
            self.env["pos.order"].search([("uuid", "=", order["uuid"])]),
        )

    def test_the_same_amount_is_fine_for_an_identified_customer(self):
        order = self.sync(self.make_order(subtotal=50.0, partner=self.buyer))
        self.assertEqual(order.account_move.partner_id, self.buyer)
        self.assertEqual(order.account_move.state, "posted")

    def test_a_draft_order_is_never_blocked(self):
        order = self.make_order(
            subtotal=80.0, partner=self.final_consumer, state="draft"
        )
        saved = self.sync(order)
        self.assertEqual(saved.state, "draft")
        self.assertFalse(saved.account_move)

    def test_a_customer_without_identification_is_refused(self):
        nameless = self.env["res.partner"].create({"name": "Sin cedula"})
        with self.assertRaises(UserError) as caught:
            self.sync(self.make_order(partner=nameless))
        self.assertEqual(caught.exception.args[0], NEEDS_IDENTIFICATION)

    def test_a_point_of_sale_without_sri_is_left_alone(self):
        self.config.current_session_id.action_pos_session_closing_control()
        self.journal.l10n_ec_sri_enabled = False
        self.open_session()
        order = self.sync(self.make_order(subtotal=80.0, partner=self.final_consumer))
        self.assertFalse(order.to_invoice)
        self.assertFalse(order.account_move)

    def test_the_client_loads_the_identification_type_of_customers(self):
        fields = self.env["res.partner"]._load_pos_data_fields(self.config)
        self.assertIn("l10n_latam_identification_type_id", fields)
        models = self.env["pos.session"]._load_pos_data_models(self.config)
        self.assertIn("l10n_latam.identification.type", models)
        self.journal.l10n_ec_sri_enabled = False
        fields = self.env["res.partner"]._load_pos_data_fields(self.config)
        self.assertNotIn("l10n_latam_identification_type_id", fields)

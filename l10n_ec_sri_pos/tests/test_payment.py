from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import PosCommon


@tagged("post_install", "-at_install")
class TestPayment(PosCommon):
    def sri_payment(self, code):
        return self.env["l10n_ec.sri.payment"].search([("code", "=", code)])

    def test_cash_methods_default_to_no_use_of_the_financial_system(self):
        self.assertEqual(self.cash_method.l10n_ec_sri_payment_id.code, "01")
        self.assertFalse(self.card_method.l10n_ec_sri_payment_id)

    def test_a_chosen_forma_de_pago_is_kept(self):
        self.cash_method.l10n_ec_sri_payment_id = self.sri_payment("20")
        self.cash_method.invalidate_recordset()
        self.assertEqual(self.cash_method.l10n_ec_sri_payment_id.code, "20")

    def test_a_session_does_not_open_while_a_method_has_no_forma_de_pago(self):
        with self.assertRaises(UserError) as caught:
            self.config.open_ui()
        message = caught.exception.args[0]
        self.assertIn("Card", message)
        self.assertNotIn("Cash", message)
        self.assertFalse(self.config.current_session_id)

    def test_a_session_opens_when_every_method_has_a_forma_de_pago(self):
        self.card_method.l10n_ec_sri_payment_id = self.sri_payment("19")
        self.config.open_ui()
        self.assertTrue(self.config.current_session_id)

    def test_a_point_of_sale_without_sri_opens_without_formas_de_pago(self):
        self.journal.l10n_ec_sri_enabled = False
        self.config.open_ui()
        self.assertTrue(self.config.current_session_id)


@tagged("post_install", "-at_install")
class TestInvoicePayment(PosCommon):
    def setUp(self):
        super().setUp()
        self.card_method.l10n_ec_sri_payment_id = self.env[
            "l10n_ec.sri.payment"
        ].search([("code", "=", "19")])
        self.open_session()

    def code_of(self, order):
        return order.account_move.l10n_ec_sri_payment_id.code

    def test_the_invoice_takes_the_forma_de_pago_of_the_only_method(self):
        order = self.sync(
            self.make_order(partner=self.buyer, payments=[(self.card_method, 46.0)])
        )
        self.assertEqual(self.code_of(order), "19")

    def test_the_invoice_takes_the_method_that_paid_the_most(self):
        order = self.sync(
            self.make_order(
                partner=self.buyer,
                payments=[(self.cash_method, 10.0), (self.card_method, 36.0)],
            )
        )
        self.assertEqual(self.code_of(order), "19")

    def test_a_tie_goes_to_the_first_payment(self):
        order = self.sync(
            self.make_order(
                partner=self.buyer,
                payments=[(self.cash_method, 23.0), (self.card_method, 23.0)],
            )
        )
        self.assertEqual(self.code_of(order), "01")
        other = self.sync(
            self.make_order(
                partner=self.buyer,
                payments=[(self.card_method, 23.0), (self.cash_method, 23.0)],
            )
        )
        self.assertEqual(self.code_of(other), "19")

    def test_a_tie_split_across_two_payments_still_goes_to_the_first(self):
        """Cash 10.10 + 10.20 ties the card's 20.30: no float noise may break the tie."""
        order = self.sync(
            self.make_order(
                partner=self.buyer,
                payments=[
                    (self.cash_method, 10.10),
                    (self.card_method, 20.30),
                    (self.cash_method, 10.20),
                ],
                amount_total=40.6,
                amount_tax=0.0,
                lines=[(0, 0, {
                    "product_id": self.pos_product.id,
                    "price_unit": 40.6,
                    "qty": 1,
                    "price_subtotal": 40.6,
                    "price_subtotal_incl": 40.6,
                    "tax_ids": [(6, 0, self.tax_0.ids)],
                    "pack_lot_ids": [],
                })],
            )
        )  # fmt: skip
        self.assertEqual(self.code_of(order), "01")

    def test_the_change_is_taken_out_of_the_cash_that_was_handed_over(self):
        """Cash 30 handed over for a 21 share (change 9) is less than the card's 25."""
        order = self.sync(
            self.make_order(
                partner=self.buyer,
                payments=[(self.cash_method, 30.0), (self.card_method, 25.0)],
                amount_return=-9.0,
            )
        )
        self.assertEqual(self.code_of(order), "19")

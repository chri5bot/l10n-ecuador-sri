from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import PosCommon

REFUND_REASON = "Devolución en punto de venta"
MIXED_ORDER = (
    "An order cannot mix returns and new products. Record the return and the new "
    "sale separately."
)
NO_FINAL_CONSUMER_REFUND = (
    "Since 2026 the SRI does not allow voiding or issuing credit notes on "
    "invoices to consumidor final."
)


@tagged("post_install", "-at_install")
class TestRefund(PosCommon):
    def setUp(self):
        super().setUp()
        self.open_session()

    def make_refund(self, original):
        """What the ticket screen sends: negative lines pointing at the original."""
        line = original.lines
        total = original.amount_total
        refund = self.make_order(
            subtotal=-line.price_subtotal,
            partner=original.partner_id,
            payments=[(self.cash_method, -total)],
            is_refund=True,
        )
        refund["lines"][0][2].update(
            {
                "qty": -1,
                "price_unit": line.price_unit,
                "refunded_orderline_id": line.id,
            }
        )
        return refund

    def test_refunding_an_invoiced_order_issues_a_credit_note(self):
        original = self.sync(self.make_order(partner=self.buyer))
        refund = self.sync(self.make_refund(original)).filtered("is_refund")
        credit = refund.account_move
        self.assertEqual(credit.move_type, "out_refund")
        self.assertEqual(credit.state, "posted")
        self.assertEqual(credit.reversed_entry_id, original.account_move)
        self.assertEqual(credit.ref, REFUND_REASON)
        document = credit._l10n_ec_sri_core_document()
        self.assertEqual(document.doc_type.value, "04")
        self.assertEqual(document.reason, REFUND_REASON)
        self.assertEqual(
            document.modified_doc_number,
            original.account_move.l10n_latam_document_number,
        )
        self.assertTrue(credit.l10n_ec_sri_document_id)

    def test_a_sale_to_final_consumer_cannot_be_refunded_from_the_ticket_screen(self):
        original = self.sync(self.make_order(partner=self.final_consumer))
        refund = self.make_refund(original)
        with self.assertRaises(UserError) as caught:
            self.sync(refund)
        self.assertEqual(caught.exception.args[0], NO_FINAL_CONSUMER_REFUND)
        self.assertFalse(self.env["pos.order"].search([("uuid", "=", refund["uuid"])]))

    def test_a_sale_to_final_consumer_cannot_be_refunded_from_the_backend(self):
        original = self.sync(self.make_order(partner=self.final_consumer))
        with self.assertRaises(UserError) as caught:
            original.refund()
        self.assertEqual(caught.exception.args[0], NO_FINAL_CONSUMER_REFUND)

    def test_an_identified_customer_can_be_refunded_from_the_backend(self):
        original = self.sync(self.make_order(partner=self.buyer))
        action = original.refund()
        self.assertTrue(self.env["pos.order"].browse(action["res_id"]).is_refund)

    def test_a_point_of_sale_without_sri_refunds_final_consumer_as_usual(self):
        self.config.current_session_id.action_pos_session_closing_control()
        self.journal.l10n_ec_sri_enabled = False
        self.open_session()
        original = self.sync(
            self.make_order(partner=self.final_consumer, to_invoice=True)
        )
        refund = self.sync(self.make_refund(original)).filtered("is_refund")
        self.assertEqual(refund.refunded_order_id, original)

    def test_a_refund_takes_the_method_that_gave_back_the_most(self):
        original = self.sync(
            self.make_order(
                partner=self.buyer,
                payments=[(self.cash_method, 10.0), (self.card_method, 36.0)],
            )
        )
        refund = self.make_refund(original)
        refund["payment_ids"] = [
            (0, 0, {"amount": amount, "name": "refund", "payment_method_id": method.id})
            for method, amount in [(self.cash_method, -10.0), (self.card_method, -36.0)]
        ]  # fmt: skip
        credit = self.sync(refund).filtered("is_refund").account_move
        self.assertEqual(credit.l10n_ec_sri_payment_id.code, "19")

    def test_an_order_mixing_a_return_and_a_new_sale_is_refused(self):
        original = self.sync(self.make_order(partner=self.buyer))
        mixed = self.make_refund(original)
        sale = self.make_order(subtotal=80.0, partner=self.buyer)["lines"][0]
        mixed["lines"].append(sale)
        total = original.amount_total
        mixed.update(
            {"amount_total": 92.0 - total, "amount_tax": 12.0 - (total - 40.0)}
        )
        mixed["payment_ids"] = [
            (0, 0, {"amount": 92.0 - total, "name": "mixed", "payment_method_id": self.cash_method.id})
        ]  # fmt: skip
        mixed["amount_paid"] = 92.0 - total
        with self.assertRaises(UserError) as caught:
            self.sync(mixed)
        self.assertEqual(caught.exception.args[0], MIXED_ORDER)
        self.assertFalse(self.env["pos.order"].search([("uuid", "=", mixed["uuid"])]))

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import SriFlowCommon, WithholdCommon


class VoidingMixin:
    """Helpers shared by the voiding tests."""

    def authorized_invoice(self):
        move = self.make_invoice()
        self.run_cron()
        self.assertEqual(move.l10n_ec_sri_state, "authorized")
        return move

    def void(self, document, reference="Portal SRI ref 123", date=None, user=None):
        wizard = (
            self.env["l10n_ec.sri.void.wizard"]
            .with_user(user or self.sri_manager)
            .create(
                {
                    "document_id": document.id,
                    "voided_date": date or fields.Date.context_today(document),
                    "reference": reference,
                }
            )
        )
        return wizard.action_confirm()


@tagged("post_install", "-at_install")
class TestVoiding(VoidingMixin, SriFlowCommon):
    # -- the block -------------------------------------------------------------------

    def test_an_authorized_document_cannot_be_reset_or_cancelled_without_voiding(self):
        move = self.authorized_invoice()
        for button in (move.button_draft, move.button_cancel):
            with self.assertRaisesRegex(UserError, "Mark as voided in SRI"):
                button()
        self.assertEqual(move.state, "posted")

    # -- marking it voided -----------------------------------------------------------

    def test_a_manager_records_the_voiding_and_the_key_is_kept(self):
        move = self.authorized_invoice()
        doc = move.l10n_ec_sri_document_id
        key, number, name = doc.access_key, doc.authorization_number, move.name
        self.void(doc)
        self.assertEqual(doc.state, "voided")
        self.assertEqual(move.l10n_ec_sri_state, "voided")
        self.assertEqual(doc.voided_date, fields.Date.context_today(doc))
        self.assertEqual(doc.voided_by, self.sri_manager)
        self.assertEqual(doc.voided_reference, "Portal SRI ref 123")
        self.assertEqual((doc.access_key, doc.authorization_number), (key, number))
        self.assertEqual(move.name, name)
        self.assertEqual(move.state, "posted")

    def test_the_reference_is_optional(self):
        doc = self.authorized_invoice().l10n_ec_sri_document_id
        self.void(doc, reference=False)
        self.assertEqual(doc.state, "voided")
        self.assertFalse(doc.voided_reference)

    def test_the_voiding_leaves_a_trail_on_the_invoice(self):
        move = self.authorized_invoice()
        self.void(move.l10n_ec_sri_document_id)
        bodies = " ".join(move.message_ids.mapped("body"))
        self.assertIn("voided in the SRI", bodies)
        self.assertIn("Portal SRI ref 123", bodies)
        self.assertIn(self.sri_manager.name, bodies)

    def test_only_sri_managers_can_mark_a_document_as_voided(self):
        doc = self.authorized_invoice().l10n_ec_sri_document_id
        with self.assertRaises(AccessError):
            self.void(doc, user=self.sri_biller)
        # Even straight on the model (the view groups only hide the button).
        with self.assertRaisesRegex(AccessError, "SRI managers"):
            doc.with_user(self.sri_biller).sudo().mark_voided(
                fields.Date.context_today(doc)
            )
        self.assertEqual(doc.state, "authorized")

    def test_only_authorized_documents_can_be_voided(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.assertEqual(doc.state, "signed")
        with self.assertRaisesRegex(UserError, "Only authorized"):
            self.void(doc)
        self.set_scenario("returned_35")
        self.run_cron()
        self.assertEqual(doc.state, "rejected")
        with self.assertRaisesRegex(UserError, "Only authorized"):
            self.void(doc)

    def test_a_voided_document_cannot_be_voided_again(self):
        doc = self.authorized_invoice().l10n_ec_sri_document_id
        self.void(doc)
        with self.assertRaisesRegex(UserError, "Only authorized"):
            self.void(doc)

    def test_the_voiding_date_cannot_be_in_the_future_or_before_the_authorization(self):
        doc = self.authorized_invoice().l10n_ec_sri_document_id
        today = fields.Date.context_today(doc)
        with self.assertRaisesRegex(UserError, "future"):
            self.void(doc, date=fields.Date.add(today, days=2))
        with self.assertRaisesRegex(UserError, "before"):
            self.void(doc, date=fields.Date.subtract(today, days=3))
        self.assertEqual(doc.state, "authorized")

    def test_the_state_cannot_be_forced_to_voided_by_a_write(self):
        doc = self.authorized_invoice().l10n_ec_sri_document_id
        with self.assertRaises(ValidationError):
            doc.write({"state": "voided"})

    def test_voided_is_terminal(self):
        doc = self.authorized_invoice().l10n_ec_sri_document_id
        self.void(doc)
        with self.assertRaisesRegex(UserError, "terminal"):
            doc.write({"state": "authorized"})

    # -- the Odoo cancellation after voiding ----------------------------------------

    def test_after_voiding_the_invoice_can_be_cancelled_keeping_its_number(self):
        move = self.authorized_invoice()
        doc = move.l10n_ec_sri_document_id
        key, name = doc.access_key, move.name
        self.void(doc)
        move.button_draft()  # Odoo 16 cancels from draft
        move.button_cancel()
        self.assertEqual(move.state, "cancel")
        self.assertEqual((move.name, doc.access_key, doc.state), (name, key, "voided"))

    def test_a_voided_invoice_can_never_be_posted_again(self):
        move = self.authorized_invoice()
        doc = move.l10n_ec_sri_document_id
        self.void(doc)
        move.button_draft()
        with self.assertRaisesRegex(UserError, "voided in the SRI"):
            move.action_post()
        move.button_cancel()
        move.button_draft()
        with self.assertRaisesRegex(UserError, "voided in the SRI"):
            move.action_post()
        self.assertEqual(doc.state, "voided")

    def test_a_voided_document_is_never_signed_again(self):
        move = self.authorized_invoice()
        doc = move.l10n_ec_sri_document_id
        self.void(doc)
        with self.assertRaisesRegex(UserError, "voided"):
            doc._reissue(move)

    def test_the_flow_ignores_a_voided_document(self):
        move = self.authorized_invoice()
        doc = move.l10n_ec_sri_document_id
        self.void(doc)
        queries = len(self.fake.received)
        self.run_cron()
        self.assertEqual(doc.state, "voided")
        self.assertEqual(len(self.fake.received), queries)
        for action in (
            doc.action_send,
            doc.action_check,
            doc.action_retry,
            doc.action_regenerate_ride,
        ):
            with self.assertRaises(UserError):
                action()

    # -- documents that were never authorized keep their behavior -------------------

    def test_a_rejected_document_still_resets_and_cancels_without_voiding(self):
        self.set_scenario("returned_35")
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.run_cron()
        self.assertEqual(doc.state, "rejected")
        move.button_draft()
        self.assertEqual(move.state, "draft")
        move.button_cancel()
        self.assertEqual(move.state, "cancel")
        self.assertEqual(doc.state, "rejected")

    # -- credit notes ----------------------------------------------------------------

    def test_a_credit_note_is_voided_like_an_invoice(self):
        invoice = self.authorized_invoice()
        credit = self.make_invoice(move_type="out_refund", reversed_entry_id=invoice.id)
        self.run_cron()
        doc = credit.l10n_ec_sri_document_id
        self.assertEqual(doc.state, "authorized")
        with self.assertRaisesRegex(UserError, "Mark as voided in SRI"):
            credit.button_draft()
        self.void(doc)
        credit.button_draft()
        credit.button_cancel()
        self.assertEqual(credit.state, "cancel")
        self.assertEqual(invoice.l10n_ec_sri_state, "authorized")

    # -- UI ----------------------------------------------------------------------------

    def test_the_move_button_opens_the_wizard_for_its_document(self):
        move = self.authorized_invoice()
        action = move.with_user(self.sri_manager).action_l10n_ec_sri_mark_voided()
        self.assertEqual(action["res_model"], "l10n_ec.sri.void.wizard")
        self.assertEqual(
            action["context"]["default_document_id"], move.l10n_ec_sri_document_id.id
        )

    def test_an_accountant_cannot_open_the_wizard(self):
        move = self.authorized_invoice()
        wizard = self.env["l10n_ec.sri.void.wizard"].with_user(self.sri_biller)
        with self.assertRaises(AccessError):
            wizard.create({"document_id": move.l10n_ec_sri_document_id.id})

    def test_the_voided_filter_finds_the_invoice(self):
        move = self.authorized_invoice()
        self.void(move.l10n_ec_sri_document_id)
        found = self.env["account.move"].search([("l10n_ec_sri_state", "=", "voided")])
        self.assertIn(move, found)

    def test_the_buttons_are_manager_only_and_only_for_authorized_documents(self):
        from lxml import etree

        move_view = self.env.ref("l10n_ec_sri.view_move_form")
        node = etree.fromstring(move_view.arch_db.encode()).xpath(
            "//button[@name='action_l10n_ec_sri_mark_voided']"
        )[0]
        self.assertEqual(node.get("groups"), "l10n_ec_sri.group_sri_manager")
        self.assertIn("authorized", node.get("attrs"))
        doc_view = self.env.ref("l10n_ec_sri.view_sri_document_form")
        node = etree.fromstring(doc_view.arch_db.encode()).xpath(
            "//button[@name='action_open_void_wizard']"
        )[0]
        self.assertEqual(node.get("groups"), "l10n_ec_sri.group_sri_manager")
        self.assertIn("authorized", node.get("attrs"))


@tagged("post_install", "-at_install")
class TestVoidingWithholding(VoidingMixin, WithholdCommon):
    def test_a_withholding_is_voided_then_cancelled_and_the_bill_is_free(self):
        bill = self.make_bill()
        action = self.withhold(bill, income=self.wh_income, vat=self.wh_vat30)
        move = self.env["account.move"].browse(action["res_id"])
        doc = move.l10n_ec_sri_document_id
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        with self.assertRaisesRegex(UserError, "Mark as voided in SRI"):
            move.button_draft()
        self.void(doc)
        move.button_draft()
        move.button_cancel()
        self.assertEqual(move.state, "cancel")
        self.assertEqual(doc.state, "voided")
        bill.button_draft()
        self.assertEqual(bill.state, "draft")

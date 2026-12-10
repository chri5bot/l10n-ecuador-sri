from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from sri_ec.access_key import is_valid_access_key
from sri_ec.signing import verify_xml

from .common import SriFlowCommon


@tagged("post_install", "-at_install")
class TestDocumentFlow(SriFlowCommon):
    def _document(self, move):
        return move.l10n_ec_sri_document_id

    def test_posting_creates_a_signed_document_without_calling_the_sri(self):
        move = self.make_invoice()
        doc = self._document(move)
        self.assertEqual(doc.state, "signed")
        self.assertEqual(doc.doc_type, "01")
        self.assertEqual(doc.environment, "pruebas")
        self.assertTrue(is_valid_access_key(doc.access_key))
        self.assertTrue(verify_xml(doc._get_signed_xml()))
        self.assertFalse(self.fake.received)

    def test_posting_schedules_the_cron(self):
        cron = self.env.ref("l10n_ec_sri.ir_cron_process_documents")
        before = self.env["ir.cron.trigger"].search_count([("cron_id", "=", cron.id)])
        self.make_invoice()
        after = self.env["ir.cron.trigger"].search_count([("cron_id", "=", cron.id)])
        self.assertGreater(after, before)

    def test_authorized_full_flow(self):
        move = self.make_invoice()
        doc = self._document(move)
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.authorization_number, doc.access_key)
        self.assertTrue(doc.authorization_date)
        self.assertIn(b"<estado>AUTORIZADO</estado>", doc._get_authorized_xml())
        self.assertIn(doc.access_key, self.fake.received)
        self.assertFalse(doc.needs_review)

    def test_access_key_is_stored_unique_and_stable(self):
        move = self.make_invoice()
        doc = self._document(move)
        key = doc.access_key
        self.run_cron()
        self.assertEqual(doc.access_key, key)
        with self.assertRaises(Exception):
            with self.cr.savepoint():
                with mute_logger("odoo.sql_db"):
                    doc.copy(
                        {
                            "move_id": self.make_invoice().id,
                            "access_key": doc.access_key,
                        }
                    )

    def test_returned_35_then_fix_and_retry_keeps_the_key(self):
        self.set_scenario("returned_35")
        move = self.make_invoice()
        doc = self._document(move)
        key = doc.access_key
        self.run_cron()
        self.assertEqual(doc.state, "rejected")
        message = doc.sri_message_ids.filtered(lambda m: m.identifier == "35")
        self.assertEqual(message.classification, "fix_document")
        self.assertIn("same", message.recommended_action.lower())
        self.assertTrue(doc.needs_review)
        self.fake.reset()
        doc.action_retry()
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.access_key, key)
        self.assertFalse(doc.needs_review)

    def test_reset_to_draft_fix_and_repost_keeps_the_key(self):
        self.set_scenario("returned_35")
        move = self.make_invoice()
        doc = self._document(move)
        key, name = doc.access_key, move.name
        self.run_cron()
        self.fake.reset()
        move.button_draft()
        move.invoice_line_ids[0].quantity = 3
        move.action_post()
        self.assertEqual(move.name, name)
        self.assertEqual(self._document(move), doc)
        self.assertEqual(doc.access_key, key)
        self.assertEqual(doc.state, "signed")
        self.run_cron()
        self.assertEqual(doc.state, "authorized")

    def test_changing_the_date_of_a_rejected_document_is_refused(self):
        self.set_scenario("returned_35")
        move = self.make_invoice()
        self.run_cron()
        move.button_draft()
        move.invoice_date = move.invoice_date - timedelta(days=1)
        with self.assertRaises(UserError):
            move.action_post()

    def test_returned_43_queries_instead_of_resending(self):
        self.set_scenario("returned_43")
        doc = self._document(self.make_invoice())
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(
            doc.sri_message_ids.filtered(lambda m: m.identifier == "43")[
                :1
            ].classification,
            "query_authorization",
        )

    def test_processing_70_stays_pending_until_authorized(self):
        self.set_scenario("processing_70", queries=2)
        doc = self._document(self.make_invoice())
        model = self.env["l10n_ec.sri.document"]
        now = fields.Datetime.now()
        model._cron_process(now=now)  # send
        self.assertEqual(doc.state, "sent")
        model._cron_process(now=now + timedelta(minutes=20))  # 1st query: EN PROCESO
        self.assertEqual(doc.state, "pending")
        self.run_cron(rounds=4)
        self.assertEqual(doc.state, "authorized")
        self.assertGreaterEqual(doc.attempts, 3)

    def test_backoff_defers_the_query(self):
        doc = self._document(self.make_invoice())
        model = self.env["l10n_ec.sri.document"]
        now = fields.Datetime.now()
        model._cron_process(now=now)
        self.assertEqual(doc.state, "sent")
        self.assertGreater(doc.next_attempt_at, now)
        model._cron_process(now=now + timedelta(seconds=1))  # too early: nothing
        self.assertEqual(doc.attempts, 0)
        model._cron_process(now=doc.next_attempt_at)
        self.assertEqual(doc.state, "authorized")

    def test_timeout_queries_before_any_resend(self):
        self.env["ir.config_parameter"].sudo().set_param("l10n_ec_sri.timeout", "1,1")
        self.set_scenario("timeout", delay=3)
        doc = self._document(self.make_invoice())
        model = self.env["l10n_ec.sri.document"]
        now = fields.Datetime.now()
        model._cron_process(now=now)
        self.assertEqual(doc.state, "error_transient")
        self.set_scenario("authorized")
        model._cron_process(now=now + timedelta(minutes=20))
        self.assertEqual(doc.state, "authorized")  # the query found it; no resend

    def test_server_error_is_transient_and_recovers(self):
        self.set_scenario("server_error_500")
        doc = self._document(self.make_invoice())
        model = self.env["l10n_ec.sri.document"]
        now = fields.Datetime.now()
        model._cron_process(now=now)
        self.assertEqual(doc.state, "error_transient")
        self.fake.reset()
        self.run_cron()
        self.assertEqual(doc.state, "authorized")

    def test_not_authorized_39_needs_a_fix(self):
        self.set_scenario("not_authorized_39")
        doc = self._document(self.make_invoice())
        self.run_cron()
        self.assertEqual(doc.state, "not_authorized")
        self.assertTrue(doc.needs_review)
        self.assertIn("39", doc.sri_message_ids.mapped("identifier"))

    def test_gives_up_after_24_hours_without_resending(self):
        self.set_scenario("processing_70", queries=999)
        doc = self._document(self.make_invoice())
        model = self.env["l10n_ec.sri.document"]
        now = fields.Datetime.now()
        model._cron_process(now=now)
        model._cron_process(now=now + timedelta(hours=25))
        self.assertEqual(doc.state, "sent")
        self.assertTrue(doc.needs_review)
        self.assertEqual(len(self.fake.received), 1)

    def test_manual_check_authorization(self):
        self.set_scenario("processing_70", queries=1)
        doc = self._document(self.make_invoice())
        model = self.env["l10n_ec.sri.document"]
        model._cron_process(now=fields.Datetime.now())
        doc.action_check()
        self.assertEqual(doc.state, "pending")
        doc.action_check()
        self.assertEqual(doc.state, "authorized")

    def test_manual_send_processes_a_signed_document(self):
        doc = self._document(self.make_invoice())
        doc.action_send()
        self.assertEqual(doc.state, "sent")

    def test_credit_and_debit_notes_are_authorized_too(self):
        invoice = self.make_invoice()
        self.run_cron()
        credit = self.make_invoice(
            move_type="out_refund", reversed_entry_id=invoice.id, ref="Devolución"
        )
        debit = self.make_invoice(debit_origin_id=invoice.id)
        self.assertEqual(self._document(credit).doc_type, "04")
        self.assertEqual(self._document(debit).doc_type, "05")
        self.run_cron()
        self.assertEqual(self._document(credit).state, "authorized")
        self.assertEqual(self._document(debit).state, "authorized")

    def test_credit_notes_number_themselves_in_their_own_series(self):
        invoice = self.make_invoice()
        first = self.make_invoice(move_type="out_refund", reversed_entry_id=invoice.id)
        second = self.make_invoice(move_type="out_refund", reversed_entry_id=invoice.id)
        self.assertEqual(first.name, "NotCr 001-001-000000001")
        self.assertEqual(second.name, "NotCr 001-001-000000002")
        self.assertEqual(invoice.name, "Fact 001-001-000000001", "own series")

    def test_the_number_of_an_sri_credit_note_is_not_asked_for(self):
        draft = self.make_invoice(move_type="out_refund", post=False)
        self.assertTrue(draft.l10n_ec_sri_auto_number)
        plain = self.make_invoice(post=False, journal_id=self.journal.id)
        self.assertTrue(plain.l10n_ec_sri_auto_number)
        self.journal.l10n_ec_sri_enabled = False
        self.assertFalse(draft.l10n_ec_sri_auto_number)

    def test_a_rejected_credit_note_keeps_its_number_when_reposted(self):
        self.set_scenario("returned_35")
        invoice = self.make_invoice()
        credit = self.make_invoice(move_type="out_refund", reversed_entry_id=invoice.id)
        name = credit.name
        self.run_cron()
        self.assertEqual(self._document(credit).state, "rejected")
        self.fake.reset()
        credit.button_draft()
        credit.action_post()
        self.assertEqual(credit.name, name)
        another = self.make_invoice(
            move_type="out_refund", reversed_entry_id=invoice.id
        )
        self.assertEqual(another.name, "NotCr 001-001-000000002")

    def test_other_journals_and_vendor_bills_are_untouched(self):
        self.journal.l10n_ec_sri_enabled = False
        move = self.make_invoice()
        self.assertFalse(self._document(move))
        self.journal.l10n_ec_sri_enabled = True

    def test_post_without_certificate_is_blocked(self):
        self.certificate.active = False
        move = self.make_invoice(post=False)
        with self.assertRaises(UserError) as ctx:
            move.action_post()
        self.assertIn("certificate", str(ctx.exception).lower())
        self.assertEqual(move.state, "draft")

    def test_missing_certificate_message_names_the_community_menu(self):
        self.certificate.active = False
        move = self.make_invoice(post=False)
        with self.assertRaises(UserError) as ctx:
            move.action_post()
        self.assertIn(
            "Invoicing > Configuration > SRI Certificates", str(ctx.exception)
        )
        self.assertNotIn("Accounting", str(ctx.exception))

    def test_post_with_expired_certificate_is_blocked(self):
        self.certificate.valid_to = fields.Datetime.now() - timedelta(days=1)
        move = self.make_invoice(post=False)
        with self.assertRaises(UserError):
            move.action_post()

    def test_authorized_documents_cannot_be_reset_or_cancelled(self):
        move = self.make_invoice()
        self.run_cron()
        with self.assertRaises(UserError):
            move.button_draft()
        with self.assertRaises(UserError):
            move.button_cancel()

    def test_documents_in_flight_cannot_be_reset(self):
        move = self.make_invoice()
        with self.assertRaises(UserError):
            move.button_draft()

    def test_reset_error_shows_the_state_label_not_the_raw_value(self):
        move = self.make_invoice()
        with self.assertRaises(UserError) as ctx:
            move.button_draft()
        self.assertIn("(Signed)", str(ctx.exception))
        self.assertNotIn("(signed)", str(ctx.exception))
        self.run_cron()
        with self.assertRaises(UserError) as ctx:
            move.button_cancel()
        self.assertIn("(Authorized)", str(ctx.exception))

    def test_invalid_mapping_blocks_the_post(self):
        move = self.make_invoice(
            [(10.0, 1.0, self.env["account.tax"], 0.0)], post=False
        )
        with self.assertRaises(UserError):
            move.action_post()
        self.assertEqual(move.state, "draft")

    def test_cron_isolates_failures(self):
        good = self._document(self.make_invoice())
        bad = self._document(self.make_invoice())
        bad.signed_xml = False  # corrupt: cannot be sent
        with mute_logger("odoo.addons.l10n_ec_sri.models.sri_document"):
            self.run_cron(rounds=2)
        self.assertEqual(good.state, "authorized")
        self.assertTrue(bad.needs_review)

    def test_cron_commits_outside_any_savepoint(self):
        doc = self._document(self.make_invoice())
        with self.real_commit_semantics() as inside:
            self.run_cron()
        self.assertEqual(inside, [], "a COMMIT ran inside a savepoint")
        self.assertEqual(doc.state, "authorized")
        self.assertFalse(doc.needs_review)
        self.assertEqual(doc.ride_state, "done")

    def test_cron_isolates_failures_with_real_commits(self):
        good = self._document(self.make_invoice())
        bad = self._document(self.make_invoice())
        bad.signed_xml = False  # corrupt: cannot be sent
        with (
            self.real_commit_semantics() as inside,
            mute_logger("odoo.addons.l10n_ec_sri.models.sri_document"),
        ):
            self.run_cron(rounds=2)
        self.assertEqual(inside, [])
        self.assertEqual(good.state, "authorized")
        self.assertTrue(bad.needs_review)
        self.assertEqual(bad.state, "signed")


@tagged("post_install", "-at_install")
class TestEndpoint(SriFlowCommon):
    def _url(self, move):
        return move.l10n_ec_sri_document_id._client().authorization_url

    def test_fake_url_is_used_in_testing_with_the_dev_flag(self):
        self.assertTrue(self._url(self.make_invoice()).startswith(self.fake.url))

    def test_fake_url_is_ignored_without_the_dev_flag(self):
        self.company.l10n_ec_sri_dev_mode = False
        self.assertIn("celcer.sri.gob.ec", self._url(self.make_invoice()))

    def test_fake_url_is_never_used_in_production(self):
        self.company.l10n_ec_sri_dev_mode = False
        self.company.l10n_ec_sri_environment = "produccion"
        url = self._url(self.make_invoice())
        self.assertIn("//cel.sri.gob.ec", url)
        self.assertNotIn(self.fake.url, url)

    def test_dev_mode_cannot_be_enabled_in_production(self):
        self.company.l10n_ec_sri_dev_mode = False
        with self.assertRaises(ValidationError):
            self.company.write(
                {"l10n_ec_sri_environment": "produccion", "l10n_ec_sri_dev_mode": True}
            )

    def test_a_document_keeps_its_environment_when_the_company_switches(self):
        move = self.make_invoice()
        self.company.l10n_ec_sri_dev_mode = False
        self.company.l10n_ec_sri_environment = "produccion"
        document = move.l10n_ec_sri_document_id
        self.assertEqual(document.environment, "pruebas")
        self.assertIn("celcer", document._client().authorization_url)

    def test_a_broken_timeout_parameter_falls_back_to_the_default(self):
        self.env["ir.config_parameter"].sudo().set_param("l10n_ec_sri.timeout", "oops")
        document = self.make_invoice().l10n_ec_sri_document_id
        self.assertEqual(document._client().timeout, (5.0, 30.0))

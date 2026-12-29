from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import SriFlowCommon

QUERY_BUDGET_POST = 60  # measured: 56 queries (51 before the reimbursements read); posting must stay cheap
# One cron run sends, authorizes and renders the RIDE of three invoices (stubbed PDF);
# measured: 169 queries, about 56 per document.
QUERY_BUDGET_CRON_PER_DOCUMENT = 70


@tagged("post_install", "-at_install")
class TestSriFlow(SriFlowCommon):
    # -- posting ---------------------------------------------------------------------

    def test_post_signs_and_schedules_the_send(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.assertTrue(doc)
        self.assertEqual(doc.state, "signed")
        self.assertEqual(len(doc.access_key), 49)
        self.assertEqual(move.l10n_ec_sri_access_key, doc.access_key)
        self.assertEqual(doc.environment, "pruebas")
        self.assertIn(b"<ds:Signature", doc.signed_attachment_id.raw)
        self.assertEqual(self.fake.received, {})  # nothing is sent inside the post
        cron = self.cron_process_trigger()
        triggers = self.env["ir.cron.trigger"].search([("cron_id", "=", cron.id)])
        self.assertTrue(triggers)

    def test_full_flow_authorization(self):
        move = self.make_invoice()
        doc = self.process(move.l10n_ec_sri_document_id)
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(move.l10n_ec_sri_state, "authorized")
        self.assertEqual(doc.authorization_number, doc.access_key)
        self.assertTrue(doc.authorization_date)
        self.assertIn(doc.access_key, self.fake.received)
        self.assertIn(b"<autorizacion>", doc.authorized_attachment_id.raw)
        names = move.attachment_ids.mapped("name")
        self.assertTrue(any(n.endswith(".xml") for n in names))
        self.assertTrue(any(n.endswith(".pdf") for n in names))

    def test_authorization_emails_xml_and_ride(self):
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        mail = self.env["mail.mail"].search(
            [("model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertTrue(mail)
        self.assertEqual(len(mail.attachment_ids), 2)
        self.assertIn("cliente@example.com", mail.email_to + mail.recipient_ids.email)

    def test_email_uses_the_module_template_when_the_company_has_none(self):
        # Companies created before the module was installed have an empty field.
        self.company.l10n_ec_sri_email_template_id = False
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        self.assertTrue(move.l10n_ec_sri_document_id.email_sent)
        self.assertTrue(
            self.env["mail.mail"].search(
                [("model", "=", "account.move"), ("res_id", "=", move.id)]
            )
        )

    def test_email_can_be_disabled(self):
        self.company.l10n_ec_sri_send_email = False
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        self.assertFalse(
            self.env["mail.mail"].search(
                [("model", "=", "account.move"), ("res_id", "=", move.id)]
            )
        )

    def test_post_requires_an_active_certificate(self):
        self.certificate.is_active = False
        self.addCleanup(self.certificate.write, {"is_active": True})
        move = self.make_invoice(post=False)
        with self.assertRaisesRegex(UserError, "certificate"):
            move.action_post()
        self.assertEqual(move.state, "draft")

    def test_journal_without_the_flag_never_creates_documents(self):
        self.journal.l10n_ec_sri_enabled = False
        move = self.make_invoice()
        self.assertEqual(move.state, "posted")
        self.assertFalse(move.l10n_ec_sri_document_id)
        self.assertFalse(
            self.env["l10n_ec.sri.document"].search([("move_id", "=", move.id)])
        )
        credit = self.make_credit_note(move, post=True)
        self.assertFalse(credit.l10n_ec_sri_document_id)

    def test_flag_is_per_journal(self):
        other = self.journal.copy({"name": "Other sales", "code": "OSL"})
        self.assertFalse(other.l10n_ec_sri_enabled)  # opt-in, never copied
        move = self.make_invoice(journal_id=other.id)
        self.assertFalse(move.l10n_ec_sri_document_id)
        self.assertTrue(self.make_invoice().l10n_ec_sri_document_id)

    def test_billing_user_can_post(self):
        move = self.make_invoice(post=False)
        move.with_user(self.accountant).action_post()
        self.assertEqual(move.l10n_ec_sri_state, "signed")

    # -- SRI answers -----------------------------------------------------------------

    def test_returned_35_then_fix_and_retry_keeps_the_key(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        key = doc.access_key
        self.fake.set_scenario(key, "returned_35")
        self.process(doc)
        self.assertEqual(doc.state, "rejected")
        self.assertTrue(doc.needs_review)
        self.assertEqual(move.l10n_ec_sri_state, "rejected")
        self.assertEqual(doc.sri_message_ids.mapped("identifier"), ["35"])
        self.assertEqual(doc.sri_message_ids.classification, "fix_document")
        self.assertIn("35", move.l10n_ec_sri_error_help)
        self.assertTrue(
            self.env["mail.activity"].search(
                [("res_model", "=", "account.move"), ("res_id", "=", move.id)]
            )
        )
        self.fake.set_scenario(key, "authorized")
        move.action_l10n_ec_sri_retry()
        self.assertEqual(doc.access_key, key)
        self.assertEqual(doc.state, "authorized")
        self.assertFalse(doc.needs_review)
        self.assertEqual(key[30:39], move.l10n_latam_document_number[-9:])

    def test_retry_clears_review_even_if_the_sri_is_unavailable(self):
        doc = self.make_invoice().l10n_ec_sri_document_id
        key = doc.access_key
        self.fake.set_scenario(key, "returned_35")
        self.process(doc)
        self.assertEqual(doc.state, "rejected")
        self.assertTrue(doc.needs_review)
        self.fake.set_scenario(key, "server_error_500", times=1)
        doc.action_retry()
        self.assertEqual(doc.state, "error_transient")
        self.assertFalse(doc.needs_review)
        self.assertEqual(doc.access_key, key)

    def test_43_queries_instead_of_resending(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_43")
        from ..models import sri_document

        with patch.object(
            sri_document.SriClient,
            "send",
            autospec=True,
            side_effect=sri_document.SriClient.send,
        ) as send:
            self.process(doc)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(doc.state, "authorized")

    def test_70_waits_and_a_later_cron_run_authorizes(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "processing_70", queries=1)
        self.process(doc)
        self.assertEqual(doc.state, "pending")
        self.assertTrue(doc.next_attempt_at)
        self.assertGreater(doc.next_attempt_at, fields.Datetime.now())
        # The cron ignores it until the backoff expires...
        self.env["l10n_ec.sri.document"]._cron_process_documents()
        self.assertEqual(doc.state, "pending")
        # ...and picks it up afterwards.
        doc.write(
            {
                "next_attempt_at": fields.Datetime.now() - timedelta(seconds=1),
                "last_attempt_at": fields.Datetime.now() - timedelta(hours=1),
            }
        )
        self.env["l10n_ec.sri.document"]._cron_process_documents()
        self.assertEqual(doc.state, "authorized")

    def test_stopped_pending_document_does_not_starve_a_posted_invoice(self):
        doc = self.make_invoice().l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "processing_70", queries=999)
        self.process(doc)
        self.assertEqual(doc.state, "pending")
        doc.write(
            {
                "since": fields.Datetime.now() - timedelta(hours=25),
                "next_attempt_at": False,
            }
        )
        later_doc = self.make_invoice().l10n_ec_sri_document_id
        model = self.env["l10n_ec.sri.document"]
        model._cron_process_documents(limit=1)
        self.assertTrue(doc.needs_review)
        self.assertFalse(doc.next_attempt_at)
        self.assertEqual(doc.state, "pending")
        self.assertEqual(later_doc.state, "signed")
        self.assertNotIn(later_doc.access_key, self.fake.received)
        model._cron_process_documents(limit=1)
        self.assertEqual(later_doc.state, "authorized")
        self.assertIn(later_doc.access_key, self.fake.received)
        self.assertTrue(doc.needs_review)
        self.assertEqual(doc.state, "pending")

    def test_stopped_unavailable_document_posts_attention_only_once(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "server_error_500")
        self.process(doc)
        self.assertEqual(doc.state, "error_transient")
        self.assertEqual(doc.answer_batch, 0)
        doc.write(
            {
                "since": fields.Datetime.now() - timedelta(hours=25),
                "next_attempt_at": False,
            }
        )
        note_domain = [
            ("model", "=", "account.move"),
            ("res_id", "=", move.id),
            ("subtype_id", "=", self.env.ref("mail.mt_note").id),
        ]
        activity_domain = [
            ("res_model", "=", "account.move"),
            ("res_id", "=", move.id),
            (
                "activity_type_id",
                "=",
                self.env.ref("mail.mail_activity_data_warning").id,
            ),
        ]
        notes_before = self.env["mail.message"].search_count(note_domain)
        activities_before = self.env["mail.activity"].search_count(activity_domain)
        for _run in range(2):
            self.env["l10n_ec.sri.document"]._cron_process_documents()
            self.assertEqual(
                self.env["mail.message"].search_count(note_domain), notes_before + 1
            )
            self.assertEqual(
                self.env["mail.activity"].search_count(activity_domain),
                activities_before + 1,
            )
        self.assertTrue(doc.needs_review)
        self.assertFalse(doc.next_attempt_at)
        self.assertEqual(doc.answer_batch, 0)
        # A manual query during the outage reaches STOP again without another answer.
        doc.action_check_authorization()
        self.assertEqual(doc.attempts, 1)
        self.assertEqual(doc.answer_batch, 0)
        self.assertEqual(
            self.env["mail.message"].search_count(note_domain), notes_before + 1
        )
        self.assertEqual(
            self.env["mail.activity"].search_count(activity_domain),
            activities_before + 1,
        )

    def test_manual_check_authorizes_a_stopped_document_without_another_note(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        key = doc.access_key
        self.fake.set_scenario(key, "processing_70", queries=999)
        self.process(doc)
        self.assertEqual(doc.state, "pending")
        doc.write(
            {
                "since": fields.Datetime.now() - timedelta(hours=25),
                "next_attempt_at": False,
            }
        )
        self.env["l10n_ec.sri.document"]._cron_process_documents()
        self.assertTrue(doc.needs_review)
        self.assertEqual(len(self._warnings(move)), 1)
        note_domain = [
            ("model", "=", "account.move"),
            ("res_id", "=", move.id),
            ("subtype_id", "=", self.env.ref("mail.mt_note").id),
        ]
        notes_before = self.env["mail.message"].search_count(note_domain)
        attempts_before = doc.attempts
        self.fake.register_voucher(key, doc.signed_attachment_id.raw)
        doc.action_check_authorization()
        self.assertEqual(doc.attempts, attempts_before + 1)
        self.assertEqual(doc.state, "authorized")
        self.assertFalse(doc.needs_review)
        self.assertFalse(self._warnings(move))
        self.assertEqual(doc.access_key, key)
        self.assertEqual(
            self.env["mail.message"].search_count(note_domain), notes_before
        )

    def test_timeout_is_transient_and_a_query_recovers_it(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "timeout", times=1, delay=12)
        self.process(doc)
        self.assertEqual(doc.state, "error_transient")
        self.assertIn(doc.access_key, self.fake.received)
        move.action_l10n_ec_sri_check_authorization()
        self.assertEqual(doc.state, "authorized")

    def test_not_authorized_shows_messages_and_allows_retry(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "not_authorized_39")
        self.process(doc)
        self.assertEqual(doc.state, "not_authorized")
        self.assertEqual(doc.sri_message_ids.mapped("identifier"), ["39"])
        self.assertTrue(move.l10n_ec_sri_error_help)
        self.fake.reset()  # the simulator keeps verdicts per key: start from scratch
        move.action_l10n_ec_sri_retry()
        self.assertEqual(doc.state, "authorized")

    def test_server_error_keeps_the_document_retryable(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "server_error_500", times=1)
        self.process(doc)
        self.assertEqual(doc.state, "error_transient")
        self.assertEqual(doc.attempts, 0)

    def _warnings(self, move):
        return move.activity_search(["mail.mail_activity_data_warning"])

    def test_retry_closes_the_warning_activity(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        own = move.activity_schedule(
            "mail.mail_activity_data_warning", summary="Call the customer"
        )
        own.automated = False
        self.fake.set_scenario(doc.access_key, "returned_35", times=1)
        self.process(doc)
        self.assertEqual(doc.state, "rejected")
        self.assertEqual(len(self._warnings(move)), 1)
        move.action_l10n_ec_sri_retry()
        self.assertEqual(doc.state, "authorized")
        self.assertFalse(self._warnings(move))
        self.assertTrue(own.exists(), "activities added by a user are kept")

    def test_posting_a_fixed_document_closes_the_warning_activity(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_35", times=1)
        self.process(doc)
        move.button_draft()
        move.action_post()
        self.assertEqual(doc.state, "signed")
        self.assertFalse(self._warnings(move))

    def test_a_second_rejection_warns_again(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_35")
        self.process(doc)
        move.action_l10n_ec_sri_retry()
        self.assertEqual(doc.state, "rejected")
        self.assertEqual(len(self._warnings(move)), 1)

    # -- protections -----------------------------------------------------------------

    def test_authorized_documents_cannot_be_reset_or_cancelled(self):
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        with self.assertRaisesRegex(UserError, "credit note"):
            move.button_draft()
        with self.assertRaisesRegex(UserError, "credit note"):
            move.button_cancel()

    def test_missing_certificate_message_names_the_community_menu(self):
        self.certificate.is_active = False
        move = self.make_invoice(post=False)
        with self.assertRaises(UserError) as ctx:
            move.action_post()
        self.assertIn(
            "Invoicing > Configuration > SRI Ecuador > Certificates", str(ctx.exception)
        )
        self.assertNotIn("Accounting", str(ctx.exception))

    def test_retry_is_refused_for_authorized_documents(self):
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        with self.assertRaises(UserError):
            move.action_l10n_ec_sri_retry()

    def test_retry_refuses_to_change_the_access_key(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_35")
        self.process(doc)
        self.company.vat = "0991234567001"
        self.addCleanup(self.company.write, {"vat": "1799000012001"})
        with self.assertRaisesRegex(UserError, "access key"):
            move.action_l10n_ec_sri_retry()

    def test_download_xml_action(self):
        move = self.make_invoice()
        doc = self.process(move.l10n_ec_sri_document_id)
        action = move.action_l10n_ec_sri_download_xml()
        self.assertIn(str(doc.authorized_attachment_id.id), action["url"])

    def test_send_button_processes_a_signed_document(self):
        move = self.make_invoice()
        move.action_l10n_ec_sri_send()
        self.assertEqual(move.l10n_ec_sri_state, "authorized")

    # -- credit and debit notes ------------------------------------------------------

    def test_credit_note_is_authorized(self):
        invoice = self.make_invoice()
        self.process(invoice.l10n_ec_sri_document_id)
        credit = self.make_credit_note(invoice, post=True)
        doc = credit.l10n_ec_sri_document_id
        self.assertEqual(doc.doc_type, "04")
        self.process(doc)
        self.assertEqual(doc.state, "authorized")
        xml = self.fake.received[doc.access_key]
        self.assertIn(b"<notaCredito", xml)
        self.assertIn(invoice.l10n_latam_document_number.encode(), xml)

    def test_debit_note_is_authorized(self):
        invoice = self.make_invoice()
        self.process(invoice.l10n_ec_sri_document_id)
        debit = self.make_debit_note(invoice, post=True)
        doc = debit.l10n_ec_sri_document_id
        self.assertEqual(doc.doc_type, "05")
        self.process(doc)
        self.assertEqual(doc.state, "authorized")
        self.assertIn(b"<notaDebito", self.fake.received[doc.access_key])

    # -- performance -----------------------------------------------------------------

    def test_post_query_budget(self):
        move = self.make_invoice(post=False)
        move.invalidate_recordset()
        with self.assertQueryCount(QUERY_BUDGET_POST):
            move.action_post()

    def test_cron_query_budget_per_document(self):
        for _i in range(3):
            self.make_invoice()
        self.env.invalidate_all()
        model = self.env["l10n_ec.sri.document"]
        with self.assertQueryCount(default=3 * QUERY_BUDGET_CRON_PER_DOCUMENT):
            model._cron_process_documents()
            self.env.flush_all()
        self.assertEqual(set(model.search([]).mapped("state")), {"authorized"})

    # -- fixing a rejected document by resetting it to draft ------------------------

    def test_reset_to_draft_fix_and_repost_reuses_the_key(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        key, name = doc.access_key, move.name
        self.fake.set_scenario(key, "returned_35")
        self.process(doc)
        self.assertTrue(doc.needs_review)
        move.button_draft()
        move.invoice_line_ids.price_unit = 120.0
        self.fake.reset()
        move.action_post()
        self.assertEqual(move.name, name)
        self.assertEqual(doc.access_key, key)
        self.assertEqual(doc.state, "signed")
        self.assertFalse(doc.needs_review)
        self.process(doc)
        self.assertEqual(doc.state, "authorized")
        self.assertIn(b"240.00", self.fake.received[key])

    def test_documents_in_flight_cannot_be_reset(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "processing_70", queries=5)
        self.process(doc)
        self.assertEqual(doc.state, "pending")
        with self.assertRaisesRegex(UserError, "already sent"):
            move.button_draft()

    # -- signed documents whose invoices are no longer posted ------------------------

    def test_cron_skips_signed_document_after_reset_to_draft(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        move.button_draft()
        self.assertEqual(move.state, "draft")
        self.env["l10n_ec.sri.document"]._cron_process_documents()
        self.assertEqual(self.fake.received, {})
        self.assertEqual(doc.state, "signed")

    def test_cron_skips_signed_document_after_cancel(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        move.button_cancel()
        self.assertEqual(move.state, "cancel")
        self.env["l10n_ec.sri.document"]._cron_process_documents()
        self.assertEqual(self.fake.received, {})
        self.assertEqual(doc.state, "signed")

    def test_unposted_signed_document_does_not_starve_a_posted_invoice(self):
        stale = self.make_invoice()
        stale_doc = stale.l10n_ec_sri_document_id
        stale.button_draft()
        posted = self.make_invoice()
        posted_doc = posted.l10n_ec_sri_document_id
        self.env["l10n_ec.sri.document"]._cron_process_documents(limit=1)
        self.assertEqual(set(self.fake.received), {posted_doc.access_key})
        self.assertEqual(posted_doc.state, "authorized")
        self.assertEqual(stale_doc.state, "signed")

    def test_send_refuses_signed_document_after_reset_to_draft(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        move.button_draft()
        with self.assertRaisesRegex(UserError, "not posted"):
            doc.action_send()
        self.assertEqual(self.fake.received, {})
        self.assertEqual(doc.state, "signed")

    def test_repost_after_skipped_cron_keeps_the_key_and_authorizes(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        key, name = doc.access_key, move.name
        move.button_draft()
        self.env["l10n_ec.sri.document"]._cron_process_documents()
        self.assertEqual(self.fake.received, {})
        self.assertEqual(doc.state, "signed")
        move.action_post()
        self.assertEqual(move.l10n_ec_sri_document_id, doc)
        self.assertEqual(move.name, name)
        self.assertEqual(doc.access_key, key)
        self.env["l10n_ec.sri.document"]._cron_process_documents()
        self.assertEqual(doc.access_key, key)
        self.assertEqual(doc.state, "authorized")
        self.assertIn(key, self.fake.received)

    # -- access ------------------------------------------------------------------------

    def test_billing_users_read_but_do_not_write_documents(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id.with_user(self.accountant)
        self.assertEqual(len(doc.access_key), 49)
        with self.assertRaises(AccessError):
            doc.write({"state": "authorized"})
        with self.assertRaises(UserError):
            doc.unlink()

    def test_billing_users_see_the_sri_status_on_the_invoice(self):
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        as_biller = move.with_user(self.accountant)
        self.assertEqual(as_biller.l10n_ec_sri_state, "authorized")
        self.assertEqual(
            as_biller.l10n_ec_sri_authorization_number, move.l10n_ec_sri_access_key
        )

    # -- UI --------------------------------------------------------------------------

    def test_invoice_form_shows_the_error_banner_data(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_35")
        self.process(doc)
        with Form(move) as form:
            self.assertEqual(form.l10n_ec_sri_state, "rejected")
            self.assertIn("35", form.l10n_ec_sri_error_help)

    def test_rejected_filter_finds_the_invoice(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_35")
        self.process(doc)
        found = self.env["account.move"].search(
            [("l10n_ec_sri_state", "in", ("rejected", "not_authorized"))]
        )
        self.assertIn(move, found)

    def test_settings_form(self):
        with Form(self.env["res.config.settings"]) as form:
            self.assertEqual(form.l10n_ec_sri_environment, "pruebas")

    # -- i18n ------------------------------------------------------------------------

    def test_spanish_translations_are_loaded(self):
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_sri"], ["es_EC"], overwrite=True
        )
        self.certificate.is_active = False
        self.addCleanup(self.certificate.write, {"is_active": True})
        move = self.make_invoice(post=False)
        with self.assertRaisesRegex(UserError, "certificado de firma SRI activo"):
            move.with_context(lang="es_EC").action_post()

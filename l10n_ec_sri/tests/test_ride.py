import base64
import contextlib
import io
import types
from datetime import timedelta
from unittest import mock

from psycopg2.errors import InFailedSqlTransaction

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import SriFlowCommon

REPORT = "l10n_ec_sri.action_report_ride"
# Rendering the RIDE of an authorized invoice (HTML, barcode included) on a cold ORM
# cache with the asset bundles built: 15 queries measured on Odoo 16.
RIDE_QUERY_BUDGET = 20


@tagged("post_install", "-at_install")
class TestRide(SriFlowCommon):
    def _html(self, move):
        content, _kind = self.env["ir.actions.report"]._render_qweb_html(
            REPORT, move.ids
        )
        return content.decode()

    def _authorized(self, lines=None, **kw):
        move = self.make_invoice(lines, **kw)
        self.run_cron()
        self.assertEqual(move.l10n_ec_sri_state, "authorized")
        return move

    def test_ride_carries_the_mandatory_data(self):
        move = self._authorized(
            [(100.0, 2.0, self.tax_iva15, 10.0), (50.0, 1.0, self.tax_iva0, 0.0)]
        )
        doc = move.l10n_ec_sri_document_id
        html = self._html(move)
        for text in (
            self.company.name,
            "1799000012001",  # issuer RUC
            doc.access_key,
            doc.authorization_number,
            "PRUEBAS",
            "NORMAL",
            "1700000019001",  # buyer
            "PRUEBAS SERVICIO DE RENTAS INTERNAS",
            "Laptop 14",
            "LAP-14",
            "RUC Proveedor",
            "1790012345001",
            "compras@example.com",
            "OTROS CON UTILIZACIÓN DEL SISTEMA FINANCIERO",
            "data:image/png;base64,",  # barcode
        ):
            self.assertIn(text, html)
        # IVA 15% subtotal and IVA amount: 180.00 base, 27.00 tax; total 257.00
        self.assertIn("27.00", html)
        self.assertIn("257.00", html)

    def test_ride_query_budget(self):
        move = self._authorized()
        self._html(
            move
        )  # the first render builds the asset bundles: not the RIDE's cost
        self.env.invalidate_all()
        with self.assertQueryCount(default=RIDE_QUERY_BUDGET):
            self._html(move)

    def test_legends(self):
        self.company.l10n_ec_sri_gran_contribuyente = "NAC-DNCRASC20-00000001"
        html = self._html(self._authorized())
        self.assertIn("CONTRIBUYENTE RÉGIMEN RIMPE", html)
        self.assertIn("Agente de Retención", html)
        self.assertIn("Resolución No.", html)
        self.assertIn("5368", html)  # contribuyente especial
        self.assertIn("OBLIGADO A LLEVAR CONTABILIDAD", html)
        self.assertIn("Gran Contribuyente", html)
        self.assertIn("NAC-DNCRASC20-00000001", html)

    def test_zero_subtotals_are_hidden(self):
        html = self._html(self._authorized())
        self.assertIn("SUBTOTAL 15%", html)
        self.assertNotIn("SUBTOTAL 0%", html)
        self.assertNotIn("SUBTOTAL No objeto", html)

    def test_credit_note_ride_names_the_modified_document(self):
        invoice = self._authorized()
        credit = self._authorized(
            move_type="out_refund", reversed_entry_id=invoice.id, ref="Devolución"
        )
        html = self._html(credit)
        self.assertIn("NOTA DE CRÉDITO", html)
        self.assertIn("001-001-" + invoice.name[-9:], html)
        self.assertIn("Devolución", html)

    def test_debit_note_ride(self):
        invoice = self._authorized()
        debit = self._authorized(debit_origin_id=invoice.id)
        html = self._html(debit)
        self.assertIn("NOTA DE DÉBITO", html)

    def test_pdf_is_a_real_pdf_with_the_access_key(self):
        move = self._authorized()
        report = self.env["ir.actions.report"].with_context(
            force_report_rendering=True, l10n_ec_sri_real_pdf=True
        )
        pdf, kind = report._render_qweb_pdf(REPORT, move.ids)
        self.assertEqual(kind, "pdf")
        self.assertTrue(pdf.startswith(b"%PDF"))
        from pdfminer.high_level import extract_text

        text = extract_text(io.BytesIO(pdf)).replace(" ", "").replace("\n", "")
        self.assertIn(move.l10n_ec_sri_access_key, text)
        self.assertIn(self.company.name.replace(" ", ""), text)

    def test_pdf_keeps_accents_utf8(self):
        """The PDF body must be wrapped by the minimal layout (meta charset), or
        wkhtmltopdf decodes it as latin-1 and prints "DirecciÃ³n"."""
        move = self._authorized()
        report = self.env["ir.actions.report"].with_context(
            force_report_rendering=True, l10n_ec_sri_real_pdf=True
        )
        pdf, _kind = report._render_qweb_pdf(REPORT, move.ids)
        from pdfminer.high_level import extract_text

        text = extract_text(io.BytesIO(pdf))
        self.assertIn("Dirección Matriz", text)
        self.assertNotIn("Ã", text)

    def test_authorization_attaches_ride_and_xml(self):
        move = self._authorized()
        key = move.l10n_ec_sri_access_key
        attachments = self.env["ir.attachment"].search(
            [("res_model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(
            sorted(attachments.mapped("name")), [key + ".pdf", key + ".xml"]
        )
        pdf = attachments.filtered(lambda a: a.name.endswith(".pdf"))
        self.assertTrue(base64.b64decode(pdf.datas).startswith(b"%PDF"))

    def test_authorization_queues_the_email_with_both_files(self):
        move = self._authorized()
        mail = self.env["mail.mail"].search(
            [("model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(len(mail), 1)
        self.assertEqual(mail.state, "outgoing")
        self.assertIn("compras@example.com", mail.email_to)
        names = sorted(mail.attachment_ids.mapped("name"))
        self.assertEqual(
            names, [move.l10n_ec_sri_access_key + ext for ext in (".pdf", ".xml")]
        )

    def test_no_email_when_disabled_or_without_address(self):
        self.company.l10n_ec_sri_send_email = False
        move = self._authorized()
        self.assertFalse(
            self.env["mail.mail"].search(
                [("model", "=", "account.move"), ("res_id", "=", move.id)]
            )
        )
        self.company.l10n_ec_sri_send_email = True
        nomail = self.buyer.copy({"name": "SIN CORREO", "email": False})
        move = self._authorized(partner=nomail)
        self.assertFalse(
            self.env["mail.mail"].search(
                [("model", "=", "account.move"), ("res_id", "=", move.id)]
            )
        )

    def test_after_authorized_is_idempotent(self):
        move = self._authorized()
        move._l10n_ec_sri_after_authorized(move.l10n_ec_sri_document_id)
        attachments = self.env["ir.attachment"].search(
            [("res_model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(len(attachments), 2)
        mails = self.env["mail.mail"].search(
            [("model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(len(mails), 1)

    def test_print_action_is_available_on_invoices(self):
        report = self.env.ref(REPORT)
        self.assertEqual(report.model, "account.move")
        self.assertEqual(report.binding_model_id.model, "account.move")

    def test_first_render_never_commits_inside_a_savepoint(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        with self.real_commit_semantics() as inside:
            self.run_cron()
        self.assertEqual(inside, [], "the asset bundle committed inside a savepoint")
        self.assertEqual(doc.ride_state, "done")
        self.assertFalse(doc.ride_error)

    def test_retry_and_regenerate_never_commit_inside_a_savepoint(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.run_cron()
        doc.write({"ride_state": "pending", "ride_next_attempt_at": False})
        with self.real_commit_semantics() as inside:
            self.env["l10n_ec.sri.document"]._cron_retry_rides()
            move.action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(inside, [])
        self.assertEqual(doc.ride_state, "done")

    def test_ride_is_rendered_from_the_signed_xml_not_the_live_records(self):
        move = self._authorized()
        self.buyer.name = "Nombre cambiado despues"
        html = self._html(move)
        self.assertIn("PRUEBAS SERVICIO DE RENTAS INTERNAS", html)
        self.assertNotIn("Nombre cambiado despues", html)

    def test_authorization_time_is_printed_in_ecuador_time(self):
        move = self._authorized()
        doc = move.l10n_ec_sri_document_id
        doc.authorization_date = "2026-10-12 20:09:50"  # UTC
        self.assertIn("12/10/2026 15:09:50", self._html(move))

    def test_unauthorized_ride_says_so(self):
        move = self.make_invoice()
        html = self._html(move)
        self.assertIn("SIN AUTORIZAR", html)

    def test_move_without_document_has_no_ride(self):
        move = self.make_invoice(post=False)
        with self.assertRaises(UserError):
            move._l10n_ec_sri_ride()


@tagged("post_install", "-at_install")
class TestRideRetry(SriFlowCommon):
    FAIL = {"side_effect": OSError("wkhtmltopdf exploded")}

    def _failing_pdf(self, **kw):
        return mock.patch.object(
            type(self.env["ir.actions.report"]),
            "_render_qweb_pdf",
            **(kw or self.FAIL),
        )

    def _authorize_with_failing_pdf(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        with self._failing_pdf():
            doc.action_send()
            doc.action_check()
        self.assertEqual(doc.state, "authorized")
        return move, doc

    def _mails(self, move):
        return self.env["mail.mail"].search(
            [("model", "=", "account.move"), ("res_id", "=", move.id)]
        )

    def _pdfs(self, move):
        return self.env["ir.attachment"].search(
            [
                ("res_model", "=", "account.move"),
                ("res_id", "=", move.id),
                ("name", "=like", "%.pdf"),
            ]
        )

    def test_render_failure_keeps_the_document_authorized(self):
        move, doc = self._authorize_with_failing_pdf()
        self.assertTrue(doc.authorization_number)
        self.assertTrue(doc.authorized_xml)
        self.assertEqual(doc.ride_state, "pending")
        self.assertEqual(doc.ride_attempts, 1)
        self.assertIn("wkhtmltopdf exploded", doc.ride_error)
        self.assertTrue(doc.ride_next_attempt_at)
        self.assertFalse(self._pdfs(move))
        self.assertFalse(self._mails(move), "the email waits for the RIDE")
        self.assertIn("RIDE could not be generated", move.message_ids[0].body)

    def test_cron_retries_only_when_due_and_then_delivers_everything(self):
        move, doc = self._authorize_with_failing_pdf()
        model = self.env["l10n_ec.sri.document"]
        model._cron_retry_rides()  # not due yet
        self.assertEqual(doc.ride_attempts, 1)
        doc.ride_next_attempt_at = fields.Datetime.now() - timedelta(minutes=1)
        model._cron_retry_rides()
        self.assertEqual(doc.ride_state, "done")
        self.assertFalse(doc.ride_error)
        self.assertEqual(len(self._pdfs(move)), 1)
        mail = self._mails(move)
        self.assertEqual(len(mail), 1)
        self.assertEqual(len(mail.attachment_ids), 2)
        self.assertTrue(doc.email_sent)

    def test_main_cron_also_retries_rides(self):
        move, doc = self._authorize_with_failing_pdf()
        doc.ride_next_attempt_at = fields.Datetime.now() - timedelta(minutes=1)
        self.env["l10n_ec.sri.document"]._cron_process()
        self.assertEqual(doc.ride_state, "done")

    def test_chatter_message_is_actionable_and_hides_the_technical_error(self):
        move, doc = self._authorize_with_failing_pdf()
        body = move.message_ids[0].body
        self.assertIn("will be retried automatically", body)
        self.assertNotIn("OSError", body)
        self.assertNotIn("wkhtmltopdf exploded", body)
        self.assertIn("wkhtmltopdf exploded", doc.ride_error, "kept for the admin")
        doc.write({"ride_attempts": 4})
        with self._failing_pdf():
            doc._deliver_ride()
        body = move.message_ids[0].body
        self.assertIn("Regenerate RIDE", body)
        self.assertNotIn("wkhtmltopdf exploded", body)

    def test_attempts_are_bounded(self):
        move, doc = self._authorize_with_failing_pdf()
        model = self.env["l10n_ec.sri.document"]
        with self._failing_pdf():
            for _i in range(10):
                if doc.ride_state == "pending":
                    doc.ride_next_attempt_at = fields.Datetime.now() - timedelta(
                        minutes=1
                    )
                model._cron_retry_rides()
        self.assertEqual(doc.ride_state, "failed")
        self.assertEqual(doc.ride_attempts, 5)
        self.assertFalse(doc.ride_next_attempt_at)
        self.assertEqual(doc.state, "authorized")
        model._cron_retry_rides()  # a failed RIDE is not picked up again
        self.assertEqual(doc.ride_attempts, 5)
        self.assertIn("5 attempts", move.message_ids[0].body)

    def test_regenerate_ride_button_recovers_a_failed_ride(self):
        move, doc = self._authorize_with_failing_pdf()
        doc.write({"ride_state": "failed", "ride_attempts": 5})
        action = move.with_user(self.sri_biller).action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(action["params"]["type"], "success")
        self.assertEqual(doc.ride_state, "done")
        self.assertEqual(doc.ride_attempts, 0)
        self.assertEqual(len(self._pdfs(move)), 1)
        self.assertEqual(len(self._mails(move)), 1)

    def test_regenerate_ride_reports_a_new_failure_without_raising(self):
        move, doc = self._authorize_with_failing_pdf()
        with self._failing_pdf(side_effect=OSError("down")):
            action = move.action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(action["params"]["type"], "warning")
        self.assertEqual(doc.ride_attempts, 1)
        self.assertEqual(doc.state, "authorized")

    def test_regenerate_ride_replaces_the_pdf_and_sends_one_email(self):
        move = self.make_invoice()
        self.run_cron()
        pdf = self._pdfs(move)
        with self._failing_pdf(return_value=(b"%PDF-1.4 new", "pdf")):
            move.action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(self._pdfs(move), pdf)
        self.assertEqual(base64.b64decode(pdf.datas), b"%PDF-1.4 new")
        self.assertEqual(len(self._mails(move)), 1)

    def test_regenerate_ride_needs_an_authorized_document(self):
        move = self.make_invoice()
        with self.assertRaises(UserError):
            move.action_l10n_ec_sri_regenerate_ride()

    def test_email_failure_never_undoes_the_ride_or_the_authorization(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        with mock.patch(
            "odoo.addons.mail.models.mail_template.MailTemplate.send_mail",
            side_effect=OSError("smtp"),
        ):
            doc.action_send()
            doc.action_check()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.ride_state, "done")
        self.assertFalse(doc.email_sent)

    def test_ride_bookkeeping_failure_never_breaks_the_authorization(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id

        def broken(this, exc):
            this.env.cr.execute("SELECT 1/0")  # a DB-level error

        with self._failing_pdf():
            with mock.patch.object(type(doc), "_ride_failed", broken):
                doc.action_send()
                doc.action_check()
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT state, authorization_number FROM l10n_ec_sri_document WHERE id = %s",
            [doc.id],
        )
        state, number = self.env.cr.fetchone()
        self.assertEqual(state, "authorized")
        self.assertTrue(number)

    @contextlib.contextmanager
    def _aborted_bookkeeping(self, fail_every_time=False):
        """Make the first ``_ride_failed`` fail like an aborted transaction.

        Yields the cursors ``_ride_failed`` ran on and the independent cursors that
        were requested. Tests share one connection, so the independent cursor is the
        test cursor itself; a real one would not see the uncommitted fixtures.
        """
        model = type(self.env["l10n_ec.sri.document"])
        real = model._ride_failed
        seen = types.SimpleNamespace(failed=[], own=[])

        def flaky(this, exc):
            seen.failed.append(this.env.cr)
            if fail_every_time or len(seen.failed) == 1:
                raise InFailedSqlTransaction("current transaction is aborted")
            return real(this, exc)

        def own_cursor(this):
            seen.own.append(True)
            return contextlib.nullcontext(this.env.cr)

        with mock.patch.object(model, "_ride_failed", flaky):
            with mock.patch.object(model, "_ride_failure_cursor", own_cursor):
                yield seen

    def test_failure_is_recorded_with_its_own_cursor_when_the_transaction_is_aborted(
        self,
    ):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        with self._failing_pdf(), self._aborted_bookkeeping() as seen:
            doc.action_send()
            doc.action_check()
        self.assertEqual(len(seen.failed), 2)
        self.assertEqual(len(seen.own), 1, "the retry uses a cursor of its own")
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.ride_state, "pending")
        self.assertEqual(doc.ride_attempts, 1)
        self.assertIn("wkhtmltopdf exploded", doc.ride_error)
        # ... and the retry cron picks it up once due
        doc.ride_next_attempt_at = fields.Datetime.now() - timedelta(minutes=1)
        self.env["l10n_ec.sri.document"]._cron_retry_rides()
        self.assertEqual(doc.ride_state, "done")

    def test_the_last_failed_attempt_is_recorded_as_failed_with_its_own_cursor(self):
        move, doc = self._authorize_with_failing_pdf()
        doc.ride_attempts = 4
        with self._failing_pdf(), self._aborted_bookkeeping() as seen:
            self.assertFalse(doc._deliver_ride())
        self.assertEqual(len(seen.failed), 2)
        self.assertEqual(len(seen.own), 1, "the retry uses a cursor of its own")
        self.assertEqual(doc.ride_state, "failed")
        self.assertEqual(doc.ride_attempts, 5)
        self.assertFalse(doc.ride_next_attempt_at)
        self.assertEqual(doc.state, "authorized")

    def test_if_even_the_own_cursor_fails_the_authorization_survives(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        with (
            self._failing_pdf(),
            self._aborted_bookkeeping(fail_every_time=True) as seen,
        ):
            doc.action_send()
            doc.action_check()
        self.assertEqual(len(seen.failed), 2)
        self.assertEqual(len(seen.own), 1, "the retry uses a cursor of its own")
        self.assertEqual(doc.state, "authorized")
        self.assertTrue(doc.authorization_number)

    def test_accountants_cannot_edit_ride_fields(self):
        move = self.make_invoice()
        with self.assertRaises(AccessError):
            move.l10n_ec_sri_document_id.with_user(self.sri_biller).write(
                {"ride_state": "done"}
            )

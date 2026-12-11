import contextlib
import io
import types
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from psycopg2.errors import InFailedSqlTransaction

from .common import SriFlowCommon

REPORT_MODEL = "odoo.addons.base.models.ir_actions_report.IrActionsReport"

QUERY_BUDGET_RIDE = 12  # measured: 9 queries


@tagged("post_install", "-at_install")
class TestRide(SriFlowCommon):
    def render(self, move):
        report = self.env["ir.actions.report"]._get_report_from_name(
            "l10n_ec_sri.report_ride"
        )
        html, _kind = report._render_qweb_html(report.report_name, move.ids)
        return html.decode()

    def test_ride_contains_the_fiscal_data(self):
        move = self.make_invoice(
            lines=[
                {"price_unit": 100.0, "quantity": 2, "tax_ids": self.tax_15},
                {"price_unit": 10.0, "quantity": 1, "tax_ids": self.tax_0},
            ]
        )
        doc = self.process(move.l10n_ec_sri_document_id)
        html = self.render(move)
        for expected in (
            doc.access_key,
            doc.authorization_number,
            move.l10n_latam_document_number,
            "Cliente Pruebas S.A.",
            "1700000019001",
            "1790012345001",  # RUC Proveedor
            "PRUEBAS",
            "LAP-14",
            "data:image/png;base64,",
            "cliente@example.com",
        ):
            self.assertIn(expected, html)
        self.assertIn("OBLIGADO A LLEVAR CONTABILIDAD", html)

    def test_ride_subtotals_skip_zero_rates(self):
        move = self.make_invoice()  # only 15% lines
        self.process(move.l10n_ec_sri_document_id)
        html = self.render(move)
        self.assertIn("SUBTOTAL 15%", html)
        self.assertNotIn("SUBTOTAL 5%", html)
        self.assertNotIn("IVA 5%", html)

    def test_ride_shows_the_legends(self):
        self.company.write(
            {
                "l10n_ec_sri_agente_retencion": "00000001",
                "l10n_ec_sri_contribuyente_especial": "5368",
                "l10n_ec_sri_rimpe": "emprendedor",
                "l10n_ec_sri_gran_contribuyente": "GC-123",
            }
        )
        move = self.make_invoice()
        html = self.render(move)
        self.assertIn("00000001", html)
        self.assertIn("5368", html)
        self.assertIn("RIMPE", html)
        self.assertIn("Gran Contribuyente", html)
        self.assertIn("GC-123", html)

    def test_ride_pdf_is_attached_on_authorization(self):
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        attachment = self.env["ir.attachment"].search(
            [
                ("res_model", "=", "account.move"),
                ("res_id", "=", move.id),
                ("name", "=like", "RIDE-%.pdf"),
            ]
        )
        self.assertEqual(len(attachment), 1)
        self.assertIn(move.l10n_ec_sri_access_key.encode(), attachment.raw)

    def test_ride_query_budget(self):
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        move.invalidate_recordset()
        with self.assertQueryCount(QUERY_BUDGET_RIDE):
            self.render(move)

    def test_ride_is_rendered_from_the_signed_xml_not_the_live_records(self):
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        self.buyer.name = "Nombre cambiado despues"
        html = self.render(move)
        self.assertIn("Cliente Pruebas S.A.", html)
        self.assertNotIn("Nombre cambiado despues", html)

    def test_unauthorized_ride_says_so(self):
        move = self.make_invoice()
        html = self.render(move)
        self.assertIn("SIN AUTORIZAR", html)
        self.assertIn(move.l10n_ec_sri_access_key, html)

    def test_pdf_keeps_accents_utf8(self):
        """The body must carry a charset (an .article node), or wkhtmltopdf decodes it
        as latin-1 and prints "DirecciÃ³n"."""
        move = self.make_invoice()
        self.process(move.l10n_ec_sri_document_id)
        # wkhtmltopdf fetches assets from report.url: point it to a closed port so the
        # test server (busy running this test) is never asked and nothing hangs.
        self.env["ir.config_parameter"].sudo().set_param(
            "report.url", "http://127.0.0.1:1"
        )
        report = self.env["ir.actions.report"].with_context(force_report_rendering=True)
        pdf, _kind = report._render_qweb_pdf("l10n_ec_sri.report_ride", move.ids)
        self.assertTrue(pdf.startswith(b"%PDF"))
        from pdfminer.high_level import extract_text

        text = extract_text(io.BytesIO(pdf))
        self.assertIn("Dirección Matriz", text)
        self.assertNotIn("Ã", text)

    def test_ride_has_no_data_for_a_move_without_a_document(self):
        move = self.make_invoice(post=False)
        with self.assertRaises(UserError):
            move._l10n_ec_sri_ride_values()


@tagged("post_install", "-at_install")
class TestRideRetry(SriFlowCommon):
    def _authorize_with_failing_pdf(self, error="wkhtmltopdf exploded"):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        with patch(REPORT_MODEL + "._render_qweb_pdf", side_effect=OSError(error)):
            self.process(doc)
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
                ("name", "=like", "RIDE-%.pdf"),
            ]
        )

    def test_render_failure_keeps_the_document_authorized(self):
        move, doc = self._authorize_with_failing_pdf()
        self.assertEqual(doc.state, "authorized")
        self.assertTrue(doc.authorization_number)
        self.assertTrue(doc.authorized_attachment_id)
        self.assertEqual(doc.ride_state, "pending")
        self.assertEqual(doc.ride_attempts, 1)
        self.assertIn("wkhtmltopdf exploded", doc.ride_error)
        self.assertTrue(doc.ride_next_attempt_at)
        self.assertFalse(self._pdfs(move))
        self.assertFalse(self._mails(move), "the email waits for the RIDE")
        self.assertIn("RIDE could not be generated", move.message_ids[0].body)

    def test_chatter_message_is_actionable_and_hides_the_technical_error(self):
        move, doc = self._authorize_with_failing_pdf()
        body = move.message_ids[0].body
        self.assertIn("will be retried automatically", body)
        self.assertNotIn("OSError", body)
        self.assertNotIn("wkhtmltopdf exploded", body)
        self.assertIn("wkhtmltopdf exploded", doc.ride_error, "kept for the admin")
        doc.write({"ride_attempts": 4})
        with patch(REPORT_MODEL + "._render_qweb_pdf", side_effect=OSError("boom")):
            doc._deliver_ride()
        body = move.message_ids[0].body
        self.assertIn("Regenerate RIDE", body)
        self.assertNotIn("boom", body)

    def test_cron_retries_only_when_due_and_then_delivers_everything(self):
        move, doc = self._authorize_with_failing_pdf()
        self.env["l10n_ec.sri.document"]._cron_retry_rides()  # not due yet
        self.assertEqual(doc.ride_state, "pending")
        self.assertEqual(doc.ride_attempts, 1)
        doc.ride_next_attempt_at = fields.Datetime.now() - timedelta(minutes=1)
        self.env["l10n_ec.sri.document"]._cron_retry_rides()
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
        self.env["l10n_ec.sri.document"]._cron_process_documents()
        self.assertEqual(doc.ride_state, "done")

    def test_attempts_are_bounded(self):
        move, doc = self._authorize_with_failing_pdf()
        with patch(
            REPORT_MODEL + "._render_qweb_pdf", side_effect=OSError("still down")
        ):
            for _i in range(10):
                if doc.ride_state == "pending":
                    doc.ride_next_attempt_at = fields.Datetime.now() - timedelta(
                        minutes=1
                    )
                self.env["l10n_ec.sri.document"]._cron_retry_rides()
        self.assertEqual(doc.ride_state, "failed")
        self.assertEqual(doc.ride_attempts, 5)
        self.assertFalse(doc.ride_next_attempt_at)
        self.assertEqual(doc.state, "authorized")
        # a failed RIDE is not picked up again by the cron
        self.env["l10n_ec.sri.document"]._cron_retry_rides()
        self.assertEqual(doc.ride_attempts, 5)
        self.assertIn("5 attempts", move.message_ids[0].body)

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

        with (
            patch.object(model, "_ride_failed", flaky),
            patch.object(model, "_ride_failure_cursor", own_cursor),
        ):
            yield seen

    def test_failure_is_recorded_with_its_own_cursor_when_the_transaction_is_aborted(
        self,
    ):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        with (
            patch(
                REPORT_MODEL + "._render_qweb_pdf",
                side_effect=OSError("wkhtmltopdf exploded"),
            ),
            self._aborted_bookkeeping() as seen,
        ):
            self.process(doc)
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
        with (
            patch(REPORT_MODEL + "._render_qweb_pdf", side_effect=OSError("down")),
            self._aborted_bookkeeping() as seen,
        ):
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
            patch(
                REPORT_MODEL + "._render_qweb_pdf",
                side_effect=OSError("wkhtmltopdf exploded"),
            ),
            self._aborted_bookkeeping(fail_every_time=True) as seen,
        ):
            self.process(doc)
        self.assertEqual(len(seen.failed), 2)
        self.assertEqual(len(seen.own), 1, "the retry uses a cursor of its own")
        self.assertEqual(doc.state, "authorized")
        self.assertTrue(doc.authorization_number)

    def test_regenerate_ride_button_recovers_a_failed_ride(self):
        move, doc = self._authorize_with_failing_pdf()
        doc.write({"ride_state": "failed", "ride_attempts": 5})
        action = move.with_user(self.accountant).action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(action["params"]["type"], "success")
        self.assertEqual(doc.ride_state, "done")
        self.assertEqual(doc.ride_attempts, 0)
        self.assertEqual(len(self._pdfs(move)), 1)
        self.assertEqual(len(self._mails(move)), 1)

    def test_regenerate_ride_reports_a_new_failure_without_raising(self):
        move, doc = self._authorize_with_failing_pdf()
        with patch(REPORT_MODEL + "._render_qweb_pdf", side_effect=OSError("down")):
            action = move.action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(action["params"]["type"], "warning")
        self.assertEqual(doc.ride_attempts, 1)
        self.assertEqual(doc.state, "authorized")

    def test_regenerate_ride_replaces_the_pdf_and_sends_one_email(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.process(doc)
        pdf = self._pdfs(move)
        pdf.sudo().raw = b"stale"
        move.action_l10n_ec_sri_regenerate_ride()
        move.action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(self._pdfs(move), pdf)
        self.assertIn(doc.access_key.encode(), pdf.raw, "the content was replaced")
        self.assertEqual(len(self._mails(move)), 1)

    def test_regenerate_ride_reuses_a_pdf_authorized_before_the_link_existed(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        self.process(doc)
        pdf = self._pdfs(move)
        pdf.sudo().raw = b"old render"
        doc.sudo().ride_attachment_id = False  # authorized before the field existed
        move.action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(self._pdfs(move), pdf, "no duplicate PDF")
        self.assertIn(doc.access_key.encode(), pdf.raw)
        self.assertEqual(doc.ride_attachment_id, pdf)

    def test_email_db_error_cannot_abort_the_transaction(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id

        def broken(*args, **kwargs):
            self.env.cr.execute("SELECT 1/0")  # a DB-level error inside send_mail

        with patch(
            "odoo.addons.mail.models.mail_template.MailTemplate.send_mail",
            side_effect=broken,
        ):
            self.process(doc)
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT state, authorization_number FROM l10n_ec_sri_document WHERE id = %s",
            [doc.id],
        )
        state, number = self.env.cr.fetchone()
        self.assertEqual(state, "authorized")
        self.assertTrue(number)
        self.assertFalse(doc.email_sent)

    def test_ride_bookkeeping_failure_never_breaks_the_authorization(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id

        def broken(this, exc):
            this.env.cr.execute("SELECT 1/0")  # a DB-level error

        with (
            patch(REPORT_MODEL + "._render_qweb_pdf", side_effect=OSError("down")),
            patch.object(type(doc), "_ride_failed", broken),
        ):
            self.process(doc)
        self.env.cr.execute(
            "SELECT state, authorization_number FROM l10n_ec_sri_document WHERE id = %s",
            [doc.id],
        )
        state, number = self.env.cr.fetchone()
        self.assertEqual(state, "authorized")
        self.assertTrue(number)

    def test_regenerate_ride_needs_an_authorized_document(self):
        move = self.make_invoice()
        with self.assertRaises(UserError):
            move.action_l10n_ec_sri_regenerate_ride()

    def test_email_failure_never_undoes_the_ride_or_the_authorization(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        with patch(
            "odoo.addons.mail.models.mail_template.MailTemplate.send_mail",
            side_effect=OSError("smtp"),
        ):
            self.process(doc)
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.ride_state, "done")
        self.assertFalse(doc.email_sent)

    def test_accountants_cannot_edit_ride_fields(self):
        move = self.make_invoice()
        doc = move.l10n_ec_sri_document_id
        with self.assertRaises(AccessError):
            doc.with_user(self.accountant).write({"ride_state": "done"})

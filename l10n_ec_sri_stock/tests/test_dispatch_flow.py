from datetime import timedelta
from unittest import mock

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import DispatchCommon


@tagged("post_install", "-at_install")
class TestDispatchFlow(DispatchCommon):
    def _mails(self, picking):
        return self.env["mail.mail"].search(
            [("model", "=", "stock.picking"), ("res_id", "=", picking.id)]
        )

    def test_full_flow_authorization_with_ride_and_email(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(picking.l10n_ec_sri_state, "authorized")
        self.assertEqual(picking.l10n_ec_sri_access_key, doc.access_key)
        self.assertEqual(picking.l10n_ec_sri_authorization_number, doc.access_key)
        self.assertTrue(picking.l10n_ec_sri_authorization_date)
        self.assertIn(doc.access_key, self.fake.received)
        self.assertIn(b"<estado>AUTORIZADO</estado>", doc._get_authorized_xml())
        names = (
            self.env["ir.attachment"]
            .search([("res_model", "=", "stock.picking"), ("res_id", "=", picking.id)])
            .mapped("name")
        )
        self.assertEqual(
            sorted(names), [doc.access_key + ".pdf", doc.access_key + ".xml"]
        )
        self.assertEqual(doc.ride_state, "done")
        mail = self._mails(picking)
        self.assertTrue(mail)
        self.assertEqual(len(mail.attachment_ids), 2)
        self.assertIn(
            "compras@example.com",
            (mail.email_to or "") + ",".join(mail.recipient_ids.mapped("email")),
        )
        self.assertIn("001-005-000000001", mail.subject)

    def test_email_can_be_disabled(self):
        self.company.l10n_ec_sri_send_email = False
        picking = self.make_guide()
        self.run_cron()
        self.assertFalse(self._mails(picking))

    def test_a_returned_guia_is_fixed_on_the_picking_and_keeps_its_key_and_number(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        key, number = doc.access_key, picking.l10n_ec_sri_dispatch_number
        self.set_scenario("returned_35", key=key)
        self.run_cron(rounds=1)
        self.assertEqual(doc.state, "rejected")
        self.assertEqual(picking.l10n_ec_sri_state, "rejected")
        self.assertTrue(picking.l10n_ec_sri_needs_review)
        self.assertEqual(picking.l10n_ec_sri_message_ids[:1].identifier, "35")
        picking.l10n_ec_sri_plate = "PCB-5678"  # editable while the SRI returned it
        self.set_scenario("authorized", key=key)
        picking.action_l10n_ec_sri_retry()
        self.assertEqual(doc.state, "signed")
        self.assertFalse(picking.l10n_ec_sri_needs_review)
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.access_key, key)
        self.assertEqual(picking.l10n_ec_sri_dispatch_number, number)
        self.assertEqual(self.out_type.l10n_ec_sri_last_sequential, 1)
        self.assertIn(b"PCB-5678", doc._get_signed_xml())

    def test_the_rejected_guia_asks_the_warehouse_to_look_at_it(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.set_scenario("returned_35", key=doc.access_key)
        self.run_cron(rounds=1)
        activity = picking.activity_ids
        self.assertTrue(activity)
        self.assertIn("SRI", activity.summary)

    def test_a_fix_that_changes_the_access_key_is_refused(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.set_scenario("returned_35", key=doc.access_key)
        self.run_cron(rounds=1)
        picking.sudo().l10n_ec_sri_dispatch_date = fields.Date.subtract(
            self.today, days=2
        )
        with self.assertRaisesRegex(UserError, "access key"):
            picking.action_l10n_ec_sri_retry()

    def test_authorized_guides_lock_the_transport_data(self):
        picking = self.make_guide()
        self.run_cron()
        self.assertTrue(picking.l10n_ec_sri_dispatch_locked)
        for field, value in (
            ("l10n_ec_sri_plate", "XXX-0001"),
            ("l10n_ec_sri_carrier_id", self.buyer.id),
            ("partner_id", self.carrier.id),
        ):
            with self.assertRaisesRegex(UserError, "authorized|sent"):
                picking.write({field: value})

    def test_a_guia_in_flight_locks_the_data_too(self):
        picking = self.make_guide()
        self.assertTrue(picking.l10n_ec_sri_dispatch_locked, "signed: about to be sent")
        self.set_scenario(
            "processing_70", key=picking.l10n_ec_sri_document_id.access_key, queries=5
        )
        self.run_cron(rounds=2)
        self.assertEqual(picking.l10n_ec_sri_state, "pending")
        with self.assertRaises(UserError):
            picking.l10n_ec_sri_plate = "XXX-0002"

    def test_the_picking_buttons_drive_the_document(self):
        picking = self.make_guide()
        picking.action_l10n_ec_sri_send()
        doc = picking.l10n_ec_sri_document_id
        self.assertEqual(doc.state, "sent")
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        result = picking.action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(result["params"]["type"], "success")
        self.assertEqual(doc.ride_state, "done")
        self.assertIn(
            "l10n_ec.sri.document", picking.action_l10n_ec_sri_download_xml()["url"]
        )

    def test_the_buttons_need_a_document(self):
        picking = self.make_delivery(**self.transport())
        for method in ("action_l10n_ec_sri_send", "action_l10n_ec_sri_retry"):
            with self.assertRaisesRegex(UserError, "no SRI record"):
                getattr(picking, method)()

    def test_the_check_button_queries_a_waiting_guia(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.set_scenario("processing_70", key=doc.access_key, queries=1)
        self.run_cron(rounds=2)
        self.assertEqual(doc.state, "pending")
        picking.action_l10n_ec_sri_check()
        self.assertEqual(doc.state, "authorized")

    def test_a_ride_failure_keeps_the_guia_authorized_and_the_retry_recovers(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        report_model = type(self.env["ir.actions.report"])
        with mock.patch.object(
            report_model,
            "_render_qweb_pdf",
            side_effect=RuntimeError("wkhtmltopdf died"),
        ):
            self.run_cron(rounds=3)
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.ride_state, "pending")
        self.assertIn("wkhtmltopdf died", doc.ride_error)
        self.assertFalse(self._mails(picking), "the email waits for the PDF")
        self.env["l10n_ec.sri.document"]._cron_retry_rides(
            now=fields.Datetime.now() + timedelta(days=1)
        )
        self.assertEqual(doc.ride_state, "done")

    def test_the_issue_button_is_in_the_picking_form(self):
        picking = self.make_delivery(**self.transport())
        form = Form(picking)
        self.assertTrue(form.l10n_ec_sri_dispatch_enabled)
        self.assertEqual(form.l10n_ec_sri_plate, "PBA-1234")
        view = self.env["stock.picking"].get_view(view_type="form")["arch"]
        self.assertIn("action_l10n_ec_sri_issue_dispatch", view)
        self.assertIn("action_l10n_ec_sri_retry", view)

    def test_the_document_views_show_the_picking(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.assertEqual(doc.display_name, doc.access_key)
        arch = self.env["l10n_ec.sri.document"].get_view(view_type="tree")["arch"]
        self.assertIn("picking_id", arch)
        found = self.env["l10n_ec.sri.document"].search(
            [("picking_id", "=", picking.id)]
        )
        self.assertEqual(found, doc)

    def test_a_rejected_filter_finds_the_picking(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.set_scenario("returned_35", key=doc.access_key)
        self.run_cron(rounds=1)
        found = self.env["stock.picking"].search(
            [("l10n_ec_sri_state", "in", ("rejected", "not_authorized"))]
        )
        self.assertIn(picking, found)

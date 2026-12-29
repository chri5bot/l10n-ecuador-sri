from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import DispatchCommon


@tagged("post_install", "-at_install")
class TestDispatchFlow(DispatchCommon):
    def test_full_flow_authorization_with_ride_and_email(self):
        picking = self.make_guide()
        doc = self.process(picking.l10n_ec_sri_document_id)
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(picking.l10n_ec_sri_state, "authorized")
        self.assertEqual(picking.l10n_ec_sri_access_key, doc.access_key)
        self.assertEqual(picking.l10n_ec_sri_authorization_number, doc.access_key)
        self.assertTrue(picking.l10n_ec_sri_authorization_date)
        self.assertIn(doc.access_key, self.fake.received)
        self.assertIn(b"<autorizacion>", doc.authorized_attachment_id.raw)
        names = (
            picking.env["ir.attachment"]
            .search([("res_model", "=", "stock.picking"), ("res_id", "=", picking.id)])
            .mapped("name")
        )
        self.assertTrue(any(n.endswith(".xml") for n in names), names)
        self.assertIn("RIDE-001-005-000000001.pdf", names)
        self.assertEqual(doc.ride_state, "done")
        mail = self.env["mail.mail"].search(
            [("model", "=", "stock.picking"), ("res_id", "=", picking.id)]
        )
        self.assertTrue(mail)
        self.assertEqual(len(mail.attachment_ids), 2)
        self.assertIn("cliente@example.com", mail.email_to + mail.recipient_ids.email)
        self.assertIn("001-005-000000001", mail.subject)

    def test_email_uses_the_module_template_when_the_company_has_none(self):
        self.company.l10n_ec_sri_dispatch_email_template_id = False
        picking = self.make_guide()
        self.assertTrue(self.process(picking.l10n_ec_sri_document_id).email_sent)

    def test_email_can_be_disabled(self):
        self.company.l10n_ec_sri_send_email = False
        picking = self.make_guide()
        self.process(picking.l10n_ec_sri_document_id)
        self.assertFalse(
            self.env["mail.mail"].search(
                [("model", "=", "stock.picking"), ("res_id", "=", picking.id)]
            )
        )

    def test_a_returned_guia_is_fixed_on_the_picking_and_keeps_its_key_and_number(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        key, number = doc.access_key, picking.l10n_ec_sri_dispatch_number
        self.fake.set_scenario(key, "returned_35")
        self.process(doc)
        self.assertEqual(doc.state, "rejected")
        self.assertEqual(picking.l10n_ec_sri_state, "rejected")
        self.assertIn("35", picking.l10n_ec_sri_error_help)
        picking.l10n_ec_sri_plate = "PCB-5678"  # editable while the SRI returned it
        self.fake.set_scenario(key, "authorized")
        picking.action_l10n_ec_sri_retry()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.access_key, key)
        self.assertEqual(picking.l10n_ec_sri_dispatch_number, number)
        self.assertEqual(self.out_type.l10n_ec_sri_last_sequential, 1)
        self.assertIn(b"PCB-5678", doc.signed_attachment_id.raw)
        self.assertEqual(doc.attempts, 1)

    def test_the_rejected_guia_tells_the_warehouse_user(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_35")
        self.process(doc)
        notes = picking.message_ids.filtered(lambda m: "35" in (m.body or ""))
        self.assertTrue(notes)
        activity = picking.activity_ids
        self.assertIn(picking.l10n_ec_sri_dispatch_number, activity.summary)

    def test_a_fix_that_changes_the_access_key_is_refused(self):
        picking = self.make_guide()
        picking.sudo().l10n_ec_sri_dispatch_date = fields.Date.subtract(
            self.today, days=2
        )
        with self.assertRaisesRegex(UserError, "access key"):
            picking.l10n_ec_sri_document_id._sign(picking._l10n_ec_sri_core_document())

    def test_authorized_guides_lock_the_transport_data(self):
        picking = self.make_guide()
        self.process(picking.l10n_ec_sri_document_id)
        self.assertTrue(picking.l10n_ec_sri_dispatch_locked)
        for field, value in (
            ("l10n_ec_sri_plate", "XXX-0001"),
            ("l10n_ec_sri_carrier_id", self.buyer.id),
            ("partner_id", self.person.id),
        ):
            with self.assertRaisesRegex(UserError, "authorized|sent"):
                picking.write({field: value})

    def test_a_guia_in_flight_locks_the_data_too(self):
        picking = self.make_guide()
        self.assertTrue(picking.l10n_ec_sri_dispatch_locked, "signed: about to be sent")
        self.fake.set_scenario(
            picking.l10n_ec_sri_document_id.access_key, "processing_70", queries=5
        )
        self.process(picking.l10n_ec_sri_document_id)
        self.assertEqual(picking.l10n_ec_sri_state, "pending")
        with self.assertRaises(UserError):
            picking.l10n_ec_sri_plate = "XXX-0002"

    def test_the_picking_buttons_drive_the_document(self):
        picking = self.make_guide()
        picking.action_l10n_ec_sri_send()
        doc = picking.l10n_ec_sri_document_id
        self.assertEqual(doc.state, "authorized")
        picking.action_l10n_ec_sri_regenerate_ride()
        self.assertEqual(doc.ride_state, "done")
        action = picking.action_l10n_ec_sri_download_xml()
        self.assertIn(str(doc.authorized_attachment_id.id), action["url"])

    def test_the_buttons_need_a_document(self):
        picking = self.make_delivery(**self.transport())
        for method in ("action_l10n_ec_sri_send", "action_l10n_ec_sri_retry"):
            with self.assertRaisesRegex(UserError, "no SRI record"):
                getattr(picking, method)()

    def test_the_check_button_queries_a_waiting_guia(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "processing_70", queries=1)
        self.process(doc)
        self.assertEqual(doc.state, "pending")
        picking.action_l10n_ec_sri_check_authorization()
        self.assertEqual(doc.state, "authorized")

    def test_the_cron_sends_the_guia(self):
        picking = self.make_guide()
        self.env["l10n_ec.sri.document"]._cron_process_documents()
        self.assertEqual(picking.l10n_ec_sri_state, "authorized")

    def test_a_ride_failure_keeps_the_guia_authorized_and_the_retry_recovers(self):
        from unittest.mock import patch

        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        render = (
            "odoo.addons.base.models.ir_actions_report.IrActionsReport._render_qweb_pdf"
        )
        with patch(render, side_effect=RuntimeError("wkhtmltopdf died")):
            self.process(doc)
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.ride_state, "pending")
        self.assertIn("wkhtmltopdf died", doc.ride_error)
        self.assertFalse(
            self.env["mail.mail"].search(
                [("model", "=", "stock.picking"), ("res_id", "=", picking.id)]
            ),
            "the email waits for the PDF",
        )
        doc.ride_next_attempt_at = False
        self.env["l10n_ec.sri.document"]._cron_retry_rides()
        self.assertEqual(doc.ride_state, "done")

    def test_the_issue_button_is_in_the_picking_form(self):
        picking = self.make_delivery(**self.transport())
        form = Form(picking)
        self.assertTrue(form.l10n_ec_sri_dispatch_enabled)
        self.assertEqual(form.l10n_ec_sri_plate, "PBA-1234")
        view = self.env["stock.picking"].get_view(view_type="form")["arch"]
        self.assertIn("action_l10n_ec_sri_issue_dispatch", view)
        self.assertIn("action_l10n_ec_sri_retry", view)

    def test_the_document_form_and_list_show_the_picking(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.assertEqual(doc.display_name, doc.access_key)
        arch = self.env["l10n_ec.sri.document"].get_view(view_type="list")["arch"]
        self.assertIn("picking_id", arch)
        found = self.env["l10n_ec.sri.document"].search(
            [("picking_id", "=", picking.id)]
        )
        self.assertEqual(found, doc)

    def test_a_rejected_filter_finds_the_picking(self):
        picking = self.make_guide()
        doc = picking.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_35")
        self.process(doc)
        found = self.env["stock.picking"].search(
            [("l10n_ec_sri_state", "in", ("rejected", "not_authorized"))]
        )
        self.assertIn(picking, found)
